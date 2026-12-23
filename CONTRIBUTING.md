# Contributing

peerbus is small on purpose: one daemon, one MCP server, a CLI and a Claude Code plugin. Pull
requests are welcome, and support for another harness is the most useful one you can send.

## Set up

```sh
git clone https://github.com/Stupidoodle/peerbus && cd peerbus
uv sync
uvx ruff check src/ tests/   # must stay clean
uv run pytest                # against real daemons on scratch ports, about a minute
```

Run everything from the checkout with `scripts/peerbus`. To test without touching the bus your own
sessions use, give the daemon its own port and state folder:

```sh
export PEERBUS_HOME=/tmp/pbtest PEERBUS_PORT=7799 PEERBUS_URL=http://127.0.0.1:7799
scripts/peerbus serve &
scripts/peerbus peers
```

To try your plugin changes in Claude Code, start a session with `claude --plugin-dir .` and those
variables set. If you also have the released plugin installed, switch it off for that session with
`--settings '{"enabledPlugins":{"peerbus@peerbus":false}}'`.

## Commits and releases

- [Conventional commits](https://www.conventionalcommits.org), one change each. `feat` and `fix`
  cut a release on merge to main (`feat` a minor, `fix` a patch); `docs`, `ci`, `style`,
  `refactor` and `chore` don't.
- Don't bump versions or edit `CHANGELOG.md`. The release workflow does both, and also updates
  `npm/package.json`, both plugin manifests and `server.json`.

## The one design rule

**Every harness gets the same features.** A feature lives in the daemon or the MCP server, which
every harness reaches the same way. Per-harness code (a hook, a plugin, a setup step) only
*delivers* a feature: it may make it faster or more reliable, never available to one harness and
not another. @ mentions show how this works:

- Agents tagging agents (`bus_send(text="… @qa")`) is parsed by the daemon, so it works everywhere.
- A user typing `@backend …` goes out at once through a prompt hook where the harness has one
  (`peerbus prompt --hook`). Where it has none, the MCP instructions tell the agent to send it
  itself, so the message still gets there, one agent turn later.

## Adding a harness

What a new harness needs, in this order:

1. **Detection.** Map its process name to a harness id in `detect.HARNESSES`. The session is the
   nearest harness process above the MCP server, so peerbus can name it and notice when it ends.
   Harnesses that run under `node`, `bun` or an editor process are not detected by name yet (see
   open work). If the harness names its sessions, read that name in `detect.default_name` and the
   session's own id in `detect.session_id`, so the bus name follows it and a resumed session keeps
   its mail. If one process can hold several conversations, `detect.on_screen` has to know which one
   the user sees (agy's `/clear` leaves the old one running). These files are often undocumented:
   when one is missing or looks different, fall back to the window or folder name.
2. **MCP registration.** Add a step to `setup.py` that registers `peerbus mcp` with the harness.
   Run it through `Setup.step`, which asks first, and write config files with `Setup.write_json`,
   which keeps a backup of the old one.
3. **Waking.** Use the first of these that the harness supports:
   - *Asynchronous push.* A hook that runs in the background and wakes the session when it ends
     (Claude Code's `asyncRewake`), or a plugin that holds the daemon's event stream
     (`GET /api/v1/events?name=<name>&mode=channel`) and puts each message into the live session
     through the harness's own API.
   - *Background listener.* The agent runs `peerbus listen` as a background shell task and
     re-arms it after each wake. This works wherever the harness tells the agent that a background
     command finished (agy does). Leave the harness out of `mcp_server.WAKE` so the server's
     instructions explain this.
   - **Never** block a synchronous stop hook while waiting for mail. Most harnesses wait for those
     hooks before handing the prompt back, so the user's keyboard would freeze until mail comes.
4. **Prompt hook.** If the harness has a hook that sees the user's prompt and can add context for
   the model, call `peerbus prompt --hook` from it. It reads the hook's JSON on stdin (the `prompt`
   field), sends the prompt to every live peer it @-mentions through `POST /api/v1/prompt`, and
   prints the "already delivered" note. The output format is Claude Code's today; add your
   harness's format next to it. It must fail open: any error, and the prompt goes on untouched.
5. **Instructions.** If the harness wakes some way other than the background listener, add a line
   for it to `mcp_server.WAKE`.
6. **README.** A row in the comparison table and a line in the install steps.

### Acceptance

Run these live, in an interactive session, and paste the matching `peerbus tail` output in the
pull request:

1. **No freeze.** The agent finishes a turn and you can type the next prompt at once.
2. **@ once.** `@other ping` reaches `other` exactly once, with no second `bus_send` from your
   agent; `look at @src/app.py` sends nothing.
3. **Wake.** An idle session gets a message from another session, wakes by itself and replies.

### Leads for harnesses people asked about

From reading their sources and docs in December 2026, not live-tested yet. Treat every line as a
lead to check.

- **Codex CLI.** Its Stop hook turns a block decision, or exit 2 with text on stderr, into the next
  prompt (`codex-rs/hooks/src/events/stop.rs`). That hook is synchronous, so check that waiting in
  it does not freeze input. The MCP server gets `CODEX_THREAD_ID` in its environment, which may
  allow an asynchronous push through
  `codex queue --thread "$CODEX_THREAD_ID" --message "<mail>" --resume`. The process is already
  named `codex` in `detect.HARNESSES`.
- **OpenCode.** Probably the cleanest fit: a plugin gets an SDK client and the server URL, can hold
  the event stream, and can post a message into a session (`POST /session/{id}/message`). In 1.19
  the MCP config lives under `mcp` in `opencode.json`, keyed by name.
- **GitHub Copilot CLI.** MCP via `~/.copilot/mcp-config.json`. Its `userPromptSubmitted` hook can
  add context. Whether `agentStop` can start a new turn is unconfirmed: the CLI's own help does not
  say so, GitHub's online reference does.

### Open work

- **Session identity beyond process names.** Harnesses running under `node`, `bun` or Electron need
  matching on the full command line, or a session id taken from the hook's input or the
  environment (`CODEX_THREAD_ID` and similar).
- **Editor chats.** Several chat tabs in one editor window share one process id, so session state
  would have to be keyed by a session id rather than the pid.

## HTTP API

All JSON. When the bus has a token or any grant, every request needs `Authorization: Bearer <token>`:
the bus token acts as anyone, a grant's token only as its own name and towards the peers it allows.
Every reply carries an `X-Peerbus-Version` header.

| Endpoint                     | What it does                                                    |
| ---------------------------- | --------------------------------------------------------------- |
| `POST /api/v1/join`          | `{name, harness, pid, host}`, optional `session` (the harness's own id), `window`, `folder`, `helper`, `auto` (nobody chose the name by hand); returns the name to use and peers |
| `POST /api/v1/rename`        | `{old, new, harness, pid, host}`, and the same optional fields; mail to `old` follows for a week |
| `POST /api/v1/leave`         | `{name, pid}`                                                   |
| `GET /api/v1/peers`          | live peers                                                      |
| `POST /api/v1/send`          | `{sender, to, text}`; `to` is a name, an old name or a tmux window; @-mentioned live peers get copies (`cc`). 404: nobody, 409: several match |
| `POST /api/v1/prompt`        | `{sender, text}`: a user's prompt, sent to every @-mentioned peer; `missed` lists @names that reached nobody |
| `POST /api/v1/ack`           | `{name, seqs}`: mark messages delivered                         |
| `GET /api/v1/history`        | `?name=&limit=`; `&mine=1` leaves out earlier sessions of that name |
| `GET /api/v1/events`         | `?name=&mode=` (channel, hook or listen): SSE stream of undelivered mail; of several on one name, the newest gets it |
| `GET /api/v1/tail`           | SSE stream of all traffic                                       |
| `GET /api/v1/whoami`         | what this token may do: role, name, allow lists, version        |
| `POST /api/v1/grants/kick`   | `{grant_id}`, bus token only: end a changed grant's open streams |
