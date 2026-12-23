# forti-se-mcp

> **Unofficial.** This project is not affiliated with, endorsed by or supported by Fortinet.
> It indexes Fortinet's **public** documents. Always confirm SKUs and specs on the cited page
> before they go into a quote.

An MCP server that gives Claude (and any MCP client) one shared, cited source for:

| Source | What you can ask | Upstream |
|---|---|---|
| Ordering guides | SKU lookup, SKUs for a model, bundle/licensing text | [og-grabber](https://github.com/ZYQ9/og-grabber) |
| Datasheets | Specs and comparison for every product line with a spec table (FortiSwitch, FortiAP, FortiMail, FortiWeb...), full-text search over all datasheets, sizing by thresholds (FortiGate, FortiWiFi) | [ds-grabber](https://github.com/ZYQ9/ds-grabber) |
| Admin guides | FortiOS, FortiSwitchOS, FortiAP, FortiManager, FortiAnalyzer (8.0 and 7.6) | [ag-grabber](https://github.com/ZYQ9/ag-grabber) |

Every result carries a citation: the document, the page, a URL that opens the PDF on that page,
and the grabber commit the data was built from.

## Tools

| Tool | Use it for |
|---|---|
| `lookup_sku` | "What is FC-10-F120G-809-02-36?" Exact, term (`-DD`), region (`[RC]`), prefix and substring matching |
| `find_skus` | "SKUs for a FortiGate 120G" grouped by hardware, bundle, renewal, subscription |
| `get_specs` | Datasheet specs, footnotes, interfaces, power |
| `compare_models` | Side-by-side specs, differences first |
| `find_models` | Firewall sizing: "threat protection ≥ 2 Gbps, desktop" |
| `list_datasheet_models` | Which models have spec tables, by product line |
| `search_datasheets` | Features, use cases and tables in any datasheet |
| `search_ordering_guides` | Licensing rules, bundle contents, selection guidance |
| `search_admin_guide` | How-to and reference; newest minor by default, `version="7.6"` to pin |
| `get_admin_section` | Whole admin-guide section |
| `list_sources` | What is loaded, from which commits, and update status |

## How it works

```
og-grabber ─┐                      ┌─ forti-core.db   (SKU mentions, datasheet specs, OG text)
ds-grabber ─┼─ forti-se-mcp build ─┤
ag-grabber ─┘   (GitHub Actions)   ├─ forti-admin.db  (admin-guide sections and chunks)
                                   └─ forti-datasheets.db  (all datasheets: text, specs per model)
                       │
                GitHub Release "db-latest"  ──►  forti-se-mcp serve (downloads, checks daily)
```

- Search is hybrid: SQLite FTS5 (BM25) plus vectors (sqlite-vec, local ONNX model
  `BAAI/bge-small-en-v1.5`, no API key), fused with reciprocal-rank fusion.
- SKUs are exact-match tables, not vector search. Ordering guides are flat PDF text, so SKUs
  that wrap across lines are rejoined only when the layout is unambiguous; anything else is
  flagged `truncated` and is never completed by guesswork.
- The grabber repos are read-only inputs; this repo never changes them.

## Use it

See [docs/SETUP.md](docs/SETUP.md) for Claude Code (plugin or MCP server), the Claude desktop app,
other MCP clients such as FortiAgent, and LAN mode, on Windows and macOS.

## Build the databases yourself

```
uv run forti-se-mcp build --out dist          # clones the three grabbers, ~10 min first time
uv run forti-se-mcp build --out dist2 --prev dist   # reuses unchanged embeddings
$env:FORTI_SE_DB_DIR = "dist"; uv run forti-se-mcp query sku FG-120G-BDL-809-DD
```

## License

Code: MIT. The indexed documents belong to Fortinet and are fetched from their public sites.
