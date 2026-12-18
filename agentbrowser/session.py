"""One agent "session": a browser plus Claude, shared by every front end
(the desktop app window, the phone remote, later a real server).

The front end supplies these callbacks:
    log(line, tag)                 tag: claude | error | result | dim | None
    ask(prompt) -> str             Claude's questions and risky-click approvals
    approve(item, url, fields) -> bool    1Password fills
    on_usage(request, total)       token/cost counters (dicts), after every model call
"""
from __future__ import annotations

import os
from pathlib import Path

from .agent import BrowserAgent, format_usage
from .browser import AgentBrowser, BrowserConfig

HOME = Path(os.environ.get("AGENTBROWSER_HOME", Path.home() / "AgentBrowser"))
PROFILE = HOME / "agent-profile"
# A real (headed) Chromium parked off-screen: sites treat it like a normal browser.
OFFSCREEN = ["--window-position=-32000,-32000", "--window-size=1280,900"]


def tag_for(line: str) -> str | None:
    s = line.lstrip()
    if s.startswith("[claude]") or s.startswith("[ai]"):
        return "claude"
    if s.startswith("!"):
        return "error"
    return None


class AgentSession:
    def __init__(self, client, log, ask, approve, profile: Path = PROFILE, on_usage=None, pick_item=None, windows_profile=None, hf_preference=None):
        """client: an Anthropic client for Claude models, or None to create one when needed."""
        self.client, self.log, self.ask, self.approve = client, log, ask, approve
        self.pick_item = pick_item
        self.hf_preference = hf_preference
        self.on_usage = on_usage or (lambda request, total: None)
        self.request = self._zero()
        self.total = self._zero()
        self.profile = Path(profile)
        self.windows_profile = windows_profile
        self.browser: AgentBrowser | None = None

    @staticmethod
    def _zero() -> dict:
        return {"input": 0, "output": 0, "cost": 0.0, "calls": 0}

    def _count(self, inp: int, out: int, cost) -> None:
        for u in (self.request, self.total):
            u["input"] += inp
            u["output"] += out
            u["calls"] += 1
            u["cost"] = None if cost is None or u["cost"] is None else u["cost"] + cost
        self.on_usage(dict(self.request), dict(self.total))

    async def ensure_browser(self) -> AgentBrowser:
        if self.browser and not self.browser.closed.is_set():
            return self.browser
        if self.windows_profile:
            self.log("Windows Chromium · Passkeys first · Choose 1Password in Windows", "dim")
            config = BrowserConfig(headless=False, lean=False, user_data_dir=self.windows_profile,
                                   native_passkeys=True, window_args=["--window-size=1200,820"])
        else:
            self.log("starting browser ...", "dim")
            self.profile.mkdir(parents=True, exist_ok=True)
            config = BrowserConfig(headless=False, lean=False, user_data_dir=str(self.profile),
                                   window_args=OFFSCREEN, watch_signin=True)
        b = AgentBrowser(config)
        try:
            await b.start()
            from .autofill_button import install
            from .onepassword_fill import OnePasswordAutofill
            await install(b, OnePasswordAutofill.connect)
        except Exception as e:
            await b.close()
            if "existing browser session" in str(e) or "ProcessSingleton" in str(e):
                raise RuntimeError("The agent browser profile is already in use: close the "
                                   "other AgentBrowser agent (desktop app or phone server).") from e
            raise
        self.browser = b
        return b

    async def set_window(self, show: bool) -> None:
        b = self.browser
        if not b or b.closed.is_set():
            return
        cdp = await b.context.new_cdp_session(b.page)
        try:
            wid = (await cdp.send("Browser.getWindowForTarget"))["windowId"]
            await cdp.send("Browser.setWindowBounds",
                           {"windowId": wid, "bounds": {"windowState": "normal"}})
            if show:
                await cdp.send("Browser.setWindowBounds", {"windowId": wid, "bounds":
                               {"left": 80, "top": 40, "width": 1280, "height": 900}})
                await cdp.send("Browser.setWindowBounds",
                               {"windowId": wid, "bounds": {"windowState": "maximized"}})
                await b.page.bring_to_front()
            else:
                await cdp.send("Browser.setWindowBounds", {"windowId": wid, "bounds":
                               {"left": -32000, "top": -32000, "width": 1280, "height": 900}})
        finally:
            await cdp.detach()

    async def run(self, text: str, model: str, effort: str, show_when_done: bool) -> str:
        """Run one request. Raises on API errors / cancellation (front end reports)."""
        self.request = self._zero()
        self.on_usage(dict(self.request), dict(self.total))
        b = await self.ensure_browser()
        if not self.windows_profile:
            await self.set_window(show=False)
        url = b.page.url
        task = text if url in ("", "about:blank") else \
            f"(The browser is currently on {url}.)\n\n{text}"
        agent = BrowserAgent(b, self.client, effort=effort, model=model,
                             log=lambda s: self.log(s.strip("\n"), tag_for(s)),
                             ask=self.ask, approve=self.approve, on_usage=self._count, pick_item=self.pick_item,
                             hf_preference=self.hf_preference)
        try:
            result = await agent.run(task)
        finally:
            if agent.client is not None:
                self.client = agent.client   # reuse the Claude client next time
            self.log(f"tokens: {format_usage(self.request)}", "dim")
        self.log("=== Result ===", "result")
        self.log(result, "result")
        if show_when_done and not b.closed.is_set():
            await self.set_window(show=True)
            self.log(f"showing {b.page.url}", "dim")
        return result

    @property
    def url(self) -> str:
        b = self.browser
        return b.page.url if b and not b.closed.is_set() else ""

    async def screenshot(self) -> bytes | None:
        b = self.browser
        if not b or b.closed.is_set():
            return None
        return await b.page.screenshot(type="jpeg", quality=70)

    async def close(self) -> None:
        if self.browser:
            await self.browser.close()
