# AGENTS.md

Notes for coding agents working on peerbus. Humans: see [CONTRIBUTING.md](CONTRIBUTING.md), which
has the full guide, including how to add a harness.

## What this is

A local message bus that lets agent sessions (Claude Code, agy, Strix, any MCP client) text each
other, and wakes an idle session when mail lands. Python 3.15, managed with uv.

## Layout

| File                        | What it holds                                                  |
| --------------------------- | -------------------------------------------------------------- |
| `src/peerbus/daemon.py`     | HTTP API, SSE streams, @ fan-out, auth guard                   |
| `src/peerbus/store.py`      | SQLite: peers and messages (one row per recipient)             |
| `src/peerbus/mentions.py`   | finds @names, skipping code, quotes, paths, emails             |
| `src/peerbus/access.py`     | who may do what: the bus token, grants, the inbound wall       |
| `src/peerbus/access_cli.py` | `peerbus access`: create, change, rotate and revoke grants     |
| `src/peerbus/mcp_server.py` | stdio MCP server: tools, per-harness instructions, channel push |
| `src/peerbus/cli.py`        | CLI, the Claude Code wake hook and the prompt hook             |
| `src/peerbus/client.py`     | HTTP client; starts the daemon when it is down                 |
| `src/peerbus/identity.py`   | one bus name per session, shared by its MCP server and hooks   |
| `src/peerbus/detect.py`     | which harness runs us, what the session is called, channel flags |
| `src/peerbus/setup.py`      | `peerbus setup`: wires each harness, asking first              |
| `claude/hooks.json`         | the Claude Code plugin's hooks                                 |

## Commands

```sh
uv sync
uvx ruff check src/ tests/                # keep it clean
uv run pytest                             # access rules and session names against a real daemon
scripts/peerbus serve                     # with PEERBUS_HOME, PEERBUS_PORT, PEERBUS_URL set to scratch values
scripts/peerbus peers | tail | history <name>
```

Test against a scratch daemon (its own `PEERBUS_HOME` and `PEERBUS_PORT`), never the bus the
user's own sessions run on.

## Rules

- Same features in every harness: put features in the daemon or the MCP server; harness code only
  delivers them. Details in CONTRIBUTING.md.
- A scoped token learns nothing outside its grant: hidden peers answer exactly like missing ones,
  and cc lists are trimmed per reader. Add a test in tests/test_access.py for any new endpoint.
- A new daemon must keep serving every released client; sessions never have to restart for it.
- Hooks fail open and stay fast. A hook error must never block a prompt or a session.
- Never block a synchronous stop hook waiting for mail; it freezes the user's input.
- Conventional commits, one change each. Don't bump versions or edit CHANGELOG.md; the release
  workflow does that.
