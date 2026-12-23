# Setup

> Unofficial; indexes Fortinet's public documents only. Confirm SKUs on the cited page before quoting.

## Contents

- [Before you start](#before-you-start)
- [Claude Code](#claude-code) (plugin or MCP server only)
- [Claude desktop app (Chat tab)](#claude-desktop-app-chat-tab)
- [Other MCP clients (FortiAgent and similar)](#other-mcp-clients-fortiagent-and-similar)
- [LAN mode (one server, several machines)](#lan-mode-one-server-several-machines)
- [Check that it works](#check-that-it-works)
- [Updating](#updating)
- [Environment variables](#environment-variables)
- [Later: hosting outside the LAN](#later-hosting-outside-the-lan-scoped-not-built)

## Before you start

1. Install [uv](https://docs.astral.sh/uv/):

   | OS | Command |
   |---|---|
   | macOS | `brew install uv`, or `curl -LsSf https://astral.sh/uv/install.sh \| sh` |
   | Windows (PowerShell) | `powershell -ExecutionPolicy ByPass -c "irm https://astral.sh/uv/install.ps1 \| iex"` |

   Then open a new terminal.

2. Find the full path to `uvx`. Desktop apps often do not use your shell's `PATH`, so the
   desktop and other-client setups below need this path.

   | OS | Command | Typical result |
   |---|---|---|
   | macOS | `which uvx` | `/opt/homebrew/bin/uvx` (Homebrew) or `~/.local/bin/uvx` (installer) |
   | Windows | `where uvx` | `C:\Users\<you>\.local\bin\uvx.exe` |

Nothing else needs to be installed. On first start the server downloads the databases (about
56 MB compressed, 125 MB on disk) from this repo's `db-latest` release into a per-user folder
outside any synced drive. After that it checks for a newer build once a day. The embedding model
(about 130 MB) downloads on the first search.

| OS | Data folder |
|---|---|
| Windows | `%LOCALAPPDATA%\forti-se-mcp` |
| macOS | `~/Library/Application Support/forti-se-mcp` |

All clients on one machine share this folder and uv's cached copy of the server. Setting up
several clients does not download the data more than once.

If your network blocks GitHub downloads, use [LAN mode](#lan-mode-one-server-several-machines)
against a machine that can reach GitHub, or copy a build folder over and run:

```
uvx --from git+https://github.com/ZYQ9/forti-se-mcp forti-se-mcp update --from <folder>
```

## Claude Code

### Option 1: plugin (recommended)

The plugin adds the `forti-se` MCP server and two skills: `fortinet-ordering-guide` and
`fortinet-admin-guide`.

In a Claude Code session:

```
/plugin marketplace add ZYQ9/forti-se-mcp
/plugin install forti-se-knowledge@forti-se
```

Or from a terminal:

```
claude plugin marketplace add ZYQ9/forti-se-mcp
claude plugin install forti-se-knowledge@forti-se
```

Restart Claude Code. The plugin installs at user scope, so it works in every folder.

### Option 2: MCP server only

Same server, without the skills. Windows (PowerShell) or macOS (Terminal):

```
claude mcp add forti-se --scope user -- uvx --from git+https://github.com/ZYQ9/forti-se-mcp forti-se-mcp serve
```

Check with `claude mcp list`.

## Claude desktop app (Chat tab)

The Chat tab does not use Claude Code plugins. Add the server to the app's own config file:

| OS | Config file |
|---|---|
| macOS | `~/Library/Application Support/Claude/claude_desktop_config.json` |
| Windows | `%APPDATA%\Claude\claude_desktop_config.json` |

In the app you can also open it from **Settings > Developer > Edit Config**.

Add a `forti-se` entry under `mcpServers`. Keep any entries already there. Set `command` to the
full `uvx` path from [Before you start](#before-you-start).

macOS:

```json
{
  "mcpServers": {
    "forti-se": {
      "command": "/opt/homebrew/bin/uvx",
      "args": ["--from", "git+https://github.com/ZYQ9/forti-se-mcp", "forti-se-mcp", "serve"]
    }
  }
}
```

Windows (backslashes doubled, as JSON requires):

```json
{
  "mcpServers": {
    "forti-se": {
      "command": "C:\\Users\\<you>\\.local\\bin\\uvx.exe",
      "args": ["--from", "git+https://github.com/ZYQ9/forti-se-mcp", "forti-se-mcp", "serve"]
    }
  }
}
```

Quit the app fully (Cmd+Q on macOS, or quit from the system tray on Windows) and open it again.
The forti-se tools appear in the Chat tab's tools menu.

The skills are not available in the Chat tab. The server sends its own answer rules (quote SKUs
exactly, cite sources, no answers from memory), so answers still come with citations.

claude.ai in a browser or on a phone can only reach MCP servers on the public internet. That is
not supported yet; see [Later: hosting outside the LAN](#later-hosting-outside-the-lan-scoped-not-built).

## Other MCP clients (FortiAgent and similar)

Any client that can start a local (stdio) MCP server can run forti-se. In FortiAgent, open
**Settings > MCP servers > Add an MCP server** and fill in:

| Field | Value |
|---|---|
| Connection | **Local command** |
| Name | `forti-se` |
| Command | the full `uvx` path, for example `/opt/homebrew/bin/uvx` |
| Arguments (one per line) | the four lines below |
| Spaces | All spaces, or only the spaces that need it |

```
--from
git+https://github.com/ZYQ9/forti-se-mcp
forti-se-mcp
serve
```

Put each argument on its own line. On one line, `--from git+https://...` is passed as a single
argument and uvx fails.

Click **Test connection**, then **Add server**. The first test can take a minute while uv
downloads the server's dependencies.

To use a [LAN mode](#lan-mode-one-server-several-machines) server instead, choose **Remote URL**
and enter `http://<host-ip>:8765/mcp`.

## LAN mode (one server, several machines)

On the machine that hosts it (PC, home server or NAS):

```
uvx --from git+https://github.com/ZYQ9/forti-se-mcp forti-se-mcp serve --http --host 0.0.0.0 --port 8765
```

Or use Docker: see the comment at the top of the `Dockerfile`.

On each Claude Code client:

```
claude mcp add forti-se --scope user --transport http http://<host-ip>:8765/mcp
```

Notes:

- There is no authentication. Run it only on a network you trust. Do not forward the port to the
  internet.
- On Windows, the first run can need an inbound firewall rule for TCP 8765. Windows Security
  prompts for it, or an admin adds the rule.
- To keep it running on a PC, use Task Scheduler ("At log on", with the command above) or Docker
  Desktop with a restart policy.

## Check that it works

- In any client, ask: "use forti-se list_sources". The answer shows the database folder, the
  build date and the source commits.
- From a terminal, without a client:

  ```
  uvx --from git+https://github.com/ZYQ9/forti-se-mcp forti-se-mcp query sources
  uvx --from git+https://github.com/ZYQ9/forti-se-mcp forti-se-mcp query sku FG-120G-BDL-950-DD
  ```

## Updating

| What | How |
|---|---|
| Databases | Automatic (daily check). To force: `uvx --from git+https://github.com/ZYQ9/forti-se-mcp forti-se-mcp update` |
| Server code | uv caches the package. Run `uv cache clean forti-se-mcp`, then restart your clients |
| Plugin | `/plugin update forti-se-knowledge` in Claude Code |

## Environment variables

| Variable | Purpose |
|---|---|
| `FORTI_SE_DB_DIR` | Use a fixed folder with `forti-core.db`, `forti-admin.db` and `forti-datasheets.db`; turns off updates |
| `FORTI_SE_DATA_DIR` | Change the managed data folder |
| `FORTI_SE_MODEL_CACHE` | Where the embedding model is cached |
| `FORTI_SE_REPO` | Release source repo (default `ZYQ9/forti-se-mcp`) |

To turn off the daily update check, add `--no-update` after `serve`.

## Later: hosting outside the LAN (scoped, not built)

The same container runs unchanged on Fly.io or a small VPS. Before exposing it publicly, add a
reverse proxy with TLS and rate limiting, and a token check if any non-public data (such as
pricing) is ever added. Peers would then use:

```
claude mcp add --transport http forti-se https://<host>/mcp
```
