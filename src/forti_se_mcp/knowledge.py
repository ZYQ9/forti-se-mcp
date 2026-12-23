"""Query layer over forti-core.db, forti-admin.db and forti-datasheets.db.

Every function returns plain dicts, and every result carries a citation
(document title, URL with #page=N where the source has pages, and the source
repo commit the database was built from).
"""

from __future__ import annotations

import json
import re
import sqlite3
import threading
from pathlib import Path

import sqlite_vec

from . import embed, fetch
from .build.ds import model_alias_candidates
from .build.library import norm_model

RRF_K = 60
SPEC_FIELDS_HELP = (
    "fw_throughput_1518_mbps, fw_throughput_512_mbps, fw_throughput_64_mbps, fw_pps, fw_latency_us, "
    "ips_throughput_mbps, ngfw_throughput_mbps, threat_protection_throughput_mbps, "
    "app_control_throughput_mbps, ssl_inspection_throughput_mbps, ssl_inspection_cps, "
    "ssl_inspection_sessions, ipsec_throughput_mbps, ipsec_tunnels_g2g, ipsec_tunnels_c2g, "
    "ssl_vpn_throughput_mbps, ssl_vpn_users, concurrent_sessions, new_sessions_per_sec, "
    "firewall_policies, vdoms_default, vdoms_max, max_fortiswitches, max_fortiaps_total, "
    "max_fortiaps_tunnel, max_fortitokens, capwap_throughput_mbps, max_registered_endpoints, "
    "fw_ipv6_throughput_1518_mbps, ha_modes"
)


def _open(path: Path) -> sqlite3.Connection:
    con = sqlite3.connect(f"file:{path.as_posix()}?mode=ro", uri=True, check_same_thread=False)
    con.enable_load_extension(True)
    sqlite_vec.load(con)
    con.enable_load_extension(False)
    con.row_factory = sqlite3.Row
    return con


class Knowledge:
    """The databases, reopened when an update swaps in a newer build."""

    def __init__(self, db_dir: Path):
        self.lock = threading.RLock()
        self._load(db_dir)

    def _load(self, db_dir: Path) -> None:
        self.db_dir = db_dir
        core, admin = db_dir / "forti-core.db", db_dir / "forti-admin.db"
        self.core = _open(core) if core.exists() else None
        self.admin = _open(admin) if admin.exists() else None
        sheets = db_dir / "forti-datasheets.db"      # absent in builds made before it existed
        self.datasheets = _open(sheets) if sheets.exists() else None
        self.info = {}
        for name, con in (("core", self.core), ("admin", self.admin), ("datasheets", self.datasheets)):
            if con is not None:
                self.info[name] = dict(con.execute("SELECT key, value FROM build_info").fetchall())

    @classmethod
    def open(cls) -> "Knowledge":
        d = fetch.db_dir()
        if d is None:
            raise RuntimeError(
                "No databases found. Run `forti-se-mcp update` to download them, or set "
                "FORTI_SE_DB_DIR to a folder holding forti-core.db and forti-admin.db.")
        return cls(d)

    def refresh(self) -> None:
        d = fetch.db_dir()
        added = self.datasheets is None and d is not None and (d / "forti-datasheets.db").exists()
        if d is not None and (d != self.db_dir or added):
            with self.lock:
                old = (self.core, self.admin, self.datasheets)
                self._load(d)
                for c in old:
                    if c is not None:
                        c.close()

    def need(self, which: str) -> sqlite3.Connection:
        con = {"core": self.core, "admin": self.admin, "datasheets": self.datasheets}[which]
        if con is None:
            raise RuntimeError(f"forti-{which}.db is not loaded (folder: {self.db_dir}). "
                               "Run `forti-se-mcp update` to download the current build.")
        return con

    def source_ref(self, key: str) -> dict:
        db = {"ag": "admin", "lib": "datasheets"}.get(key, "core")
        key = "ds" if key == "lib" else key
        info = self.info.get(db, {})
        return {"repo": info.get(f"source_{key}_repo"), "commit": (info.get(f"source_{key}_sha") or "")[:10],
                "commit_date": info.get(f"source_{key}_date")}


# ------------------------------------------------------------------ search helpers

_WORD = re.compile(r"[A-Za-z0-9][A-Za-z0-9._/\-]*")


def fts_query(q: str) -> str | None:
    toks = [t.strip(".-/") for t in _WORD.findall(q)]
    toks = [t for t in toks if t and t.lower() not in {"the", "a", "an", "of", "to", "and", "or", "in",
                                                        "on", "for", "how", "do", "i", "is", "what"}]
    if not toks:
        return None
    return " OR ".join('"' + t.replace('"', "") + '"' for t in toks)


def hybrid(con: sqlite3.Connection, query: str, allowed: set[int] | None, k: int,
           guide_col: str = "guide_id") -> list[tuple[int, float]]:
    """Reciprocal-rank fusion of FTS5 BM25 and vector KNN. Returns (chunk_id, score)."""
    scores: dict[int, float] = {}
    fq = fts_query(query)
    if fq:
        rows = con.execute(
            f"SELECT c.id, c.{guide_col} AS g FROM chunks_fts JOIN chunks c ON c.id = chunks_fts.rowid "
            "WHERE chunks_fts MATCH ? ORDER BY bm25(chunks_fts) LIMIT 400", (fq,)).fetchall()
        rank = 0
        for r in rows:
            if allowed is not None and r["g"] not in allowed:
                continue
            scores[r["id"]] = scores.get(r["id"], 0) + 1 / (RRF_K + rank)
            rank += 1
            if rank >= 50:
                break
    try:
        qv = embed.embed_query(query)
        knn = 400 if allowed is not None else 60
        rows = con.execute(
            f"SELECT v.rowid AS id, c.{guide_col} AS g FROM chunks_vec v JOIN chunks c ON c.id = v.rowid "
            "WHERE v.embedding MATCH ? AND k = ? ORDER BY v.distance", (qv, knn)).fetchall()
        rank = 0
        for r in rows:
            if allowed is not None and r["g"] not in allowed:
                continue
            scores[r["id"]] = scores.get(r["id"], 0) + 1 / (RRF_K + rank)
            rank += 1
            if rank >= 50:
                break
    except Exception:  # model unavailable offline: keyword search still works
        pass
    return sorted(scores.items(), key=lambda x: -x[1])[:k]


def _page_url(url: str, page: int | None) -> str:
    return f"{url}#page={page}" if url and page else url


# ------------------------------------------------------------------ ordering guides / SKUs

def _guide_cite(kb: Knowledge, row) -> dict:
    return {"document": f"{row['title']} Ordering Guide", "page": row["page"],
            "url": _page_url(row["url"], row["page"]), "guide_status": row["status"],
            "source": kb.source_ref("og")}


_MENTION_SQL = ("SELECT m.*, g.title, g.slug, g.url, g.status FROM sku_mentions m "
                "JOIN og_guides g ON g.id = m.guide_id ")


def _group_mentions(kb: Knowledge, rows, per_sku: int = 6) -> list[dict]:
    out: dict[str, dict] = {}
    for r in rows:
        e = out.setdefault(r["sku"], {"sku": r["sku"], "kinds": [], "models": [], "truncated": False,
                                      "repaired_from_wrap": False, "mentions": [], "mention_count": 0})
        if r["kind"] not in e["kinds"]:
            e["kinds"].append(r["kind"])
        if r["model_id"] and r["model_id"] not in [m["model_id"] for m in e["models"]]:
            e["models"].append({"model_id": r["model_id"], "link": r["model_confidence"]})
        e["truncated"] |= bool(r["truncated"])
        e["repaired_from_wrap"] |= bool(r["repaired"])
        e["mention_count"] += 1
        if len(e["mentions"]) < per_sku:
            e["mentions"].append({"guide": r["title"], "page": r["page"], "row_label": r["row_label"],
                                  "line": r["line"], "citation": _guide_cite(kb, r)})
    for e in out.values():
        if e["truncated"]:
            e["warning"] = ("This SKU was cut off by the PDF-to-text conversion (a wrap fragment). "
                            "Do not complete it by pattern; confirm the full SKU on the cited page.")
    return list(out.values())


def lookup_sku(kb: Knowledge, sku: str, limit: int = 20) -> dict:
    con = kb.need("core")
    q = re.sub(r"\s+", "", sku.upper())
    notes = []
    rows = con.execute(_MENTION_SQL + "WHERE m.sku_norm = ? ORDER BY m.truncated, g.status, m.page",
                       (q,)).fetchall()
    match = "exact"
    if not rows and re.search(r"-\d{2}$", q):
        alt = re.sub(r"-\d{2}$", "-DD", q)
        rows = con.execute(_MENTION_SQL + "WHERE m.sku_norm = ?", (alt,)).fetchall()
        if rows:
            match = "term_placeholder"
            notes.append(f"The guides print the term as 'DD' ({alt}); DD is replaced by the term in "
                         f"months (for example 12, 36, 60).")
    if not rows:
        # Region placeholders: FWF-31G-[RC]-BDL-809-DD matches FWF-31G-A-BDL-809-DD.
        cands = con.execute(_MENTION_SQL + "WHERE m.sku_norm LIKE ? AND m.sku_norm LIKE '%[%'",
                            (q.split("-")[0] + "-%",)).fetchall()
        hits = []
        for r in cands:
            pat = re.escape(r["sku_norm"]).replace(r"\[", "[").replace(r"\]", "]")
            pat = re.sub(r"\[[A-Z]+\]", "[A-Z0-9]{1,3}", pat)
            pat = pat.replace(r"\-DD", r"-(?:DD|\d{2})")
            if re.fullmatch(pat, q):
                hits.append(r)
        if hits:
            rows, match = hits, "region_placeholder"
            notes.append("Matched a guide SKU with a placeholder such as [RC] (region code).")
    if not rows:
        rows = con.execute(_MENTION_SQL + "WHERE m.sku_norm LIKE ? ORDER BY m.sku_norm LIMIT 300",
                           (q + "%",)).fetchall()
        match = "prefix"
    if not rows and len(q) >= 4:
        rows = con.execute(_MENTION_SQL + "WHERE m.sku_norm LIKE ? ORDER BY length(m.sku_norm) LIMIT 300",
                           ("%" + q + "%",)).fetchall()
        match = "contains"
    results = _group_mentions(kb, rows)[:limit]
    if not results:
        notes.append("No ordering guide lists this SKU. Do not infer it from similar SKUs.")
    return {"query": sku, "match": match if results else "none", "notes": notes, "results": results}


def _resolve_model_ids(kb: Knowledge, model: str) -> list[str]:
    """Return SKU-style model ids (FG-120G) for user text; includes datasheet combos."""
    con = kb.need("core")
    cands = model_alias_candidates(model)
    raw = re.sub(r"\s+", "", model.upper())
    if raw not in cands and "-" in raw:
        cands.insert(0, raw)
    ids = list(dict.fromkeys(cands))
    # A datasheet record like FG-50G/51G covers both FG-50G and FG-51G.
    return ids


def find_skus(kb: Knowledge, model: str, kind: str | None = None) -> dict:
    con = kb.need("core")
    ids = _resolve_model_ids(kb, model)
    if not ids:
        return {"query": model, "results": [], "notes": ["Give a model such as FG-120G or FortiWiFi 70G."]}
    ph = ",".join("?" * len(ids))
    sql = _MENTION_SQL + f"WHERE m.model_id IN ({ph})"
    params: list = list(ids)
    if kind:
        sql += " AND m.kind = ?"
        params.append(kind)
    rows = con.execute(sql + " ORDER BY g.status, m.kind, m.sku, m.page", params).fetchall()
    found_models = sorted({r["model_id"] for r in rows})
    groups: dict[str, list] = {}
    for e in _group_mentions(kb, rows, per_sku=3):
        groups.setdefault(e["kinds"][0], []).append(e)
    notes = ["Links between service SKUs and models come from the guide layout: 'sku' = the SKU "
             "contains the model, 'column'/'header' = aligned under the model in a table, "
             "'decoded' = model code inside the SKU matched a model in the same guide."]
    if len(found_models) > 1:
        notes.append(f"Several models matched: {', '.join(found_models)}. Ask which one if unclear.")
    if not rows:
        notes.append("No SKUs in the ordering guides are linked to this model. Try lookup_sku with a "
                     "SKU prefix, or search_ordering_guides.")
    return {"query": model, "models": found_models, "kind_filter": kind, "notes": notes,
            "skus_by_kind": groups}


_OG_ALIASES = {"ngfw": "next-generation-firewall", "next generation firewall": "next-generation-firewall",
               "firewall": "firewall", "sdwan": "sdwan", "sd-wan": "sdwan", "wifi": "wireless",
               "fortiap": "wireless", "switch": "fortiswitch"}


def _og_guides_for(con: sqlite3.Connection, product: str) -> set[int]:
    """Guides whose title, slug or category match the words of `product`."""
    p = product.lower().strip()
    slugish = _OG_ALIASES.get(p, re.sub(r"[\s_]+", "-", p))
    like = f"%{p}%"
    ids = {r[0] for r in con.execute(
        "SELECT id FROM og_guides WHERE lower(title) LIKE ? OR slug LIKE ? OR lower(category) LIKE ?",
        (like, f"%{slugish}%", like))}
    if ids:
        return ids
    words = [w for w in re.findall(r"[a-z0-9]+", p) if len(w) >= 3]
    rows = con.execute("SELECT id, lower(title || ' ' || slug || ' ' || category) FROM og_guides").fetchall()
    return {i for i, text in rows if words and all(w in text for w in words)}


def search_ordering_guides(kb: Knowledge, query: str, product: str | None = None, k: int = 6) -> dict:
    con = kb.need("core")
    allowed, notes = None, []
    if product:
        allowed = _og_guides_for(con, product)
        if not allowed:
            notes.append(f"No guide matched product '{product}'; searched all guides.")
            allowed = None
    hits = hybrid(con, query, allowed, k)
    results = []
    for cid, score in hits:
        r = con.execute("SELECT c.page, c.text, g.title, g.slug, g.url, g.status FROM chunks c "
                        "JOIN og_guides g ON g.id = c.guide_id WHERE c.id = ?", (cid,)).fetchone()
        results.append({"guide": r["title"], "page": r["page"], "score": round(score, 4),
                        "text": r["text"], "citation": _guide_cite(kb, r)})
    return {"query": query, "product_filter": product, "notes": notes, "results": results}


# ------------------------------------------------------------------ datasheets

def _datasheet_ids(kb: Knowledge, model: str) -> list[str]:
    con = kb.need("core")
    out = []
    raw = model.strip().upper()
    r = con.execute("SELECT model_id FROM models WHERE upper(model_id) = ? OR upper(model) = ?",
                    (raw, raw)).fetchone()
    if r:
        return [r[0]]
    for cand in model_alias_candidates(model):
        for row in con.execute("SELECT model_id FROM model_alias WHERE alias = ?", (cand.upper(),)):
            if row[0] not in out:
                out.append(row[0])
    return out


def _model_record(kb: Knowledge, model_id: str, fields: list[str] | None = None,
                  detail: bool = True) -> dict:
    con = kb.need("core")
    m = con.execute("SELECT * FROM models WHERE model_id = ?", (model_id,)).fetchone()
    specs = {}
    for s in con.execute("SELECT * FROM specs WHERE model_id = ? ORDER BY field", (model_id,)):
        if fields and s["field"] not in fields:
            continue
        specs[s["field"]] = {"label": s["label"], "raw": s["raw"], "value": s["value"],
                             "footnotes": json.loads(s["notes_json"] or "[]")}
    rec = {"model_id": m["model_id"], "model": m["model"], "family": m["family"],
           "form_factor": m["form_factor"], "specs": specs,
           "footnotes": json.loads(m["footnotes_json"] or "null"),
           "citation": {"document": m["datasheet_title"], "url": m["spec_url"] or m["datasheet_url"],
                        "source": kb.source_ref("ds")}}
    if detail:
        rec["hardware"] = json.loads(m["hardware_json"] or "null")
        rec["vm"] = json.loads(m["vm_json"] or "null")
        rec["other"] = json.loads(m["other_json"] or "null")
    return rec


def get_specs(kb: Knowledge, model: str, fields: list[str] | None = None) -> dict:
    ids = _datasheet_ids(kb, model)
    if not ids:
        rows = _product_rows(kb, model)
        if rows:
            notes = ["Rows are as printed on the datasheet; values are not normalized."]
            if len({r["model_id"] for r in rows}) > 1:
                notes.append(f"'{model}' matches {', '.join(sorted({r['model_id'] for r in rows}))}. "
                             "Showing all; ask which one if unclear.")
            return {"query": model, "notes": notes,
                    "results": [_product_record(kb, r, fields) for r in rows[:6]]}
        return {"query": model, "results": [], "notes": [
            "No spec table for this model. Use list_datasheet_models to see what is covered, or "
            "search_datasheets for text; do not supply specs from memory."]}
    notes = []
    if len(ids) > 1:
        notes.append(f"'{model}' matches {', '.join(ids)}. Showing all; ask which one if unclear.")
    return {"query": model, "notes": notes, "results": [_model_record(kb, i, fields) for i in ids]}


def compare_models(kb: Knowledge, models: list[str], fields: list[str] | None = None) -> dict:
    recs, missing, notes = [], [], []
    if not any(_datasheet_ids(kb, m) for m in models):
        return _compare_products(kb, models, fields)
    for m in models:
        ids = _datasheet_ids(kb, m)
        if not ids:
            missing.append(m)
            continue
        if len(ids) > 1:
            pref = [i for i in ids if i.startswith("FG-")] or ids
            notes.append(f"'{m}' matched {', '.join(ids)}; using {pref[0]}.")
            ids = pref
        recs.append(_model_record(kb, ids[0], fields, detail=True))
    all_fields: list[str] = []
    for r in recs:
        for f in r["specs"]:
            if f not in all_fields:
                all_fields.append(f)
    rows = []
    seen_labels: set[str] = set()
    for f in all_fields:
        vals = {r["model_id"]: (r["specs"].get(f) or {}).get("raw") for r in recs}
        label = next((r["specs"][f]["label"] for r in recs if f in r["specs"]), f)
        if label in seen_labels:          # one printed row feeds several normalized fields
            continue
        seen_labels.add(label)
        rows.append({"field": f, "label": label, "values": vals,
                     "differs": len({v for v in vals.values()}) > 1})
    hw_rows = []
    for key in ("form_factor", "rack_units", "desktop", "power_max_w", "redundant_psu", "storage",
                "weight_kg"):
        vals = {r["model_id"]: (r.get("hardware") or {}).get(key) for r in recs}
        if any(v is not None for v in vals.values()):
            hw_rows.append({"field": key, "values": vals})
    ifaces = {r["model_id"]: [f'{i.get("raw")} x {i.get("type")}' for i in
                              ((r.get("hardware") or {}).get("interfaces") or [])
                              if str(i.get("raw", "")).strip() not in ("", "—", "–", "-")] for r in recs}
    rows.sort(key=lambda x: not x["differs"])
    if missing:
        notes.append(f"No FortiGate/FortiWiFi datasheet data for: {', '.join(missing)}. Other product "
                     "lines can only be compared with each other; use get_specs for one model.")
    return {"models": [r["model_id"] for r in recs], "notes": notes, "specs": rows,
            "hardware": hw_rows, "interfaces": ifaces,
            "citations": {r["model_id"]: r["citation"] for r in recs}}


def find_models(kb: Knowledge, filters: dict) -> dict:
    con = kb.need("core")
    mins = filters.get("min_specs") or {}
    maxs = filters.get("max_specs") or {}
    sql = "SELECT m.model_id FROM models m WHERE 1=1"
    params: list = []
    for field, val in mins.items():
        sql += " AND EXISTS (SELECT 1 FROM specs s WHERE s.model_id = m.model_id AND s.field = ? AND s.value >= ?)"
        params += [field, val]
    for field, val in maxs.items():
        sql += " AND EXISTS (SELECT 1 FROM specs s WHERE s.model_id = m.model_id AND s.field = ? AND s.value <= ?)"
        params += [field, val]
    if filters.get("form_factor"):
        sql += " AND m.form_factor = ?"
        params.append(filters["form_factor"])
    if filters.get("family"):
        sql += " AND lower(m.family) = lower(?)"
        params.append(filters["family"])
    if filters.get("desktop") is not None:
        sql += " AND json_extract(m.hardware_json, '$.desktop') = ?"
        params.append(1 if filters["desktop"] else 0)
    sort = filters.get("sort_by") or next(iter(mins), "threat_protection_throughput_mbps")
    sql += (" ORDER BY (SELECT s.value FROM specs s WHERE s.model_id = m.model_id AND s.field = ?) "
            "IS NULL, (SELECT s.value FROM specs s WHERE s.model_id = m.model_id AND s.field = ?)")
    params += [sort, sort]
    limit = int(filters.get("limit") or 20)
    ids = [r[0] for r in con.execute(sql, params).fetchall()][:limit]
    show = list(dict.fromkeys([*mins, *maxs, sort]))
    results = []
    for i in ids:
        rec = _model_record(kb, i, show, detail=False)
        hw = json.loads(con.execute("SELECT hardware_json FROM models WHERE model_id=?", (i,)).fetchone()[0] or "null") or {}
        rec["form_factor_detail"] = hw.get("form_factor")
        results.append(rec)
    return {"filters": filters, "sorted_by": f"{sort} ascending (smallest model that fits first)",
            "results": results,
            "notes": ["Datasheet values are 'up to' figures; check the footnotes for test conditions."]}


# ------------------------------------------------------------------ datasheets, all products

def _product_rows(kb: Knowledge, model: str) -> list[sqlite3.Row]:
    """Product records for 'FS-108F', 'FortiSwitch 108F' or '108F'; fullest datasheet per model."""
    con = kb.datasheets
    if con is None:
        return []
    families = {r["product"]: r["p"] for r in con.execute(
        "SELECT product, substr(model_id, 1, instr(model_id, '-') - 1) AS p FROM products GROUP BY product")}
    text = model.strip()
    names = [text]
    for name in sorted(families, key=len, reverse=True):
        m = re.match(re.escape(name) + r"(?=[^a-z]|$)", text, re.I)
        if m:
            names = [f"{families[name]}-{text[m.end():]}"]
            break
    sql = ("SELECT p.*, d.title, d.url, d.last_updated, "
           "(SELECT count(*) FROM product_specs s WHERE s.product_id = p.id) AS n "
           "FROM products p JOIN ds_docs d ON d.id = p.doc_id WHERE {} ORDER BY n DESC, p.id")
    key = norm_model(names[0])
    if not key:
        return []
    rows = con.execute(sql.format("p.model_norm = ?"), (key,)).fetchall()
    if not rows and re.match(r"[A-Z]{0,2}\d", key):          # bare code such as 108F-POE
        rows = con.execute(sql.format("p.code_norm = ?"), (key,)).fetchall()
    best: dict[str, sqlite3.Row] = {}
    for r in rows:
        best.setdefault(r["model_id"], r)
    return list(best.values())


def _product_record(kb: Knowledge, r: sqlite3.Row, fields: list[str] | None = None) -> dict:
    con = kb.need("datasheets")
    specs, heads = [], []
    for s in con.execute("SELECT * FROM product_specs WHERE product_id = ? ORDER BY ord", (r["id"],)):
        if fields and not any(f.lower().replace("_", " ") in s["label"].lower() for f in fields):
            continue
        specs.append({"section": s["section"], "label": s["label"], "raw": s["value"], "page": s["page"]})
        if s["column_head"] not in heads:
            heads.append(s["column_head"])
    others = [o["title"] for o in con.execute(
        "SELECT DISTINCT d.title FROM products p JOIN ds_docs d ON d.id = p.doc_id "
        "WHERE p.model_id = ? AND p.doc_id != ?", (r["model_id"], r["doc_id"]))]
    rec = {"model_id": r["model_id"], "family": r["product"], "printed_as": heads, "specs": specs,
           "citation": _ds_cite(kb, r, specs[0]["page"] if specs else r["first_page"])}
    if others:
        rec["also_in"] = others
    return rec


def _ds_cite(kb: Knowledge, d, page: int) -> dict:
    return {"document": d["title"], "page": page, "url": _page_url(d["url"], page),
            "library_last_updated": d["last_updated"], "source": kb.source_ref("lib")}


def _compare_products(kb: Knowledge, models: list[str], fields: list[str] | None) -> dict:
    recs, notes, missing = [], [], []
    for m in models:
        rows = _product_rows(kb, m)
        if not rows:
            missing.append(m)
            continue
        if len(rows) > 1:
            notes.append(f"'{m}' matched {', '.join(r['model_id'] for r in rows)}; using "
                         f"{rows[0]['model_id']}. Name the product line to pick another.")
        recs.append(_product_record(kb, rows[0], fields))
    table: dict[tuple, dict] = {}
    for r in recs:
        seen: dict[tuple, int] = {}
        for s in r["specs"]:
            k = (norm_model(s["section"] or ""), norm_model(s["label"]))
            n = seen[k] = seen.get(k, 0) + 1           # repeated labels stay separate rows
            row = table.setdefault((*k, n), {"section": s["section"], "label": s["label"], "values": {}})
            row["values"][r["model_id"]] = s["raw"]
    rows = []
    for row in table.values():
        vals = {r["model_id"]: row["values"].get(r["model_id"]) for r in recs}
        rows.append({**row, "values": vals, "differs": len(set(vals.values())) > 1})
    rows.sort(key=lambda x: not x["differs"])
    if missing:
        notes.append(f"No spec table for: {', '.join(missing)}.")
    if any(None in r["values"].values() for r in rows):
        notes.append("null means that datasheet has no row with this label, not that the feature is absent.")
    return {"models": [r["model_id"] for r in recs], "notes": notes, "specs": rows,
            "citations": {r["model_id"]: r["citation"] for r in recs}}


def list_datasheet_models(kb: Knowledge, product: str | None = None) -> dict:
    out: dict[str, list[str]] = {}
    if kb.core is not None:
        for r in kb.core.execute("SELECT family, model_id FROM models ORDER BY rowid"):
            out.setdefault(r["family"], []).append(r["model_id"])
    if kb.datasheets is not None:
        for r in kb.datasheets.execute("SELECT product, model_id FROM products GROUP BY model_id ORDER BY min(id)"):
            out.setdefault(r["product"], []).append(r["model_id"])
    if product:
        p = norm_model(product)
        out = {k: v for k, v in out.items() if p in norm_model(k) or norm_model(k) in p}
    notes = [] if out else ["No product line with spec tables matches; try search_datasheets."]
    return {"product_filter": product, "models": out, "notes": notes}


def search_datasheets(kb: Knowledge, query: str, product: str | None = None, k: int = 6) -> dict:
    con = kb.need("datasheets")
    allowed, notes = None, []
    if product:
        p = norm_model(product)
        allowed = {r["id"] for r in con.execute("SELECT id, title, slug FROM ds_docs")
                   if p in norm_model(r["title"]) or p in norm_model(r["slug"])}
        if not allowed:
            notes.append(f"No datasheet title matched '{product}'; searched all datasheets.")
            allowed = None
    results = []
    for cid, score in hybrid(con, query, allowed, k):
        r = con.execute("SELECT c.page, c.text, d.title, d.url, d.last_updated FROM chunks c "
                        "JOIN ds_docs d ON d.id = c.guide_id WHERE c.id = ?", (cid,)).fetchone()
        results.append({"datasheet": r["title"], "page": r["page"], "score": round(score, 4),
                        "text": r["text"], "citation": _ds_cite(kb, r, r["page"])})
    return {"query": query, "product_filter": product, "notes": notes, "results": results}


# ------------------------------------------------------------------ admin guides

def _admin_guides(kb: Knowledge, product: str | None, version: str | None) -> list[sqlite3.Row]:
    con = kb.need("admin")
    rows = con.execute("SELECT * FROM ag_guides").fetchall()
    if product:
        p = product.lower().replace(" ", "")
        alias = {"fortigate": "fortios", "fortiwifi": "fortiap", "fortiswitch": "fortiswitchos",
                 "fmg": "fortimanager", "faz": "fortianalyzer", "fos": "fortios"}
        p = alias.get(p, p)
        rows = [r for r in rows if p in r["product"].lower().replace(" ", "") or p == r["slug"]]
    if version:
        rows = [r for r in rows if r["version"].startswith(version) or version.startswith(r["minor"])]
    else:
        newest: dict[str, sqlite3.Row] = {}
        for r in rows:
            key = r["product"]
            cur = newest.get(key)
            if cur is None or tuple(map(int, r["minor"].split("."))) > tuple(map(int, cur["minor"].split("."))):
                newest[key] = r
        rows = list(newest.values())
    return rows


def _admin_cite(kb: Knowledge, g, page: int) -> dict:
    return {"document": f"{g['product']} {g['version']} {g['guide_title']}", "page": page,
            "url": _page_url(g["source_pdf"], page), "web": g["source_page"],
            "source": kb.source_ref("ag")}


def search_admin_guide(kb: Knowledge, query: str, product: str | None = None,
                       version: str | None = None, k: int = 6) -> dict:
    con = kb.need("admin")
    guides = _admin_guides(kb, product, version)
    if not guides:
        avail = [f"{r['product']} {r['minor']}" for r in con.execute("SELECT * FROM ag_guides")]
        return {"query": query, "results": [], "notes": [f"No admin guide matches. Available: {', '.join(avail)}"]}
    gmap = {g["id"]: g for g in guides}
    hits = hybrid(con, query, set(gmap), k)
    results = []
    for cid, score in hits:
        c = con.execute("SELECT c.*, s.title AS section_title, s.chapter FROM chunks c "
                        "JOIN sections s ON s.id = c.section_id WHERE c.id = ?", (cid,)).fetchone()
        g = gmap[c["guide_id"]]
        results.append({"product": g["product"], "version": g["version"], "chapter": c["chapter"],
                        "section": c["section_title"], "section_id": c["section_id"],
                        "heading_path": c["heading_path"], "page": c["page"], "score": round(score, 4),
                        "text": c["text"], "citation": _admin_cite(kb, g, c["page"])})
    return {"query": query, "searched": [f"{g['product']} {g['version']}" for g in guides],
            "results": results}


def get_admin_section(kb: Knowledge, section_id: int, max_chars: int = 40000) -> dict:
    con = kb.need("admin")
    s = con.execute("SELECT * FROM sections WHERE id = ?", (section_id,)).fetchone()
    if not s:
        return {"error": f"No section {section_id}."}
    g = con.execute("SELECT * FROM ag_guides WHERE id = ?", (s["guide_id"],)).fetchone()
    body = s["body"]
    truncated = len(body) > max_chars
    return {"product": g["product"], "version": g["version"], "chapter": s["chapter"],
            "title": s["title"], "pages": [s["page_start"], s["page_end"]],
            "text": body[:max_chars], "truncated": truncated,
            "notes": ["Text cut at max_chars; use search_admin_guide for later parts."] if truncated else [],
            "citation": _admin_cite(kb, g, s["page_start"])}


# ------------------------------------------------------------------ sources

def list_sources(kb: Knowledge) -> dict:
    out = {"database_folder": str(kb.db_dir), "builds": kb.info, "update": fetch.status()}
    if kb.core is not None:
        out["ordering_guides"] = [dict(r) for r in kb.core.execute(
            "SELECT title, category, status, url FROM og_guides ORDER BY category, title")]
        out["datasheet_models"] = kb.core.execute("SELECT count(*) FROM models").fetchone()[0]
        out["datasheet_families"] = [r[0] for r in kb.core.execute("SELECT DISTINCT family FROM models")]
    if kb.datasheets is not None:
        out["datasheets"] = [dict(r) for r in kb.datasheets.execute(
            "SELECT title, last_updated, url FROM ds_docs ORDER BY title")]
        out["product_spec_models"] = {r[0]: r[1] for r in kb.datasheets.execute(
            "SELECT product, count(DISTINCT model_id) FROM products GROUP BY product ORDER BY product")}
    if kb.admin is not None:
        out["admin_guides"] = [f"{r['product']} {r['version']} {r['guide_title']}" for r in
                               kb.admin.execute("SELECT * FROM ag_guides ORDER BY product, minor")]
    return out
