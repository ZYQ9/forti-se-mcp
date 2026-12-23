---
name: fortinet-ordering-guide
description: >-
  Answers Fortinet ordering, SKU/part-number, model-selection, model-comparison, sizing and
  bill-of-materials questions from the official ordering guides and datasheets, through the
  forti-se MCP tools, with page-level citations. Use whenever the user asks what SKU or part
  number something is, which FortiGate/FortiWiFi/FortiSwitch/FortiAP to quote, how two models
  compare, what a FortiGuard bundle includes, or to build a hardware + subscription + support
  BOM ("what's the SKU for", "spec me a firewall for", "compare X and Y", "build me a BOM").
  Prefer this over answering from memory. No pricing.
---

# Fortinet ordering guide

Answer from the `forti-se` MCP tools, never from memory: Fortinet SKUs and models change, and a
wrong part number in a quote is worse than "the guide doesn't say".

## Which tool

| Question | Tool |
|---|---|
| "What is FC-10-F120G-809-02-36?" | `lookup_sku` |
| "SKUs for a FortiGate 120G" | `find_skus` (filter with `kind`: hardware, bundle, renewal, subscription) |
| "Specs of the 120G", "PoE budget of an FS-124F-POE" | `get_specs` (any product line) |
| "90G vs 120G" | `compare_models` |
| "Firewall for 1.5 Gbps threat protection, desktop" | `find_models` (throughput in Mbps), then `compare_models` on the top 2–3 |
| "Which FortiSwitch models are there?" | `list_datasheet_models` |
| Features, use cases, accessories in a datasheet | `search_datasheets` |
| Bundle contents, licensing rules, anything else in a guide | `search_ordering_guides` |

## Grounding rules

- **Quote SKUs verbatim** from tool results. Never build a SKU by analogy (`0061F` because `0060F`
  exists).
- **Truncated SKUs**: if a result has `truncated: true`, say the PDF conversion cut it off, show the
  raw `line`, and ask the user to confirm the full SKU on the cited page before quoting it.
- **Placeholders**: `DD` at the end is the term in months (12, 36, 60…); `[RC]` is a region code.
  `lookup_sku` resolves both; say which term you filled in.
- **Label SKU types**: hardware, bundle (hardware + FortiGuard bundle), renewal/subscription,
  license, support.
- **Model links** in `find_skus` carry a `link` value. `sku` and `column`/`header` are reliable;
  `decoded` means the model code inside the SKU matched; mention it if it matters.
- **Datasheets cover every product line**, but only hardware and VM models have spec tables. If
  `get_specs` finds nothing, try `search_datasheets`; if that has nothing either, say so.
- **Sizing with `find_models` is FortiGate/FortiWiFi only.** For other lines, list the models and
  compare candidates.
- **No pricing.** Give the SKUs to price.
- **Cite every answer**: end with the documents and pages used, with the citation URLs (they open
  the PDF on that page).

## BOM format

Markdown table: Line item | SKU | Type | Qty (if given) | Notes | Source (guide, page). After the
table, list dependencies the guide states (for example, a bundle already includes FortiCare) and
open decisions (term, HA pair, optics).
