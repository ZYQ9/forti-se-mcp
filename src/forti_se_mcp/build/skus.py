"""Find Fortinet SKUs in flat ordering-guide text.

The ordering guides are extracted with pdfplumber, so a SKU in a narrow table
cell often wraps: ``FC-10-FG30G-809-`` on one line and ``02-DD`` one or two
lines below. The repair here is deliberately conservative: a line's
fragments are joined only to a following line that holds exactly the same
number of continuation tokens. Anything else stays a fragment and is flagged
``truncated``; it is never completed by pattern.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

# A SKU-shaped token: an uppercase prefix, then hyphen-separated parts.
# A trailing hyphen marks a wrap fragment.
_TOKEN = re.compile(r"(?<![A-Za-z0-9\-\[])([A-Z][A-Z0-9]{1,7}(?:-[A-Z0-9\[\]/]+)+-?)(?![A-Za-z0-9])")
# What can finish a wrapped SKU: "02-DD", "809-DD", "DD", "12", "DD2".
_CONT = re.compile(r"^(?=[A-Z0-9\-]*(?:\d|DD))[A-Z0-9]{1,6}(?:-[A-Z0-9]{1,6}){0,3}$")
_NON_SKU_PREFIX = {
    "AES256", "CAT", "QSFP28", "SFP28", "SHA256", "TLS", "IPV4", "IPV6", "RJ45",
    "SD", "LTE", "HA", "VM", "BDL", "SKU", "UTM", "AV", "DC",
}
_OTHER_PREFIX = {"LIC", "SP", "SFP", "SFP2", "NSE", "SMS"}


def is_sku_candidate(tok: str) -> bool:
    """True if a token looks like a Fortinet orderable SKU (or a fragment of one)."""
    core = tok.rstrip("-")
    if "-" not in core or not any(c.isdigit() for c in core):
        return False
    if "/" in core:  # "FS-1024E/2048F" lists models, not one SKU
        return False
    prefix = core.split("-", 1)[0]
    if prefix in _NON_SKU_PREFIX:
        return False
    if not (prefix.startswith("F") or prefix in _OTHER_PREFIX):
        return False
    return len(core) >= 5


@dataclass
class Sku:
    sku: str
    line_no: int          # line where the SKU starts (0-based, within the input)
    truncated: bool       # an unrepaired wrap fragment
    repaired: bool        # joined across lines
    row_label: str        # words before the first SKU on its line (or the line above)


def _clean_label(text: str) -> str:
    return " ".join(w for w in text.split() if not _CONT.match(w)).strip()


def _row_label(line: str, start: int, prev: str, nxt: str) -> str:
    label = _clean_label(line[:start])
    if label:
        return label
    # Labels often sit alone on the line above ("Hardware Bundle"), or, in a
    # wrapped row, start the next line ("Renewal FC-10-…").
    p = _clean_label(prev)
    if p and not _TOKEN.search(prev) and len(p) < 40 and not p.isdigit():
        return p
    m = _TOKEN.search(nxt)
    if m and is_sku_candidate(m.group(1)):
        return _clean_label(nxt[:m.start()])
    return ""


def extract_skus(lines: list[str]) -> list[Sku]:
    found: list[Sku] = []
    consumed: set[int] = set()   # lines whose continuation tokens were used
    for i, line in enumerate(lines):
        matches = [m for m in _TOKEN.finditer(line) if is_sku_candidate(m.group(1))]
        if not matches:
            continue
        prev = lines[i - 1] if i else ""
        nxt = lines[i + 1] if i + 1 < len(lines) else ""
        label = _row_label(line, matches[0].start(), prev, nxt)
        frags = [m for m in matches if m.group(1).endswith("-")]
        joined: dict[int, str] = {}
        if frags:
            for j in range(i + 1, min(i + 4, len(lines))):
                if j in consumed:
                    continue
                toks = lines[j].split()
                conts = [t for t in toks if _CONT.match(t) and not is_sku_candidate(t)]
                # Every other token on the line must be a plain word (a row label).
                others = [t for t in toks if t not in conts]
                if any(is_sku_candidate(t) or _CONT.match(t) for t in others):
                    continue
                if len(conts) == len(frags):
                    for m, c in zip(frags, conts):
                        joined[m.start()] = m.group(1) + c
                    consumed.add(j)
                    break
        for m in matches:
            tok = m.group(1)
            if m.start() in joined:
                found.append(Sku(joined[m.start()], i, False, True, label))
            else:
                found.append(Sku(tok.rstrip("-") if tok.endswith("-") else tok, i,
                                 tok.endswith("-"), False, label))
    return found


# ---------------------------------------------------------------- classification

_SERVICE_PREFIX = re.compile(r"^FC[A-Z0-9]?Z?-\d{2}-")


def classify(sku: str, row_label: str = "") -> str:
    lab = row_label.lower()
    if "-BDL-" in sku:
        return "bundle"
    if _SERVICE_PREFIX.match(sku) or re.match(r"^FC[A-Z]-\d{2}-", sku):
        if "renewal" in lab:
            return "renewal"
        return "subscription"
    if sku.startswith(("LIC-", "FTM-ELIC", "SMS-ELIC")):
        return "license"
    if re.match(r"^FP\d?-\d{2}-", sku):
        return "professional_services"
    if sku.startswith(("NSE-", "FT-")):
        return "training"
    if sku.startswith(("SP-", "SFP", "FN-CABLE", "FN-TRAN", "FG-TRAN", "FS-TRAN")):
        return "accessory"
    return "hardware"


def hardware_model(sku: str) -> str | None:
    """'FG-120G-BDL-809-DD' -> 'FG-120G'; 'FWF-50G-A-BDL…' -> 'FWF-50G'."""
    if classify(sku) not in ("hardware", "bundle"):
        return None
    m = re.match(r"^(F[A-Z]{1,7})-(\d{2,4}[A-Z]{0,2}\d?)(?=-|$)", sku)
    if not m:
        return None
    return f"{m.group(1)}-{m.group(2)}"


# Model codes inside FortiCare/FortiGuard SKUs: FC-10-F120G-…, FC-10-0090G-…,
# FC-10-FG2HG-… (2H = 200), FC-10-F2H1G-… (2H1 = 201).
def decode_service_model_code(sku: str) -> list[str]:
    parts = sku.split("-")
    if len(parts) < 3 or not _SERVICE_PREFIX.match(sku):
        return []
    code = parts[2]
    out = set()
    body = re.sub(r"^(FG|FW|WF|GT|G|F|W|FR)", "", code)
    for cand in {code, body, code.lstrip("0"), body.lstrip("0")}:
        expanded = re.sub(r"(\d)H(?=\d)", r"\g<1>0", cand)
        expanded = re.sub(r"(\d)H(?=[A-Z]|$)", r"\g<1>00", expanded)
        expanded = re.sub(r"(\d)K(?=[A-Z]|$)", r"\g<1>000", expanded)
        m = re.search(r"(\d{2,4}[A-Z])$", expanded.lstrip("0"))
        if m:
            out.add(m.group(1))
    return sorted(out)


_HEADER = re.compile(r"^(FORTIGATE(?: RUGGED)?|FORTIWIFI|FORTISWITCH|FORTIAP|FORTIGATE-VM)\b(.*)$")
_HEADER_FAMILY = {
    "FORTIGATE": "FG", "FORTIGATE RUGGED": "FGR", "FORTIWIFI": "FWF",
    "FORTISWITCH": "FS", "FORTIAP": "FAP",
}
_MODEL_CODE = re.compile(r"^\d{2,4}[A-Z]{1,2}$")


def header_models(line: str) -> tuple[str, list[str]] | None:
    """'FORTIGATE 30G 50G 70G' -> ('FG', ['30G','50G','70G'])."""
    m = _HEADER.match(line.strip())
    if not m:
        return None
    codes = [t for t in m.group(2).split() if _MODEL_CODE.match(t)]
    if len(codes) < 1:
        return None
    return _HEADER_FAMILY.get(m.group(1), ""), codes
