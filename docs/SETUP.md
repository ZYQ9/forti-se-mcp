# Setup

> Unofficial; indexes Fortinet's public documents only. Confirm SKUs on the cited page before quoting.

The server needs [uv](https://docs.astral.sh/uv/). On first start it downloads the databases
(about 56 MB compressed, 125 MB on disk) from this repo's `db-latest` release into a per-user
folder outside any synced drive, then checks for a newer build once a day. The embedding model
(about 130 MB) downloads on the first search.

| OS | Data folder |
|---|---|
| Windows | `%LOCALAPPDATA%\forti-se-mcp` |
| macOS | `~/Library/Application Support/forti-se-mcp` |

## Option 1: Claude Code plugin (recommended for peers)

```
/plugin marketplace add ZYQ9/forti-se-mcp
/plugin install forti-se-knowledge@forti-se
```

Restart Claude Code. The plugin adds the `forti-se` MCP server (run locally through `uvx`) and two
skills: `fortinet-ordering-guide` and `fortinet-admin-guide`.

## Option 2: MCP server only

Windows (PowerShell) or macOS (Terminal):

```
claude mcp add forti-se --scope user -- uvx --from git+https://github.com/ZYQ9/forti-se-mcp forti-se-mcp serve
```

Check with `claude mcp list`; ask Claude "use forti-se list_sources".

### MacBook

1. Install uv: `curl -LsSf https://astral.sh/uv/install.sh | sh` (or `brew install uv`), then open a
   new terminal.
2. Option 1 or Option 2 above. Nothing else is needed; the databases download on first use.
3. If the work Mac blocks GitHub downloads, use LAN mode (below) against the PC when on the same
   network, or copy a build folder over and run `forti-se-mcp update --from <folder>`.

## Option 3: LAN mode (one server, several machines)

On the machine that hosts it (PC, home server or NAS):

```
uvx --from git+https://github.com/ZYQ9/forti-se-mcp forti-se-mcp serve --http --host 0.0.0.0 --port 8765
```

or with Docker: see the comment at the top of the `Dockerfile`.

On each client:

```
claude mcp add forti-se --scope user --transport http http://<host-ip>:8765/mcp
```

Notes:
- There is no authentication. Run it only on a network you trust; do not forward the port to the
  internet.
- On Windows, the first run may need an inbound firewall rule for TCP 8765 (Windows Security
  prompts, or an admin adds the rule).
- To keep it running on the PC, use Task Scheduler ("At log on", the command above) or Docker
  Desktop with a restart policy.

## Updating

- Databases: automatic (daily check). Force with `forti-se-mcp update`.
- Server code: `uvx` caches the package; run `uv cache clean forti-se-mcp` or
  `uvx --refresh --from git+https://github.com/ZYQ9/forti-se-mcp forti-se-mcp --help`.
- Plugin: `/plugin update forti-se-knowledge`.

## Environment variables

| Variable | Purpose |
|---|---|
| `FORTI_SE_DB_DIR` | Use a fixed folder with `forti-core.db` and `forti-admin.db`; turns off updates |
| `FORTI_SE_DATA_DIR` | Change the managed data folder |
| `FORTI_SE_MODEL_CACHE` | Where the embedding model is cached |
| `FORTI_SE_REPO` | Release source repo (default `ZYQ9/forti-se-mcp`) |

## Later: hosting outside the LAN (scoped, not built)

The same container runs unchanged on Fly.io or a small VPS. Before exposing it publicly, add a
reverse proxy with TLS and rate limiting, and a token check if any non-public data (such as
pricing) is ever added. Peers would then use
`claude mcp add --transport http forti-se https://<host>/mcp`.
