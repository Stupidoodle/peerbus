"""`peerbus setup`: wire peerbus into every harness on this machine, asking before each change.

Steps, each shown first and only run on a yes (--yes accepts them; --dry-run only prints):
  1. Claude Code: add the peerbus plugin marketplace and install the plugin. It brings the MCP
     tools and the asyncRewake hook, so idle sessions wake on mail with no flag and no dialog.
  2. Claude Code: allow the peerbus tools in the user settings, so a woken session can answer
     without stopping at a permission question (settings.json backed up first).
  3. agy: register the MCP server (`agy mcp add`, which adds or updates).
  4. Strix: add the server to ~/.strix/mcp-servers.json (backed up first).
  5. Optional, root: allowlist the peerbus channel in Claude Code's managed settings, for instant
     push with `claude --channels plugin:peerbus@peerbus`. Default no; --yes skips it unless
     --allowlist is given too.
"""

import json
import os
import platform
import shutil
import subprocess
import sys
import time
from collections.abc import Callable
from pathlib import Path

from peerbus import config

REPO = "Stupidoodle/peerbus"
PLUGIN = "peerbus@peerbus"
ENTRY = {"marketplace": "peerbus", "plugin": "peerbus"}
# allowedChannelPlugins replaces Anthropic's default list, so these are listed again to keep working.
OFFICIAL_CHANNELS = ["discord", "fakechat", "imessage", "slack", "telegram"]
TOOLS_RULE = "mcp__plugin_peerbus_peerbus"  # every tool of the plugin's MCP server, per Claude Code's rule syntax
MANAGED = Path("/Library/Application Support/ClaudeCode" if platform.system() == "Darwin" else "/etc/claude-code")


class Setup:
    def __init__(self, yes: bool, dry_run: bool, allowlist: bool) -> None:
        self.yes, self.dry_run, self.allowlist = yes, dry_run, allowlist

    def _readline(self) -> str:
        if sys.stdin.isatty():
            return sys.stdin.readline()
        try:
            with open("/dev/tty") as tty:  # under `curl | sh` stdin is the script; the answer comes from the terminal
                return tty.readline()
        except OSError:
            sys.exit("peerbus setup: no terminal to ask in; run it in a terminal, or pass --yes")

    def ask(self, question: str, default_yes: bool) -> bool:
        if self.dry_run:
            return True
        if self.yes:
            return default_yes or self.allowlist
        print(f"{question} {'[Y/n]' if default_yes else '[y/N]'} ", end="", flush=True)
        answer = self._readline().strip().lower()
        return default_yes if not answer else answer in ("y", "yes")

    def run(self, *cmd: str, ok_if: str = "") -> bool:
        print("  $ " + " ".join(cmd))
        if self.dry_run:
            return True
        r = subprocess.run(cmd, capture_output=True, text=True, check=False)
        out = (r.stdout + r.stderr).strip()
        if r.returncode == 0 or (ok_if and ok_if in out.lower()):
            return True
        print("  failed: " + (out.splitlines()[-1] if out else f"exit {r.returncode}") + " (continuing)")
        return False

    def step(self, title: str, what: str, action: Callable[[], None], default_yes: bool = True) -> None:
        print(f"\n== {title}\n{what}")
        if self.ask("Do it?", default_yes):
            action()
        else:
            print("  skipped")

    def claude_code(self) -> None:
        source = str(config.CHECKOUT) if (config.CHECKOUT / ".claude-plugin").is_dir() else REPO
        self.run("claude", "plugin", "marketplace", "add", source, ok_if="already")
        self.run("claude", "plugin", "install", PLUGIN, "--scope", "user", ok_if="already")

    def allow_tools(self) -> None:
        path = Path(os.environ.get("CLAUDE_CONFIG_DIR") or Path.home() / ".claude") / "settings.json"
        try:
            settings = json.loads(path.read_text()) if path.exists() else {}
        except ValueError:
            print(f"  {path} is not plain JSON; add {TOOLS_RULE!r} to permissions.allow by hand")
            return
        allow = settings.setdefault("permissions", {}).setdefault("allow", [])
        if TOOLS_RULE in allow:
            print(f"  already allowed in {path}")
            return
        allow.append(TOOLS_RULE)
        self.write_json(path, settings)

    def write_json(self, path: Path, data: object) -> None:
        """Write a config file, keeping a timestamped copy of the old one next to it."""
        print(f"  write {path}" + (" (backup next to it)" if path.exists() else ""))
        if self.dry_run:
            return
        if path.exists():
            shutil.copy2(path, path.with_name(f"{path.name}.bak-{time.strftime('%Y%m%d-%H%M%S')}"))
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(data, indent=2) + "\n")

    def agy(self) -> None:
        self.run("agy", "mcp", "add", "peerbus", "--", *config.launcher(), "mcp")

    def strix(self) -> None:
        path = Path.home() / ".strix" / "mcp-servers.json"
        servers = json.loads(path.read_text()) if path.exists() else []
        servers = [s for s in servers if s.get("name") != "peerbus"]
        command, *args = config.launcher()
        servers.append({
            "name": "peerbus",
            "transport": "stdio",
            "command": command,
            "args": [*args, "mcp", "--name", "strix"],  # used outside tmux; in a window, its name is used
            "notes": "peerbus: text other agent sessions (Claude Code, agy). bus_peers, then bus_send(to, text).",
        })
        self.write_json(path, servers)

    def channel_allowlist(self) -> None:
        target = MANAGED / "managed-settings.d" / "peerbus.json"
        official = [{"marketplace": "claude-plugins-official", "plugin": n} for n in OFFICIAL_CHANNELS]
        allowed = {(e["marketplace"], e["plugin"]): e for e in [ENTRY, *existing_allowlist(target), *official]}
        policy = {"channelsEnabled": True, "allowedChannelPlugins": list(allowed.values())}
        print(f"  sudo write {target}:\n" + json.dumps(policy, indent=2))
        if self.dry_run:
            return
        made = subprocess.run(["sudo", "mkdir", "-p", str(target.parent)], check=False).returncode == 0
        wrote = made and subprocess.run(
            ["sudo", "tee", str(target)], check=False, input=json.dumps(policy, indent=2) + "\n", text=True, stdout=subprocess.DEVNULL
        ).returncode == 0
        if wrote:
            print("  done. Launch with: claude --channels plugin:peerbus@peerbus")
        else:
            print("  not written (sudo was declined or failed); the wake hook from step 1 still works")


def existing_allowlist(ours: Path) -> list[dict[str, str]]:
    """Channel plugins other managed settings already allow, so adding ours doesn't take theirs away.

    Entries are {"marketplace", "plugin"} objects, as Claude Code documents them; a malformed one is skipped.
    """
    found: list[dict[str, str]] = []
    for f in [MANAGED / "managed-settings.json", *sorted((MANAGED / "managed-settings.d").glob("*.json"))]:
        if f == ours:
            continue
        try:
            entries = json.loads(f.read_text()).get("allowedChannelPlugins", [])
        except (OSError, ValueError, AttributeError):
            continue
        for e in entries if isinstance(entries, list) else []:
            if isinstance(e, dict) and isinstance(e.get("marketplace"), str) and isinstance(e.get("plugin"), str):
                found.append({"marketplace": e["marketplace"], "plugin": e["plugin"]})
    return found


def run(yes: bool, dry_run: bool, allowlist: bool = False) -> None:
    s = Setup(yes, dry_run, allowlist)
    print(f"peerbus setup (runs as: {config.CLI})" + ("  [dry run: nothing changes]" if dry_run else ""))
    if not (shutil.which("claude") or shutil.which("agy") or shutil.which("strix")):
        print("\nNo Claude Code, agy or Strix found. Any MCP client can still use it: command `"
              f"{config.CLI} mcp`.")
    if shutil.which("claude"):
        s.step("Claude Code", "Install the peerbus plugin (user scope): bus tools, plus a hook that wakes idle "
               "sessions when mail arrives. No launch flag, no dialog.", s.claude_code)
        s.step("Claude Code: let peerbus tools run", f"Add {TOOLS_RULE} to permissions.allow in your user "
               "settings, so a woken session can\nanswer on the bus without stopping at a permission question. "
               "It covers only peerbus's own tools.", s.allow_tools)
    if shutil.which("agy"):
        s.step("agy (Antigravity)", "Register the peerbus MCP server. agy wakes through `peerbus listen` "
               "background tasks; the server's instructions tell it how.", s.agy)
    if shutil.which("strix") or (Path.home() / ".strix").exists():
        s.step("Strix", "Add peerbus to ~/.strix/mcp-servers.json so scans can message your sessions.", s.strix)
    if shutil.which("claude"):
        s.step(
            "Optional: instant channel push (needs sudo)",
            f"Write a managed-settings drop-in ({MANAGED}/managed-settings.d/peerbus.json) that allowlists\n"
            "the peerbus channel, so `claude --channels plugin:peerbus@peerbus` pushes messages in with no\n"
            "warning dialog. It is a system-wide Claude Code policy and replaces Anthropic's default channel\n"
            "allowlist; channels already allowed there and the official ones are kept on the list.\n"
            "The hook from the Claude Code step already wakes sessions without this.",
            s.channel_allowlist,
            default_yes=False,
        )
    print(f"\nDone. The bus daemon starts on first use. Watch traffic live: {config.CLI} tail")
