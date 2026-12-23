"""All-product datasheet library (ds-grabber data/library) -> documents and product specs."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from pathlib import Path

from .ag import parse_front_matter

_PAGE = re.compile(r"^<!-- page (\d+) -->$", re.M)
_LEGAL = re.compile(r"^(www\.fortinet\.com\s+)?Copyright ©", re.I)
TARGET = 1500


@dataclass
class Doc:
    slug: str
    title: str
    url: str
    last_updated: str | None
    chunks: list[tuple[int, str]] = field(default_factory=list)     # (page, text)


def norm_model(text: str) -> str:
    """'FS-108F-POE' / 'fs 108f poe' -> 'FS108FPOE'."""
    return re.sub(r"[^A-Z0-9]", "", text.upper())


def split_page(text: str) -> list[str]:
    """Pieces of about TARGET characters. A split table repeats its header row."""
    out: list[str] = []
    buf = ""
    for block in re.split(r"\n\s*\n", text.strip()):
        lines = block.splitlines()
        is_table = len(lines) > 2 and lines[1].startswith("|---")
        head = "\n".join(lines[:2]) + "\n" if is_table else ""
        if len(buf) + len(block) <= TARGET:
            buf += block + "\n\n"
            continue
        if buf.strip():
            out.append(buf.strip())
        buf = head
        for line in lines[2:] if is_table else lines:
            if len(buf) > len(head) and len(buf) + len(line) > TARGET:
                out.append(buf.strip())
                buf = head
            buf += line + "\n"
        buf += "\n"
    if buf.strip():
        out.append(buf.strip())
    return out


def load(root: Path) -> tuple[list[Doc], list[dict]] | None:
    """(documents, product records), or None when ds-grabber has no library yet."""
    base = root / "data" / "library"
    if not (base / "specs.json").exists():
        return None
    docs = []
    for f in sorted((base / "docs").glob("*.md")):
        meta, body = parse_front_matter(f.read_text(encoding="utf-8"))
        last = meta.get("last_updated")
        d = Doc(f.stem, meta["title"], meta["url"], None if last in (None, "null", "") else last)
        parts = _PAGE.split(body)
        for no, text in zip(parts[1::2], parts[2::2]):
            if not _LEGAL.match(text.strip()):
                d.chunks += [(int(no), c) for c in split_page(text)]
        docs.append(d)
    return docs, json.loads((base / "specs.json").read_text(encoding="utf-8"))["models"]
