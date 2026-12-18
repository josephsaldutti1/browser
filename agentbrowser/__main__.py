"""Run the headless browser.

  python -m agentbrowser              # interactive REPL for humans
  python -m agentbrowser --jsonl      # JSON-lines over stdin/stdout for agents

JSON-lines protocol: one request per line, one response per line.
  -> {"id": 1, "cmd": "goto", "args": {"url": "example.com"}}
  <- {"id": 1, "ok": true, "result": {...snapshot...}}
"""
from __future__ import annotations

import argparse
import asyncio
import json
import os
import shlex
import sys

from .browser import AgentBrowser, BrowserConfig

COMMANDS = {
    "goto": ("url",),
    "back": (),
    "forward": (),
    "snapshot": (),
    "click": ("ref",),
    "type": ("ref", "text"),
    "select": ("ref", "value"),
    "press": ("key",),
    "screenshot": ("path",),
    "tabs": (),
    "new_tab": ("url",),
    "switch_tab": ("index",),
    "evaluate": ("js",),
    "autofill": ("item_title",),  # 1Password; agent never sees the values
}

_op = None  # lazily connected OnePasswordAutofill
_op_lock = asyncio.Lock()


async def get_autofill():
    """Connect to 1Password on first use; shared by the command and the button."""
    global _op
    async with _op_lock:
        if _op is None:
            from .onepassword_fill import OnePasswordAutofill
            _op = await OnePasswordAutofill.connect()
        return _op


async def dispatch(b: AgentBrowser, cmd: str, args: dict):
    if cmd not in COMMANDS:
        raise ValueError(f"unknown command {cmd!r}; known: {', '.join(COMMANDS)}")
    if cmd == "autofill":
        return await (await get_autofill()).autofill(b, args.get("item_title"))
    if cmd == "switch_tab":
        args["index"] = int(args["index"])
    return await getattr(b, cmd)(**args)


def render(snap) -> str:
    if not isinstance(snap, dict) or "elements" not in snap:
        return json.dumps(snap, indent=2, default=str)
    lines = [f"# {snap['title']}  <{snap['url']}>", snap["text"][:1500], ""]
    for e in snap["elements"][:80]:
        kind = e["tag"] + (f"[{e['type']}]" if e["type"] else "")
        lines.append(f"  [{e['ref']}] {kind} {e['label']}")
    if len(snap["elements"]) > 80:
        lines.append(f"  ... {len(snap['elements']) - 80} more")
    return "\n".join(lines)


async def repl(b: AgentBrowser):
    print("agentbrowser REPL. Commands:", ", ".join(COMMANDS), "| quit")
    loop = asyncio.get_running_loop()
    while True:
        line = (await loop.run_in_executor(None, input, "> ")).strip()
        if not line:
            continue
        if line in ("quit", "exit"):
            return
        parts = shlex.split(line, posix=False)
        cmd, rest = parts[0], parts[1:]
        names = COMMANDS.get(cmd, ())
        # last parameter swallows the remaining words (for "type e3 hello world")
        if names and len(rest) > len(names):
            rest = rest[: len(names) - 1] + [" ".join(rest[len(names) - 1 :])]
        try:
            print(render(await dispatch(b, cmd, dict(zip(names, rest)))))
        except Exception as ex:  # keep the REPL alive
            print(f"error: {ex}")


async def jsonl(b: AgentBrowser):
    loop = asyncio.get_running_loop()
    while True:
        line = await loop.run_in_executor(None, sys.stdin.readline)
        if not line:
            return
        if not line.strip():
            continue
        req = {}
        try:
            req = json.loads(line)
            result = await dispatch(b, req["cmd"], req.get("args", {}))
            resp = {"id": req.get("id"), "ok": True, "result": result}
        except Exception as ex:
            resp = {"id": req.get("id"), "ok": False, "error": str(ex)}
        sys.stdout.write(json.dumps(resp, default=str) + "\n")
        sys.stdout.flush()


async def main():
    ap = argparse.ArgumentParser(prog="agentbrowser")
    ap.add_argument("--jsonl", action="store_true", help="agent mode: JSON lines on stdio")
    ap.add_argument("--channel", default="chrome",
                    help="chrome | msedge | bundled (Playwright's own Chromium)")
    ap.add_argument("--full", action="store_true", help="load images/fonts/media too")
    ap.add_argument("--headed", action="store_true",
                    help="show a normal browser window (address bar, tabs); loads images too")
    ap.add_argument("--no-button", action="store_true",
                    help="headed mode without the in-page 1Password button")
    a = ap.parse_args()
    cfg = BrowserConfig(
        channel=None if a.channel == "bundled" else a.channel,
        headless=not a.headed,
        lean=not (a.full or a.headed),
    )
    async with AgentBrowser(cfg) as b:
        # Quitting the browser window ends the program too.
        async def exit_when_closed():
            await b.closed.wait()
            os._exit(0)
        asyncio.create_task(exit_when_closed())
        if a.headed and not a.no_button:
            from .autofill_button import install
            await install(b, get_autofill)
        await (jsonl(b) if a.jsonl else repl(b))


if __name__ == "__main__":
    asyncio.run(main())
