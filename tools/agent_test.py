"""Agent-side test: drive a login with the same commands an agent sends.

    python tools/agent_test.py <login url>

Uses agentbrowser.__main__.dispatch (exactly what --jsonl runs), in a visible
window with a throwaway profile. Each `autofill` asks for approval in THIS
terminal (y/N), and 1Password may ask too. It fills the username, continues to
the password step and fills that, then STOPS: signing in is left to the human.
Everything the agent receives is written to agent_view.json so you can check
that no secret ever reached the agent.
"""
from __future__ import annotations

import asyncio
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from agentbrowser.__main__ import dispatch  # noqa: E402
from agentbrowser.browser import AgentBrowser, BrowserConfig  # noqa: E402

seen: list = []  # every response the agent got


async def agent(b, cmd, **args):
    res = await dispatch(b, cmd, args)
    seen.append({"cmd": cmd, "args": args, "result": res})
    if isinstance(res, dict) and "elements" in res:
        print(f"  <- {cmd}: '{res['title']}' {res['url'][:70]}  ({len(res['elements'])} elements)")
    else:
        print(f"  <- {cmd}: {res}")
    return res


def find(snap, *words, tags=("button", "input", "a")):
    for e in snap["elements"]:
        label = (e["label"] or "").lower()
        if e["tag"] in tags and any(w in label for w in words):
            return e["ref"]
    return None


async def main(url):
    async with AgentBrowser(BrowserConfig(headless=False, lean=False)) as b:
        print("1) goto login page")
        snap = await agent(b, "goto", url=url)
        print("   fields the agent sees:",
              [(e["ref"], e["type"] or e["tag"], e["label"]) for e in snap["elements"] if e["tag"] == "input"])

        print("2) autofill (approve in 1Password if asked, then type y here)")
        r = await agent(b, "autofill")
        if not r.get("filled"):
            print("   nothing filled, stopping.")
        else:
            print("3) continue to the password step")
            snap = await agent(b, "snapshot")
            ref = find(snap, "continue", "next")
            if ref:
                snap = await agent(b, "click", ref=ref)
            else:
                snap = await agent(b, "press", key="Enter")
            await asyncio.sleep(2)
            snap = await agent(b, "snapshot")
            has_pw = await b.page.evaluate(
                "() => [...document.querySelectorAll('input[type=password]')]"
                ".some(i => i.getBoundingClientRect().width > 0)")
            if has_pw:
                print("4) autofill the password (type y here when asked)")
                await agent(b, "autofill")
            else:
                print("   no password box on this page; the site may want a code or a captcha.")
        with open("agent_view.json", "w", encoding="utf-8") as f:
            json.dump(seen, f, indent=1, default=str)
        print("\nDone. The agent stops here: click Sign in yourself if you want to,"
              " then close the window to end the test.")
        await b.closed.wait()


if __name__ == "__main__":
    asyncio.run(main(sys.argv[1]))
