"""Admin guides (ag-grabber) -> guides, sections, chunks."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from pathlib import Path

_PAGE = re.compile(r"^<!-- page (\d+) -->\s*$")
_HEAD = re.compile(r"^(#{1,4})\s+(.*\S)\s*$")
TARGET = 1500     # characters per chunk, roughly 350 tokens
MAX = 2400


@dataclass
class Chunk:
    heading_path: str
    page: int
    text: str


@dataclass
class Section:
    path: str               # e.g. sd-wan/overlay.md (relative to the guide folder)
    chapter: str
    title: str
    page_start: int
    page_end: int
    body: str
    chunks: list[Chunk] = field(default_factory=list)


@dataclass
class AdminGuide:
    product: str
    slug: str
    minor: str
    version: str
    guide_title: str
    source_pdf: str
    source_page: str
    sections: list[Section]


def parse_front_matter(text: str) -> tuple[dict, str]:
    if not text.startswith("---"):
        return {}, text
    end = text.index("\n---", 3)
    meta = {}
    for line in text[3:end].strip().splitlines():
        k, _, v = line.partition(":")
        v = v.strip()
        if v.startswith("["):
            v = json.loads(v)
        elif v.startswith('"'):
            v = json.loads(v)
        meta[k.strip()] = v
    return meta, text[end + 4:].lstrip("\n")


def chunk_body(body: str, base_path: str, first_page: int) -> list[Chunk]:
    """Split on headings; merge small pieces, split big ones on paragraphs.

    Every chunk keeps the page it starts on and the heading trail above it.
    """
    pieces: list[tuple[list[str], int, list[str]]] = []   # (trail, page, lines)
    trail: list[tuple[int, str]] = []
    page = first_page
    cur: list[str] = []
    cur_page = page
    cur_trail: list[str] = []

    def flush():
        if any(l.strip() for l in cur):
            pieces.append((cur_trail, cur_page, cur[:]))

    in_code = False
    for line in body.splitlines():
        if line.startswith("```"):
            in_code = not in_code
            cur.append(line)
            continue
        if in_code:
            cur.append(line)
            continue
        pm = _PAGE.match(line)
        if pm:
            page = int(pm.group(1))
            if not any(l.strip() for l in cur):
                cur_page = page
            else:
                cur.append(f"\x00P{page}")   # sentinel: page break inside a piece
            continue
        hm = _HEAD.match(line)
        if hm and len(hm.group(1)) <= 3:
            flush()
            level = len(hm.group(1))
            trail = [t for t in trail if t[0] < level] + [(level, hm.group(2))]
            cur, cur_page, cur_trail = [line], page, [t[1] for t in trail]
            continue
        cur.append(line)
    flush()

    chunks: list[Chunk] = []
    buf_text, buf_page, buf_trail = "", None, None
    for tr, pg, lines in pieces:
        text = "\n".join(lines).strip()
        if buf_text and (len(buf_text) + len(text) <= TARGET or len(_clean(buf_text)) < 200):
            buf_text += "\n\n" + text
            continue
        if buf_text:
            chunks.extend(_split(buf_trail, buf_page, buf_text))
        buf_text, buf_page, buf_trail = text, pg, tr
    if buf_text:
        chunks.extend(_split(buf_trail, buf_page, buf_text))
    return chunks


_SENT = re.compile(r"^\x00P(\d+)$", re.M)


def _clean(text: str) -> str:
    text = re.sub(r"\n{3,}", "\n\n", _SENT.sub("", text)).strip()
    if len(re.findall(r"^```", text, re.M)) % 2:
        text += "\n```"   # a split inside a CLI block: keep the fences balanced
    return text


def _paras(text: str) -> list[str]:
    """Paragraphs, with any paragraph longer than TARGET cut on line breaks."""
    out = []
    for para in re.split(r"\n\s*\n", text):
        if len(para) <= TARGET:
            out.append(para)
            continue
        buf = ""
        for line in para.splitlines():
            if buf and len(buf) + len(line) > TARGET:
                out.append(buf)
                buf = ""
            buf += line + "\n"
        if buf:
            out.append(buf)
    return out


def _split(trail: list[str], page: int, text: str) -> list[Chunk]:
    path = " > ".join(trail)
    if len(text) <= MAX:
        return [Chunk(path, page, _clean(text))]
    out, buf, buf_page = [], "", page
    cur_page = page
    for para in _paras(text):
        if buf and len(buf) + len(para) > TARGET:
            out.append(Chunk(path, buf_page, _clean(buf)))
            buf, buf_page = "", cur_page
        for m in _SENT.finditer(para):
            cur_page = int(m.group(1))
        if not _clean(para) and not buf:
            buf_page = cur_page
        buf += para + "\n\n"
    if _clean(buf):
        out.append(Chunk(path, buf_page, _clean(buf)))
    return [c for c in out if c.text]


def load_guides(root: Path) -> list[AdminGuide]:
    base = root / "admin_guides"
    guides: list[AdminGuide] = []
    for gdir in sorted(p for p in base.glob("*/*") if p.is_dir()):
        slug, minor = gdir.parent.name, gdir.name
        sections: list[Section] = []
        head: dict | None = None
        for f in sorted(gdir.rglob("*.md")):
            rel = f.relative_to(gdir).as_posix()
            if rel == "README.md":
                continue
            meta, body = parse_front_matter(f.read_text(encoding="utf-8"))
            if not meta:
                continue
            head = head or meta
            pages = meta.get("pages") or [0, 0]
            sec = Section(path=rel, chapter=meta.get("chapter", ""), title=meta.get("title", ""),
                          page_start=int(pages[0]), page_end=int(pages[-1]), body=body)
            sec.chunks = chunk_body(body, rel, sec.page_start)
            sections.append(sec)
        if not head:
            continue
        sections.sort(key=lambda s: (s.page_start, s.path))
        guides.append(AdminGuide(product=head["product"], slug=slug, minor=minor,
                                 version=head["version"], guide_title=head["guide"],
                                 source_pdf=head["source_pdf"], source_page=head["source_page"],
                                 sections=sections))
    return guides
