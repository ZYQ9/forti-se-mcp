---
name: fortinet-admin-guide
description: >-
  Answers how-to, configuration, CLI and feature questions about FortiOS (FortiGate),
  FortiSwitchOS, FortiAP/FortiWiFi, FortiManager and FortiAnalyzer from the official
  administration guides (8.0 and 7.6), through the forti-se MCP tools, with page-level
  citations. Use for "how do I configure…", "what's the CLI for…", "does FortiOS 7.6 support…",
  or any feature behavior question. Prefer this over answering from memory.
---

# Fortinet admin guide

1. Call `search_admin_guide` with the user's question in plain words. Pass `product`
   (FortiOS, FortiSwitchOS, FortiAP, FortiManager, FortiAnalyzer) when it is clear, and
   `version="7.6"` when the user names a version; the default is the newest minor (8.0).
2. If the best chunk is part of a longer procedure, call `get_admin_section` with its
   `section_id` and read the whole section before answering.
3. If the results don't answer it, try one rephrased search (feature name, CLI keyword). If still
   nothing, say the admin guides don't cover it.

## Rules

- Copy CLI exactly as the guide prints it; keep `config … end` blocks intact.
- Say which product and version the answer is from. If the user runs a different version, note
  that behavior may differ and offer to check the other guide.
- Cite every answer: guide, version, page, and the citation URL (opens the PDF on that page).
- Don't fill gaps from memory; separate what the guide says from any general advice you add.
