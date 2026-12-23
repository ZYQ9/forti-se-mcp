"""MCP server: Fortinet ordering guides, datasheets and admin guides, with citations."""

from __future__ import annotations

import sys
from typing import Literal

from mcp.server.mcpserver import MCPServer
from mcp.types import ToolAnnotations

from . import fetch
from . import knowledge as K

INSTRUCTIONS = """\
Unofficial knowledge server over PUBLIC Fortinet documents: ordering guides (SKUs, bundles,
licensing), datasheets for every product line (specs per model, plus full text) and admin
guides (FortiOS, FortiSwitchOS, FortiAP, FortiManager, FortiAnalyzer; 8.0 and 7.6).

Rules for answers built from these tools:
- Quote SKUs, model names and spec values exactly as returned. Never build or "pattern-fill" a
  SKU from similar ones. If a result is flagged truncated, say the source conversion cut it off,
  show the raw line, and tell the user to confirm the full SKU on the cited page.
- 'DD' at the end of a guide SKU is the term placeholder (12, 36, 60 months...); [RC] is a
  region code.
- End every answer with its sources: document title, page, and URL from each result's citation.
- If the tools return nothing, say the documents don't cover it. Do not answer from memory.
- No pricing data exists here.
"""

mcp = MCPServer(name="forti-se", title="Fortinet SE knowledge (unofficial)", instructions=INSTRUCTIONS)
_kb: K.Knowledge | None = None

# Every tool only reads a local database: say so, for clients that gate tools on it.
READ_ONLY = ToolAnnotations(read_only_hint=True, destructive_hint=False, idempotent_hint=True,
                            open_world_hint=False)

# The rules also live in each tool description, because some MCP clients ignore the server's
# instructions field.
CITE = "End the answer with each result's citation: document, page and URL."
SKU_RULE = ("Rules: quote SKUs exactly as returned and never build one from similar SKUs. If a "
            "result has truncated=true, say the PDF conversion cut it off, show the raw line, and "
            "tell the user to confirm the full SKU on the cited page. No pricing exists here. " + CITE)
SPEC_RULE = ("Rules: quote spec values as printed (the raw field); they are 'up to' datasheet "
             "figures, so mention the footnotes when test conditions matter. Never fill in a "
             "missing spec from memory. " + CITE)
SEARCH_RULE = ("Rules: answer only from the returned text; copy CLI exactly. If nothing relevant "
               "comes back, say the documents don't cover it instead of answering from memory. " + CITE)


def tool(rule: str | None = None):
    """Register a read-only tool, appending the grounding rule to its description."""
    def deco(fn):
        if rule:
            fn.__doc__ = (fn.__doc__ or "").rstrip() + "\n\n" + rule
        return mcp.tool(annotations=READ_ONLY)(fn)
    return deco


def kb() -> K.Knowledge:
    global _kb
    if _kb is None:
        _kb = K.Knowledge.open()
    else:
        _kb.refresh()
    return _kb


@tool(SKU_RULE)
def lookup_sku(sku: str) -> dict:
    """Look up a Fortinet SKU / part number in the ordering guides.

    Tries an exact match, then the guide's term placeholder (…-02-12 → …-02-DD), region
    placeholders ([RC]), then prefix and substring. Returns each SKU's type (hardware, bundle,
    subscription, renewal, license, ...), linked model, the verbatim guide line, and citations.
    """
    return K.lookup_sku(kb(), sku)


@tool(SKU_RULE)
def find_skus(model: str,
              kind: Literal["hardware", "bundle", "subscription", "renewal", "license",
                            "accessory", "professional_services", "training"] | None = None) -> dict:
    """List the SKUs the ordering guides tie to a model (e.g. "FG-120G", "FortiWiFi 70G", "90G").

    Grouped by kind: hardware, bundles (hardware + FortiGuard), renewals/subscriptions,
    licenses. Each SKU has its guide pages and how the model link was made.
    """
    return K.find_skus(kb(), model, kind)


@tool(SPEC_RULE)
def get_specs(model: str, fields: list[str] | None = None) -> dict:
    """Datasheet specs for any Fortinet model: FortiGate, FortiSwitch, FortiAP, FortiMail, FortiWeb...

    Accepts "120G", "FG-120G", "FortiGate 120G", "FWF-70G", "VM04". Returns performance specs
    (raw as printed and normalized values: throughput in Mbps), footnotes with test conditions,
    hardware (interfaces, power, rack units) and a link to the datasheet spec page.
    Optional `fields` limits the specs, e.g. ["threat_protection_throughput_mbps"].

    Other products ("FS-124F-POE", "FortiAP 231K", "FML-900G") return every printed spec row with
    its section, value as printed and page; there `fields` matches words in the row label, e.g.
    ["PoE", "Switching Capacity"].
    """
    return K.get_specs(kb(), model, fields)


@tool(SPEC_RULE)
def compare_models(models: list[str], fields: list[str] | None = None) -> dict:
    """Side-by-side datasheet comparison of two or more models of the same product line.

    Rows that differ come first; includes hardware rows and interface lists, with one datasheet
    citation per model.
    """
    return K.compare_models(kb(), models, fields)


def find_models(min_specs: dict[str, float] | None = None,
                max_specs: dict[str, float] | None = None,
                form_factor: Literal["appliance", "vm"] | None = None,
                family: Literal["FortiGate", "FortiWiFi", "FortiGate Rugged"] | None = None,
                desktop: bool | None = None,
                sort_by: str | None = None,
                limit: int = 20) -> dict:
    """Firewall sizing: find FortiGate/FortiWiFi models that meet spec thresholds, smallest first.
    For other products, use list_datasheet_models and compare_models.

    Throughput fields are in Mbps (2 Gbps = 2000). Example: min_specs=
    {"threat_protection_throughput_mbps": 2000, "ipsec_tunnels_g2g": 200}, desktop=true.
    Spec fields: {fields}
    """
    return K.find_models(kb(), {"min_specs": min_specs, "max_specs": max_specs,
                                "form_factor": form_factor, "family": family, "desktop": desktop,
                                "sort_by": sort_by, "limit": limit})


find_models.__doc__ = find_models.__doc__.replace("{fields}", K.SPEC_FIELDS_HELP)
tool(SPEC_RULE)(find_models)


@tool(SEARCH_RULE)
def search_ordering_guides(query: str, product: str | None = None, k: int = 6) -> dict:
    """Search the ordering guides' text (hybrid keyword + semantic).

    Use for licensing rules, bundle contents, selection guidance and anything not covered by
    the SKU tools. `product` filters on guide title/category, e.g. "FortiSwitch", "SASE".
    """
    return K.search_ordering_guides(kb(), query, product, k)


@tool(SEARCH_RULE)
def search_datasheets(query: str, product: str | None = None, k: int = 6) -> dict:
    """Search the text and tables of every Fortinet datasheet (hybrid keyword + semantic).

    Covers all product lines and services: FortiSwitch, FortiAP, FortiExtender, FortiMail,
    FortiSASE, FortiEDR, transceivers, antennas and more. Use for features, use cases, accessories
    and products without a per-model spec table. `product` filters on the datasheet title.
    """
    return K.search_datasheets(kb(), query, product, k)


@tool()
def list_datasheet_models(product: str | None = None) -> dict:
    """Models that have a datasheet spec table, by product line. Filter with `product`, e.g. "FortiSwitch"."""
    return K.list_datasheet_models(kb(), product)


@tool(SEARCH_RULE)
def search_admin_guide(query: str, product: str | None = None, version: str | None = None,
                       k: int = 6) -> dict:
    """Search admin guides (FortiOS, FortiSwitchOS, FortiAP, FortiManager, FortiAnalyzer).

    Defaults to the newest minor of each product; pass version="7.6" to pin. `product` accepts
    names like "FortiOS", "FortiGate", "FortiManager". Results include chapter, section, page and
    a PDF link to the exact page; use get_admin_section for a whole section.
    """
    return K.search_admin_guide(kb(), query, product, version, k)


@tool(SEARCH_RULE)
def get_admin_section(section_id: int) -> dict:
    """Full text of an admin-guide section (section_id from search_admin_guide results)."""
    return K.get_admin_section(kb(), section_id)


@tool()
def list_sources() -> dict:
    """What is loaded: guides, versions, datasheet coverage, build time, source commits, update status."""
    return K.list_sources(kb())


def run(http: bool = False, host: str = "127.0.0.1", port: int = 8765, auto_update: bool = True) -> None:
    if auto_update:
        if fetch.db_dir() is None:
            res = fetch.update(force=True)   # first run: we need data before serving
            if res.get("error"):
                print(f"forti-se-mcp: could not download databases: {res['error']}", file=sys.stderr)
        else:
            fetch.update_in_background()
    if http:
        import anyio
        from mcp.server.transport_security import TransportSecuritySettings

        security = None
        if host not in ("127.0.0.1", "localhost"):
            # LAN mode: clients reach us by IP or hostname, so Host-header checks would reject them.
            security = TransportSecuritySettings(enable_dns_rebinding_protection=False)
        anyio.run(lambda: mcp.run_streamable_http_async(host=host, port=port, transport_security=security))
    else:
        mcp.run("stdio")
