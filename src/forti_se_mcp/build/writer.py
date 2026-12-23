"""Write forti-core.db, forti-admin.db and forti-datasheets.db."""

from __future__ import annotations

import gzip
import hashlib
import json
import shutil
import sqlite3
import time
from datetime import datetime, timezone
from pathlib import Path

import sqlite_vec

from .. import embed
from . import ag, ds, library, og
from .sources import Source

SCHEMA_VERSION = "1"
OG_CHUNK = 2000


def _connect(path: Path) -> sqlite3.Connection:
    if path.exists():
        path.unlink()
    con = sqlite3.connect(path)
    con.enable_load_extension(True)
    sqlite_vec.load(con)
    con.enable_load_extension(False)
    con.execute("PRAGMA journal_mode=OFF")
    con.execute("PRAGMA synchronous=OFF")
    return con


def _text_hash(text: str) -> str:
    return hashlib.sha256((embed.MODEL + "\0" + text).encode()).hexdigest()[:32]


def _previous_vectors(prev: Path | None) -> dict[str, bytes]:
    """Reuse embeddings from an earlier build of the same DB, keyed by text hash."""
    if not prev or not prev.exists():
        return {}
    con = sqlite3.connect(prev)
    con.enable_load_extension(True)
    sqlite_vec.load(con)
    try:
        rows = con.execute("SELECT c.text_hash, v.embedding FROM chunks c "
                           "JOIN chunks_vec v ON v.rowid = c.id").fetchall()
    except sqlite3.Error:
        rows = []
    con.close()
    return dict(rows)


def _embed_chunks(con: sqlite3.Connection, items: list[tuple[int, str, str]], prev: dict[str, bytes],
                  log) -> None:
    """items: (chunk_id, text_hash, text_to_embed)."""
    todo = [(i, h, t) for i, h, t in items if h not in prev]
    log(f"  embeddings: {len(items) - len(todo)} reused, {len(todo)} to compute")
    for i, h, _ in items:
        if h in prev:
            con.execute("INSERT INTO chunks_vec(rowid, embedding) VALUES (?, ?)", (i, prev[h]))
    t0, done = time.time(), 0
    step = 512
    for k in range(0, len(todo), step):
        batch = todo[k:k + step]
        for (i, _, _), vec in zip(batch, embed.embed_passages([t for _, _, t in batch])):
            con.execute("INSERT INTO chunks_vec(rowid, embedding) VALUES (?, ?)", (i, vec))
        done += len(batch)
        log(f"  embedded {done}/{len(todo)} ({time.time() - t0:.0f}s)")


def _build_info(con: sqlite3.Connection, sources: list[Source], kind: str) -> dict:
    info = {
        "db": kind,
        "schema_version": SCHEMA_VERSION,
        "built_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "embedding_model": embed.MODEL,
        "embedding_dim": str(embed.DIM),
    }
    for s in sources:
        info[f"source_{s.key}_repo"] = f"{s.url}"
        info[f"source_{s.key}_sha"] = s.sha
        info[f"source_{s.key}_date"] = s.commit_date
    con.execute("CREATE TABLE build_info(key TEXT PRIMARY KEY, value TEXT)")
    con.executemany("INSERT INTO build_info VALUES (?, ?)", info.items())
    return info


CORE_SCHEMA = f"""
CREATE TABLE og_guides(id INTEGER PRIMARY KEY, slug TEXT UNIQUE, title TEXT, category TEXT,
  url TEXT, status TEXT, md_path TEXT);
CREATE TABLE og_pages(guide_id INTEGER, page INTEGER, text TEXT, PRIMARY KEY(guide_id, page));
CREATE TABLE sku_mentions(id INTEGER PRIMARY KEY, sku TEXT, sku_norm TEXT, guide_id INTEGER,
  page INTEGER, line TEXT, context TEXT, kind TEXT, row_label TEXT, model_id TEXT,
  model_confidence TEXT, truncated INTEGER, repaired INTEGER);
CREATE INDEX sku_norm_ix ON sku_mentions(sku_norm);
CREATE INDEX sku_model_ix ON sku_mentions(model_id);
CREATE TABLE models(model_id TEXT PRIMARY KEY, model TEXT, family TEXT, form_factor TEXT,
  codes_json TEXT, datasheet_title TEXT, datasheet_url TEXT, spec_url TEXT, hardware_json TEXT,
  vm_json TEXT, footnotes_json TEXT, other_json TEXT);
CREATE TABLE model_alias(alias TEXT, model_id TEXT, PRIMARY KEY(alias, model_id));
CREATE TABLE specs(model_id TEXT, field TEXT, value REAL, raw TEXT, label TEXT, notes_json TEXT,
  PRIMARY KEY(model_id, field));
CREATE TABLE spec_units(field TEXT PRIMARY KEY, unit TEXT);
CREATE TABLE chunks(id INTEGER PRIMARY KEY, guide_id INTEGER, page INTEGER, heading TEXT,
  text TEXT, text_hash TEXT);
CREATE VIRTUAL TABLE chunks_fts USING fts5(heading, text, content='chunks', content_rowid='id',
  tokenize='porter unicode61');
CREATE VIRTUAL TABLE chunks_vec USING vec0(embedding float[{embed.DIM}]);
"""

ADMIN_SCHEMA = f"""
CREATE TABLE ag_guides(id INTEGER PRIMARY KEY, product TEXT, slug TEXT, minor TEXT, version TEXT,
  guide_title TEXT, source_pdf TEXT, source_page TEXT);
CREATE TABLE sections(id INTEGER PRIMARY KEY, guide_id INTEGER, path TEXT, chapter TEXT,
  title TEXT, page_start INTEGER, page_end INTEGER, body TEXT);
CREATE TABLE chunks(id INTEGER PRIMARY KEY, guide_id INTEGER, section_id INTEGER,
  heading_path TEXT, page INTEGER, text TEXT, text_hash TEXT);
CREATE INDEX chunks_guide_ix ON chunks(guide_id);
CREATE VIRTUAL TABLE chunks_fts USING fts5(heading_path, text, content='chunks', content_rowid='id',
  tokenize='porter unicode61');
CREATE VIRTUAL TABLE chunks_vec USING vec0(embedding float[{embed.DIM}]);
"""


DATASHEET_SCHEMA = f"""
CREATE TABLE ds_docs(id INTEGER PRIMARY KEY, slug TEXT UNIQUE, title TEXT, url TEXT, last_updated TEXT);
CREATE TABLE products(id INTEGER PRIMARY KEY, model_id TEXT, model_norm TEXT, code_norm TEXT,
  product TEXT, doc_id INTEGER, first_page INTEGER);
CREATE INDEX products_norm_ix ON products(model_norm);
CREATE INDEX products_code_ix ON products(code_norm);
CREATE TABLE product_specs(product_id INTEGER, ord INTEGER, section TEXT, label TEXT, value TEXT,
  page INTEGER, column_head TEXT, PRIMARY KEY(product_id, ord));
CREATE TABLE chunks(id INTEGER PRIMARY KEY, guide_id INTEGER, page INTEGER, text TEXT, text_hash TEXT);
CREATE VIRTUAL TABLE chunks_fts USING fts5(text, content='chunks', content_rowid='id',
  tokenize='porter unicode61');
CREATE VIRTUAL TABLE chunks_vec USING vec0(embedding float[{embed.DIM}]);
"""


def _split_page(text: str) -> list[str]:
    if len(text) <= OG_CHUNK:
        return [text]
    out, buf = [], ""
    for line in text.splitlines():
        if buf and len(buf) + len(line) > OG_CHUNK:
            out.append(buf.strip())
            buf = ""
        buf += line + "\n"
    if buf.strip():
        out.append(buf.strip())
    return out


def build_core(out: Path, og_src: Source, ds_src: Source, prev: Path | None, log=print) -> dict:
    path = out / "forti-core.db"
    prev_vecs = _previous_vectors(prev)
    con = _connect(path)
    con.executescript(CORE_SCHEMA)

    log("ordering guides…")
    guides = og.load_guides(og_src.path)
    items = []
    n_sku = 0
    for gid, g in enumerate(guides, 1):
        con.execute("INSERT INTO og_guides VALUES (?,?,?,?,?,?,?)",
                    (gid, g.slug, g.title, g.category, g.url, g.status,
                     f"fortinet_ordering_guides/{g.rel_path}"))
        for pg in g.pages:
            con.execute("INSERT INTO og_pages VALUES (?,?,?)", (gid, pg.page, pg.text))
            heading = " / ".join(l.strip() for l in pg.text_lines[:2] if l.strip())[:200]
            for part in _split_page(pg.text):
                h = _text_hash(part)
                cur = con.execute("INSERT INTO chunks(guide_id,page,heading,text,text_hash) "
                                  "VALUES (?,?,?,?,?)", (gid, pg.page, heading, part, h))
                items.append((cur.lastrowid, h, f"{g.title} ordering guide\n{part}"))
        for m in og.mentions(g):
            con.execute("INSERT INTO sku_mentions(sku,sku_norm,guide_id,page,line,context,kind,"
                        "row_label,model_id,model_confidence,truncated,repaired) "
                        "VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                        (m.sku, m.sku.upper(), gid, m.page, m.line, m.context, m.kind,
                         m.row_label, m.model_id, m.model_confidence, int(m.truncated),
                         int(m.repaired)))
            n_sku += 1
    log(f"  {len(guides)} guides, {n_sku} SKU mentions, {len(items)} chunks")

    log("datasheets…")
    records, aliases, units = ds.load(ds_src.path)
    for r in records:
        src = r.get("source", {})
        con.execute("INSERT INTO models VALUES (?,?,?,?,?,?,?,?,?,?,?,?)", (
            r["model_id"], r["model"], r["_family"], r["form_factor"], json.dumps(r["_codes"]),
            src.get("title"), src.get("url"), src.get("spec_url"),
            json.dumps(r.get("hardware"), ensure_ascii=False),
            json.dumps(r.get("vm"), ensure_ascii=False),
            json.dumps(r.get("footnotes"), ensure_ascii=False),
            json.dumps(r.get("other"), ensure_ascii=False)))
        for f, v in r["specs"].items():
            val = v.get("value")
            num = val if isinstance(val, (int, float)) and not isinstance(val, bool) else None
            raw = v.get("raw") or (", ".join(map(str, val)) if isinstance(val, list) else val)
            con.execute("INSERT INTO specs VALUES (?,?,?,?,?,?)",
                        (r["model_id"], f, num, raw, v.get("label"),
                         json.dumps(v.get("notes", []))))
    con.executemany("INSERT OR IGNORE INTO model_alias VALUES (?,?)", aliases)
    if isinstance(units, dict):
        con.executemany("INSERT OR IGNORE INTO spec_units VALUES (?,?)",
                        [(k, json.dumps(v) if not isinstance(v, str) else v) for k, v in units.items()])
    log(f"  {len(records)} models")

    con.execute("INSERT INTO chunks_fts(chunks_fts) VALUES ('rebuild')")
    _embed_chunks(con, items, prev_vecs, log)
    info = _build_info(con, [og_src, ds_src], "core")
    con.commit()
    con.execute("VACUUM")
    con.close()
    return info


def build_admin(out: Path, ag_src: Source, prev: Path | None, log=print) -> dict:
    path = out / "forti-admin.db"
    prev_vecs = _previous_vectors(prev)
    con = _connect(path)
    con.executescript(ADMIN_SCHEMA)
    log("admin guides…")
    guides = ag.load_guides(ag_src.path)
    items = []
    for gid, g in enumerate(guides, 1):
        con.execute("INSERT INTO ag_guides VALUES (?,?,?,?,?,?,?,?)",
                    (gid, g.product, g.slug, g.minor, g.version, g.guide_title, g.source_pdf,
                     g.source_page))
        for s in g.sections:
            cur = con.execute("INSERT INTO sections(guide_id,path,chapter,title,page_start,page_end,"
                              "body) VALUES (?,?,?,?,?,?,?)",
                              (gid, s.path, s.chapter, s.title, s.page_start, s.page_end, s.body))
            sid = cur.lastrowid
            for c in s.chunks:
                h = _text_hash(c.text)
                hp = f"{s.chapter} > {c.heading_path}" if s.chapter and not c.heading_path.startswith(s.chapter) else c.heading_path
                cur = con.execute("INSERT INTO chunks(guide_id,section_id,heading_path,page,text,"
                                  "text_hash) VALUES (?,?,?,?,?,?)", (gid, sid, hp, c.page, c.text, h))
                items.append((cur.lastrowid, h, f"{g.product} {g.minor} | {hp}\n{c.text}"))
        log(f"  {g.product} {g.minor}: {len(g.sections)} sections")
    log(f"  {len(items)} chunks")
    con.execute("INSERT INTO chunks_fts(chunks_fts) VALUES ('rebuild')")
    _embed_chunks(con, items, prev_vecs, log)
    info = _build_info(con, [ag_src], "admin")
    con.commit()
    con.execute("VACUUM")
    con.close()
    return info


def build_datasheets(out: Path, ds_src: Source, prev: Path | None, log=print) -> dict | None:
    loaded = library.load(ds_src.path)
    if loaded is None:
        log("datasheet library… not in ds-grabber yet, skipped")
        return None
    docs, products = loaded
    log("datasheet library…")
    prev_vecs = _previous_vectors(prev)
    con = _connect(out / "forti-datasheets.db")
    con.executescript(DATASHEET_SCHEMA)
    ids, items = {}, []
    for did, d in enumerate(docs, 1):
        ids[d.slug] = did
        con.execute("INSERT INTO ds_docs VALUES (?,?,?,?,?)", (did, d.slug, d.title, d.url, d.last_updated))
        for page, text in d.chunks:
            embed_text = f"{d.title}\n{text}"
            h = _text_hash(embed_text)
            cur = con.execute("INSERT INTO chunks(guide_id,page,text,text_hash) VALUES (?,?,?,?)",
                              (did, page, text, h))
            items.append((cur.lastrowid, h, embed_text))
    for pid, p in enumerate(products, 1):
        con.execute("INSERT INTO products VALUES (?,?,?,?,?,?,?)",
                    (pid, p["model_id"], library.norm_model(p["model_id"]),
                     library.norm_model(p["model_id"].partition("-")[2]), p["product"],
                     ids[p["doc"]], p["pages"][0]))
        con.executemany("INSERT INTO product_specs VALUES (?,?,?,?,?,?,?)",
                        [(pid, i, s["section"], s["label"], s["value"], s["page"], s["column"])
                         for i, s in enumerate(p["specs"])])
    log(f"  {len(docs)} datasheets, {len(products)} product records, {len(items)} chunks")
    con.execute("INSERT INTO chunks_fts(chunks_fts) VALUES ('rebuild')")
    _embed_chunks(con, items, prev_vecs, log)
    info = _build_info(con, [ds_src], "datasheets")
    con.commit()
    con.execute("VACUUM")
    con.close()
    return info


def package(out: Path, infos: dict[str, dict]) -> dict:
    """Gzip the DBs and write build_info.json with sizes and sha256 values."""
    manifest = {"built_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                "schema_version": SCHEMA_VERSION, "files": {}, "sources": {}}
    for name, info in infos.items():
        for k, v in info.items():
            if k.startswith("source_"):
                manifest["sources"][k[len("source_"):]] = v
        db = out / name
        gz = out / (name + ".gz")
        with open(db, "rb") as f, gzip.open(gz, "wb", compresslevel=6) as g:
            shutil.copyfileobj(f, g)
        manifest["files"][name] = {
            "sha256": hashlib.sha256(db.read_bytes()).hexdigest(),
            "bytes": db.stat().st_size,
            "gz_bytes": gz.stat().st_size,
        }
    shas = "".join(manifest["sources"].get(f"{k}_sha", "") for k in ("og", "ds", "ag"))
    manifest["build_id"] = (manifest["built_at"][:10].replace("-", "") + "-"
                            + hashlib.sha256(shas.encode()).hexdigest()[:8])
    (out / "build_info.json").write_text(json.dumps(manifest, indent=2))
    return manifest
