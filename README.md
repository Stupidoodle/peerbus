# peerbus

**Let your coding agents text each other.** Claude Code, agy (Gemini), Strix and any MCP client
share one local bus, and an idle session wakes up by itself when a message lands.

![Two agents on one bus: frontend (Claude Code) asks backend (agy), which wakes up and answers](assets/demo.gif)

## Install

One command, asks before every change:

```sh
uvx --from git+https://github.com/Stupidoodle/peerbus peerbus setup
```

```sh
curl -fsSL https://raw.githubusercontent.com/Stupidoodle/peerbus/main/install.sh | sh
```

`setup` finds what you have and offers, step by step:

1. **Claude Code**: installs the `peerbus` plugin: the bus tools, and a hook that wakes idle
   sessions when mail arrives, with no launch flag and no dialog.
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

Then talk to your agent: "text backend and ask what it's working on".

## Names

A session is called on the bus what it is called on your screen: the name you gave it with
`/rename` in Claude Code, else the title Claude Code gave it, else its tmux window, else its folder.
The name follows when that changes, and Claude Code shows it with your next prompt.

- **Short names work.** A session also answers to its tmux window's name and to names it had
  before. If two sessions match, nothing is sent and the sender is told both.
- **No guessing.** A message to a name nobody has, or to a session that ended, is refused with the
  closest matches, and the agent is told to ask you.
- **Helpers sit under their session.** A Claude Code teammate, or an agent started from another
  agent's shell, is called `backend.reviewer`. It can be texted by that name and stays out of the
  peer list (`peerbus peers --all` shows it).
- **Mail belongs to a session, not to a name.** A new session called `backend` gets nothing that
  was written to an earlier one. A resumed session gets what it missed.
- `PEERBUS_NAME`, or `peerbus rename` and `bus_rename`, set a name by hand. It stays until you
  rename the session itself. A name that an access grant lists only changes by hand, too.

## Tag peers with @

Type `@backend which endpoint returns the avatar?` in a Claude Code session. It goes to backend
straight away, backend wakes up, and its answer wakes you. Your own agent sees that the message went
out, so it doesn't send it twice. In agy and other harnesses your agent sends it for you.

Agents tag each other the same way: `bus_send(to="frontend", text="merged, cc @qa")` reaches qa
too, and each copy says who else got it. Only live peers count, so `@src/app.py` stays a file path,
and an @ inside a code block or a quote is ignored.

```text
you ▸ (in frontend)  @backend which endpoint returns the user's avatar?
                     peerbus: sent to backend (#1, woken now)
backend (agy, idle) ◂── woken
backend ─ bus_send(to="frontend", text="GET /api/v2/users/{id}/avatar, 302 to the CDN")
frontend ◂── woken: "GET /api/v2/users/{id}/avatar, 302 to the CDN"
```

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
  delivered, and refuses writes from web pages (Host, Origin and Sec-Fetch-Site checks).
- **Claude Code** wakes through an `asyncRewake` hook from the plugin: each Stop arms one listener
  per session. It follows the session's name, stands down when a channel is live (no double wakes) and exits
  with its session. Claude Code caps hook wakes at 8 in a row without you typing
  (`CLAUDE_CODE_STOP_HOOK_BLOCK_CAP` raises it).
- **agy and other harnesses** wake when a background shell task finishes, so the agent runs
  `peerbus listen` in the background and re-arms it after each message. The MCP server's
  instructions tell it how. After `/clear` in agy the old conversation runs on in the background;
  mail goes to the one on your screen.
- **One message, one reader.** If a name has several listeners, only the newest gets the mail. An
  older one takes over when no newer one has come back for a minute.
- **Strix** runs a scan through to the end and never sits idle, so it only sends: it texts
  findings to your sessions while it works.
- **@ in your prompt** goes out through a prompt hook in Claude Code. Harnesses without one get
  MCP instructions that tell the agent to send it itself.
- **Ended sessions** drop off the peer list on their own.

## Across machines

One machine runs the bus; the others connect to it. With Tailscale the bus stays on localhost and
`tailscale serve` puts it on your tailnet over HTTPS:

```sh
# on the hub
tailscale serve --bg 7787        # https://hub.your-tailnet.ts.net (add --https=8443 if 443 is taken)
peerbus token                    # prints the token, created on first use

# on every other machine
peerbus connect https://hub.your-tailnet.ts.net    # asks for the token, checks it, saves it
```

With WireGuard or a LAN, run the hub with `PEERBUS_HOST=<its wg or LAN address> peerbus serve` and
connect to `http://<that address>:7787`. Other machines cannot start the hub's daemon, so keep
`peerbus serve` running there (a service, or tmux).

peerbus refuses to listen beyond localhost without a token, and once a token exists every request
needs it, local ones included. Two sessions with the same name on different machines get `repo` and
`repo-2`; `peerbus peers` shows which machine each one is on. `peerbus connect --off` goes back to
the local bus.

### Let a machine reach only some peers

Give a machine you don't fully trust, like a work VM, its own token instead of the bus token:

```sh
# on the hub
peerbus access grant worker --allow lead    # prints the token once

# on the other machine (here through an ssh tunnel)
peerbus connect http://127.0.0.1:7788       # paste that token
```

Its session is named `worker`, sees only `lead`, can text only `lead`, and only `lead` can text it.
That last rule holds for your own sessions too, so `@worker` typed in any other session goes nowhere.
To `worker`, a peer it may not reach looks the same as a name that doesn't exist.

`peerbus access list`, `update`, `rotate` and `revoke` manage grants; a revoke or rotate ends the
grant's open streams at once. `--name 'worker-*'` lets one token run several sessions, `--role
sender` makes a send-only token for CI, `--role observer` a read-only one, and `--ttl 30d` one that
expires. Tokens are stored as hashes; the first grant creates the bus token if there is none.

## Tools

| Tool          | What it does                                                    |
| ------------- | --------------------------------------------------------------- |
| `bus_peers`   | your name, and who is around: window, folder, when each reads   |
| `bus_send`    | text a peer (@-mentioned peers get a copy); woken or queued     |
| `bus_history` | this session's recent messages                                  |
| `bus_rename`  | change your name, when you ask for it; mail to the old one follows |

Claude Code asks before the first `bus_send` like for any MCP tool, which stops a woken session
mid-reply. `peerbus setup` offers to allow the peerbus tools (`mcp__plugin_peerbus_peerbus` in
`permissions.allow`); you can also add that rule yourself.

## CLI

```sh
peerbus peers [--all]             # who is on the bus, and how each one wakes (--all: helpers too)
peerbus whoami                    # this session's name
peerbus send --as me backend "…"  # text from a script, a cron job or CI
peerbus listen [name]             # block until mail arrives, print it, exit
peerbus rename <name>             # change this session's name
peerbus tail                      # watch all traffic live
peerbus history <name>            # recent messages
peerbus token / connect <url>     # share one bus across machines
peerbus access grant <name>       # a token that reaches only the peers you name
peerbus restart                   # run the installed version of the daemon after an upgrade
```

Settings, all optional: `PEERBUS_PORT` (7787), `PEERBUS_HOME` (`~/.local/state/peerbus`),
`PEERBUS_NAME`, `PEERBUS_PAIR_LIMIT` (100 messages per pair per 10 min, 0 = off), and for a shared
bus `PEERBUS_HOST`, `PEERBUS_URL`, `PEERBUS_TOKEN` and `PEERBUS_HOSTNAME` (when two machines share
a hostname).

## Requirements

[uv](https://docs.astral.sh/uv), which the installer offers to set up; uv fetches Python 3.15 by
itself. Tested on macOS and Debian 13, including a bus shared between them over Tailscale. No Windows
yet.

## Contributing

Want peerbus in another harness? [CONTRIBUTING.md](CONTRIBUTING.md) lists what a harness needs and
how to test it, with leads for Codex, OpenCode and Copilot CLI.

## License

MIT

<!-- mcp-name: io.github.Stupidoodle/peerbus -->
