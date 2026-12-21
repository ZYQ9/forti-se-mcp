"""Ordering guides (og-grabber) -> guides, pages, SKU mentions."""

from __future__ import annotations

import csv
import re
from dataclasses import dataclass, field
from pathlib import Path

from . import skus as S

_TABLE = re.compile(r"^\*\*Table (\d+)\.\d+\*\*\s*$")
_PAGENUM = re.compile(r"^\s*(\d{1,3})\s*$")


@dataclass
class Page:
    page: int
    text_lines: list[str]          # flat extracted text
    table_lines: list[str] = field(default_factory=list)

    @property
    def text(self) -> str:
        body = "\n".join(self.text_lines).strip()
        tables = "\n".join(self.table_lines).strip()
        return body + ("\n\n" + tables if tables else "")


@dataclass
class Guide:
    slug: str
    title: str
    category: str
    url: str
    status: str
    rel_path: str
    pages: list[Page]


def split_pages(md: str) -> list[Page]:
    """Split og-grabber Markdown into PDF pages.

    Each page's text ends with its footer page number on a line of its own,
    and pdfplumber's tables for that page follow as ``**Table N.x**`` blocks.
    """
    lines = md.splitlines()
    if lines and lines[0].startswith("# "):
        lines = lines[1:]
    pages: dict[int, Page] = {}
    buf: list[str] = []
    last = 0
    table_page: int | None = None
    for line in lines:
        t = _TABLE.match(line)
        if t:
            table_page = int(t.group(1))
            pages.setdefault(table_page, Page(table_page, []))
            pages[table_page].table_lines.append(line)
            continue
        if table_page is not None:
            if line.startswith("|") or not line.strip():
                pages[table_page].table_lines.append(line)
                continue
            table_page = None
        n = _PAGENUM.match(line)
        if n:
            k = int(n.group(1))
            if k == last + 1 or (last == 0 and 1 <= k <= 4):
                pg = pages.setdefault(k, Page(k, []))
                pg.text_lines = buf + pg.text_lines
                buf, last = [], k
                continue
        buf.append(line)
    if any(x.strip() for x in buf):
        k = last + 1
        pages.setdefault(k, Page(k, [])).text_lines.extend(buf)
    return [pages[k] for k in sorted(pages)]


def load_guides(root: Path) -> list[Guide]:
    base = root / "fortinet_ordering_guides"
    rows = list(csv.DictReader(open(base / "manifest.csv", encoding="utf-8")))
    guides: dict[str, Guide] = {}
    for r in rows:
        rel = re.sub(r"\.pdf$", ".md", r["local_path"])
        f = base / rel
        if not f.exists():
            continue
        slug = f.stem
        if slug in guides:          # same guide listed under two categories
            g = guides[slug]
            if r["category"] not in g.category:
                g.category += "; " + r["category"]
            continue
        guides[slug] = Guide(slug=slug, title=r["title"], category=r["category"],
                             url=r["url"], status=r["status"], rel_path=rel,
                             pages=split_pages(f.read_text(encoding="utf-8")))
    return sorted(guides.values(), key=lambda g: g.slug)


@dataclass
class Mention:
    sku: str
    page: int
    line: str
    context: str
    kind: str
    row_label: str
    model_id: str | None
    model_confidence: str     # sku / header / none
    truncated: bool
    repaired: bool


_CELL_WRAP = re.compile(r"(?<=[A-Z0-9])-\s+(?=\d|DD)")
_FAMILY_WORD = {"FORTIGATE RUGGED": "FGR", "FORTIGATE": "FG", "FORTIWIFI": "FWF",
                "FORTISWITCH": "FS", "FORTIAP": "FAP"}


def _cells(line: str) -> list[str]:
    return [_CELL_WRAP.sub("-", c.strip()) for c in line.strip().strip("|").split("|")]


def _family(text: str) -> str | None:
    up = text.upper()
    for word, fam in _FAMILY_WORD.items():
        if up.startswith(word):
            return fam
    return None


def _service_family(sku: str, default: str | None) -> str | None:
    code = sku.split("-")[2] if sku.count("-") >= 2 else ""
    if code.startswith(("FW", "WF", "W0")):
        return "FWF"
    return default


def _table_mentions(pg: Page):
    """Yield (sku, line, label, column_model, conf) from pdfplumber table rows."""
    colmap: dict[int, str] = {}
    family: str | None = None
    for ln in pg.table_lines:
        if not ln.startswith("|") or set(ln) <= set("|- "):
            continue
        cells = _cells(ln)
        codes = [bool(S._MODEL_CODE.match(c)) for c in cells[1:]]
        if cells and sum(codes) >= 2:
            family = _family(cells[0]) or family
            colmap = {i + 1: c for i, c in enumerate(cells[1:]) if S._MODEL_CODE.match(c)}
            continue
        label = cells[0] if cells else ""
        for ci, cell in enumerate(cells):
            for s in S.extract_skus([cell]):
                yield s, ln, label if ci else "", colmap.get(ci), family


def mentions(guide: Guide) -> list[Mention]:
    out: list[Mention] = []
    by_key: dict[tuple[str, int], Mention] = {}
    # Hardware models named anywhere in the guide, for decoding service SKUs.
    known: set[str] = set()
    for pg in guide.pages:
        for s in S.extract_skus(pg.text_lines):
            m = S.hardware_model(s.sku)
            if m:
                known.add(m)
    default_family = "FG" if any(k.startswith("FG-") for k in known) else None

    def add(m: Mention):
        key = (m.sku, m.page)
        old = by_key.get(key)
        rank = {"sku": 3, "column": 2, "header": 2, "decoded": 1, "none": 0}
        if old is None:
            by_key[key] = m
            out.append(m)
        elif rank[m.model_confidence] > rank[old.model_confidence] or (old.truncated and not m.truncated):
            out[out.index(old)] = m
            by_key[key] = m

    def resolve(sku: str, family: str | None, codes_in_scope: list[str] | None):
        model = S.hardware_model(sku)
        if model:
            return model, "sku"
        codes = S.decode_service_model_code(sku)
        fam = _service_family(sku, family)
        if codes_in_scope is not None and fam:
            hit = [c for c in codes if c in codes_in_scope]
            if len(hit) == 1:
                return f"{fam}-{hit[0]}", "header"
        cands = {k for k in known for c in codes if k.split("-", 1)[1] == c}
        if fam:
            cands = {k for k in cands if k.startswith(fam + "-")}
        if len(cands) == 1:
            return cands.pop(), "decoded"
        return None, "none"

    for pg in guide.pages:
        lines = pg.text_lines
        header_at: dict[int, tuple[str, list[str]] | None] = {}
        header = None
        for i, ln in enumerate(lines):
            header = S.header_models(ln) or header
            header_at[i] = header
        for s in S.extract_skus(lines):
            h = header_at.get(s.line_no)
            model, conf = resolve(s.sku, h[0] if h else default_family, h[1] if h else None)
            lo, hi = max(0, s.line_no - 2), min(len(lines), s.line_no + 3)
            add(Mention(sku=s.sku, page=pg.page, line=lines[s.line_no].strip(),
                        context="\n".join(lines[lo:hi]).strip(),
                        kind=S.classify(s.sku, s.row_label), row_label=s.row_label,
                        model_id=model, model_confidence=conf,
                        truncated=s.truncated, repaired=s.repaired))
        for s, ln, label, colcode, family in _table_mentions(pg):
            fam = _service_family(s.sku, family or default_family)
            model, conf = S.hardware_model(s.sku), "sku"
            decoded = S.decode_service_model_code(s.sku)
            if not model and colcode and fam and (not decoded or colcode in decoded):
                model, conf = f"{fam}-{colcode}", "column"
            if not model:
                model, conf = resolve(s.sku, fam, None)
            add(Mention(sku=s.sku, page=pg.page, line=ln.strip(), context=ln.strip(),
                        kind=S.classify(s.sku, label), row_label=label,
                        model_id=model, model_confidence=conf,
                        truncated=s.truncated, repaired=False))
    return out
