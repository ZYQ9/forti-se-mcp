"""Datasheets (ds-grabber data/models.json + data/index.json) -> model records."""

from __future__ import annotations

import json
import re
from pathlib import Path


def load(root: Path) -> tuple[list[dict], list[tuple[str, str]]]:
    """Return (records, [(alias, model_id)]).

    Aliases are '<prefix>-<code>' (FG-50G, FG-51G -> 'FG-50G/51G'), the form
    ordering-guide SKUs use, plus the model_id itself.
    """
    data = json.loads((root / "data" / "models.json").read_text(encoding="utf-8"))
    index = json.loads((root / "data" / "index.json").read_text(encoding="utf-8"))
    meta = {m["model_id"]: m for m in index["models"]}
    records = data["models"]
    aliases: list[tuple[str, str]] = []
    for r in records:
        m = meta.get(r["model_id"], {})
        r["_family"] = m.get("family", "")
        r["_codes"] = m.get("codes", [])
        prefix = r["model_id"].split("-", 1)[0]
        aliases.append((r["model_id"].upper(), r["model_id"]))
        for c in r["_codes"]:
            aliases.append((f"{prefix}-{c}".upper(), r["model_id"]))
    return records, aliases, data.get("units", {})


_FAMILY_WORDS = [
    (re.compile(r"\bFORTIGATE[\s-]*RUGGED\b|\bFGR\b|^FGR-", re.I), "FGR"),
    (re.compile(r"\bFORTIWIFI\b|\bFWF\b|^FWF-", re.I), "FWF"),
    (re.compile(r"\bFORTIGATE\b|\bFGT\b|\bFG\b|^FG-|^FGT-", re.I), "FG"),
]


def model_alias_candidates(text: str) -> list[str]:
    """'FortiGate 120G' / '120G' / 'fg120g' / 'FWF-50G' -> ['FG-120G', ...]."""
    t = text.strip().upper()
    prefix = None
    for rx, p in _FAMILY_WORDS:
        if rx.search(t):
            prefix = p
            break
    code = re.sub(r"FORTIGATE|FORTIWIFI|RUGGED|FGT|FGR|FWF|FG", "", t)
    code = re.sub(r"\s+", "", code).lstrip("-")
    if not code:
        return []
    prefixes = [prefix] if prefix else ["FG", "FWF", "FGR"]
    return [f"{p}-{code}" for p in prefixes]
