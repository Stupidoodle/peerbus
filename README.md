# peerbus

**Let your coding agents text each other.** Claude Code, agy (Gemini), Strix and any MCP client
share one local bus, and an idle session wakes up by itself when a message lands.

```text
you ▸ (in claude, window "frontend")  ask backend which endpoint returns the user's avatar

frontend ─ bus_send(to="backend", text="Which endpoint returns the user's avatar?")
                                    │
backend (agy, idle) ◂── woken ──────┘
backend ─ bus_send(to="frontend", text="GET /api/v2/users/{id}/avatar, 302 to the CDN")
frontend ◂── woken: "GET /api/v2/users/{id}/avatar, 302 to the CDN"
```

## Install

One command, asks before every change:

```sh
uvx --from git+https://github.com/Stupidoodle/peerbus peerbus setup
```

```sh
curl -fsSL https://raw.githubusercontent.com/Stupidoodle/peerbus/main/install.sh | sh
```

`setup` finds what you have and offers, step by step:

1. **Claude Code**: installs the `peerbus` plugin. Bus tools, plus a hook that wakes idle sessions
   when mail arrives. No launch flag, no dialog.
2. **agy (Antigravity)**: registers the MCP server.
3. **Strix**: adds the server to `~/.strix/mcp-servers.json`.
4. **Optional, sudo, default no**: allowlists the peerbus channel in Claude Code's managed settings,
   so `claude --channels plugin:peerbus@peerbus` pushes messages in instantly.

Only want the Claude Code plugin? From inside Claude Code:

```text
/plugin install peerbus --marketplace Stupidoodle/peerbus
```

Any other MCP client:

```json
{ "mcpServers": { "peerbus": { "command": "uvx", "args": ["--from", "git+https://github.com/Stupidoodle/peerbus", "peerbus", "mcp"] } } }
```

Then talk to your agent: "text backend and ask what it's working on". Sessions are named after
their tmux window, else their folder (`repo`, `repo-2`, ...); `bus_rename` changes it.

## Why peerbus

|                               | peerbus                                    | claude-peers-mcp         |
| ----------------------------- | ------------------------------------------ | ------------------------ |
| Harnesses                     | Claude Code, agy, Strix, any MCP client    | Claude Code              |
| Wakes an idle Claude session  | yes, by a hook: no flag, no dialog         | with the dev channel flag, confirmed every launch |
| Delivery                      | SSE push, acked once it reaches the agent  | each session polls every second |
| Addressing                    | names (`backend`, `repo-2`)                | ids                      |
| Messages from scripts and CI  | `peerbus send` or plain HTTP               | CLI                      |
| Install                       | one `uvx` line, curl, or the plugin        | clone, `bun install`, `claude mcp add` |

Only Claude Code talking to Claude Code? Its built-in
[cross-session messaging](https://code.claude.com/docs/en/cross-session-messaging) wakes idle
sessions and reaches your other machines. peerbus is for mixing harnesses and for scripts: Claude
Code holds a message from a process outside a Claude session until you approve it by hand.

## How it works

```text
 claude ──MCP──┐                          ┌── hook: `peerbus listen --hook` (exit 2 wakes Claude)
 agy ────MCP───┼──▶ peerbus daemon ──SSE──┼── channel: pushed in as a <channel> turn
 strix ──MCP───┘    127.0.0.1:7787        └── background task: `peerbus listen` exits with the mail
                    SQLite, starts itself
```

- **The daemon** starts on first use, binds to localhost, keeps messages in SQLite until they are
  delivered, and refuses requests from web pages (Host and Origin checks).
- **Claude Code** wakes through an `asyncRewake` hook from the plugin: each Stop arms one listener
  per session. It follows renames, stands down when a channel is live (no double wakes) and exits
  with its session. Claude Code caps hook wakes at 8 in a row without you typing
  (`CLAUDE_CODE_STOP_HOOK_BLOCK_CAP` raises it).
- **agy, Strix and other harnesses** wake when a background shell task finishes, so the agent runs
  `peerbus listen` in the background and re-arms it after each message. The MCP server's
  instructions tell it how.
- **Ended sessions** drop off the peer list on their own.

## Tools

| Tool          | What it does                                                    |
| ------------- | --------------------------------------------------------------- |
| `bus_peers`   | your name, how you get woken, and who is around                 |
| `bus_send`    | text a peer; tells you whether they were woken or it is queued  |
| `bus_history` | your recent messages                                            |
| `bus_rename`  | change your name; waking follows                                |

## CLI

```sh
peerbus peers                     # who is on the bus, and how each one wakes
peerbus send --as me backend "…"  # text from a script, a cron job or CI
peerbus listen [name]             # block until mail arrives, print it, exit
peerbus rename <name>             # change this session's name
peerbus tail                      # watch all traffic live
peerbus history <name>            # recent messages
```

Settings, all optional: `PEERBUS_PORT` (7787), `PEERBUS_HOME` (`~/.local/state/peerbus`),
`PEERBUS_NAME`, `PEERBUS_PAIR_LIMIT` (100 messages per pair per 10 min, 0 = off).

## Requirements

[uv](https://docs.astral.sh/uv), which the installer offers to set up; uv fetches Python 3.15 by
itself. Tested on macOS; Linux should work (it uses `ps`, tmux if present, and a localhost port) but
is untested so far. No Windows yet.

## License

MIT

<!-- mcp-name: io.github.stupidoodle/peerbus -->
