"""stdio MCP server for any harness.

It joins the bus on start under the session's name (tmux window, else folder), and in a Claude
Code session launched with the peerbus channel it holds the daemon's SSE stream and pushes each
message straight into the session as a channel turn. Elsewhere the wake hook or `peerbus listen`
does the waking.
"""

import asyncio
import json
import logging
from collections.abc import Callable
from typing import Annotated, Any

import httpx2 as httpx
from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import ToolAnnotations
from pydantic import Field

from peerbus import client, config, detect, envelope, identity
from peerbus.channel import Channel, ChannelMCPServer

log = logging.getLogger("peerbus")

WAKE = {
    "claude-code": "Messages arrive by themselves: a <channel source=\"peerbus\"> turn, or a <peerbus-batch>\n"
    "reminder from the wake hook.",
    "strix": "A scan runs to the end and is never woken: send what matters while you work, and read\n"
    "replies with bus_history() if you are waiting for one.",
}
LISTEN = (
    f"To be woken when mail arrives, run `{config.CLI} listen` as a BACKGROUND shell task; it exits\n"
    "with the message. Re-arm it after every wake."
)


def instructions(harness: str) -> str:
    """The server's instructions, written for the harness that runs it."""
    return f"""peerbus: text other agent sessions (Claude Code, agy, Strix, any MCP client), here or on other machines.
You are already on the bus; bus_peers() shows your name and who is around.
{WAKE.get(harness, LISTEN)}
A peer also answers to its tmux window's name and to names it had before. If bus_send finds nobody, or
several, nothing was sent: ask the user who is meant, never pick another peer yourself.
Reply with bus_send(to=NAME, text=...). Every other live peer you @-mention in the text gets a copy
too, so "@qa" pulls a third session into the thread; a message's cc lists who else got it.
author="user" on a message means a person typed it in the sender's session.
When the user writes @NAME in a prompt, that text is for peer NAME. If a "[peerbus] ... already
delivered" note follows the prompt, it went out already: do not send it again. Without that note,
send it yourself with bus_send(to=NAME, text=<the user's words>).
Answer only when you have something to say: no bare acknowledgements, no thank-you loops."""


Name = Annotated[str, Field(pattern=r"^[A-Za-z0-9][A-Za-z0-9._-]{0,39}$", description="a peer's bus name")]
READ_ONLY = ToolAnnotations(readOnlyHint=True, openWorldHint=False)

channel = Channel()
server = ChannelMCPServer(name="peerbus", instructions=instructions(detect.harness()), middleware=[channel.middleware])
# `on`: the name the channel stream was opened under
state: dict[str, Any] = {"name": "", "on": "", "harness": detect.harness(), "pid": None, "push": False, "stream": None}
tasks: set[asyncio.Task[None]] = set()


def _bus[T](fn: Callable[..., T], *args: object) -> T:
    """Run a bus call; turn its failure into a ToolError so the model sees what to do next."""
    try:
        return fn(*args)
    except client.BusError as exc:
        raise ToolError(str(exc)) from exc


def _me() -> str:
    """This session's name now: its hooks and `peerbus rename` change it too, so it is never remembered here."""
    state["name"] = identity.current(state["pid"]) or state["name"]
    return str(state["name"])


def _whoami(helpers: bool = False) -> dict[str, Any]:
    me, everyone = _me(), _bus(client.peers)
    helper = any(p["name"] == me and p.get("helper") for p in everyone)
    lead = me.rpartition(".")[0] if helper else me  # it sees its own helpers, a helper the others of its parent

    def ours(name: str) -> bool:
        return name == detect.under(lead, name.rpartition(".")[2])

    shown = [p for p in everyone if helpers or not p.get("helper") or p["name"] == me or ours(p["name"])]
    hidden = len(everyone) - len(shown)
    return {"me": me, "push": state["push"], "peers": shown, **({"helpers_not_shown": hidden} if hidden else {})}


@server.tool(annotations=READ_ONLY)
def bus_peers(helpers: bool = False) -> dict[str, Any]:
    """Who you are on the bus, whether messages are pushed to you live, and every peer: `wake` says when it reads
    a message, `window` and `folder` what it is. helpers=true also lists other sessions' teammates and subprocesses."""
    return _whoami(helpers)


@server.tool(meta={"anthropic/alwaysLoad": True}, annotations=ToolAnnotations(openWorldHint=False))
def bus_send(to: Name, text: Annotated[str, Field(min_length=1, max_length=config.MAX_TEXT)]) -> dict[str, Any]:
    """Text peer `to`; other live peers @-mentioned in `text` get a copy (see cc in the result).

    `wake` in the result says when it is read. An error means nothing was sent.
    """
    return _bus(client.send, _me(), to, text)


@server.tool(annotations=READ_ONLY)
def bus_history(limit: Annotated[int, Field(ge=1, le=100)] = 20) -> list[dict[str, Any]]:
    """Your recent messages, sent and received, oldest first."""
    return _bus(client.history, _me(), limit, True)


@server.tool(annotations=ToolAnnotations(idempotentHint=True, openWorldHint=False))
async def bus_rename(name: Name) -> dict[str, Any]:
    """Change your bus name. Only when the user asks for it: it follows the session's name by itself, and peers
    know you by it. Mail to the old name still reaches you."""
    old = _me()
    _, state["name"] = await asyncio.to_thread(_bus, identity.rename, name, old)
    if state["on"] != state["name"] and (stream := state["stream"]) is not None:
        await stream.aclose()
    return _whoami()


def _ack_later(seq: int) -> None:
    task = asyncio.get_running_loop().create_task(asyncio.to_thread(client.ack, _me(), [seq]))
    tasks.add(task)
    task.add_done_callback(_ack_done)


def _ack_done(task: asyncio.Task[None]) -> None:
    tasks.discard(task)
    if not task.cancelled() and (exc := task.exception()) is not None:
        log.warning("ack failed, the message will be pushed again on reconnect: %s", exc)


async def _consume() -> None:
    """Hold the daemon's SSE stream for our name; push each message in, ack once it is written."""
    timeout = httpx.Timeout(10, read=None)
    while True:
        try:
            async with (
                httpx.AsyncClient(**client.connection(), timeout=timeout) as c,
                c.stream("GET", "/api/v1/events", params={"name": (name := _me()), "mode": "channel"}) as r,
            ):
                state["stream"], state["on"] = r, name
                if r.is_error:
                    await r.aread()
                    raise client.BusError(f"HTTP {r.status_code}")
                async for event in httpx.EventSource(r):
                    if event.event != "messages":
                        continue
                    for m in json.loads(event.data):
                        meta = {"from": m["sender"], "seq": str(m["seq"])}
                        if envelope.by_user(m):
                            meta["author"] = "user"
                        if cc := envelope.cc_of(m):
                            meta["cc"] = ",".join(cc)
                        await channel.push(m["text"], meta, lambda seq=m["seq"]: _ack_later(seq))
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # noqa: BLE001  reconnect whatever ended it
            # A rename closes the stream on purpose; a daemon restart drops it; a bad token is refused.
            log.debug("stream ended: %r", exc)
        finally:
            state["stream"] = None
        await asyncio.sleep(2)  # never a tight loop, whatever ended the stream


async def _follow() -> None:
    """With the channel on, no hook listens: follow the session's name here, and move the stream along."""
    while True:
        await asyncio.sleep(config.WATCH_S)
        try:
            state["name"] = await asyncio.to_thread(identity.follow, _me(), state["pid"])
        except Exception as exc:  # noqa: BLE001  a look that failed is repeated, never fatal
            log.debug("could not follow the session's name: %r", exc)
        if state["name"] != state["on"] and (stream := state["stream"]) is not None:
            await stream.aclose()


async def _background() -> None:
    await asyncio.to_thread(client.ensure_daemon)
    state["name"] = await asyncio.to_thread(identity.join, state["name"])
    state["push"] = detect.channel_enabled()
    log.info("joined as %s (%s), push=%s", state["name"], state["harness"], state["push"])
    if state["push"]:
        await asyncio.gather(_consume(), _follow())


server.background = _background


def run(name: str = "") -> None:
    if name in detect.UNNAMED and (detect.window() or detect.parent()):
        name = ""  # setup writes `--name strix`: that only says what runs here, the window says which one it is
    state["name"] = identity.claim(detect.slug(name) if name else "")
    state["pid"] = identity.session_pid()
    server.run("stdio")
