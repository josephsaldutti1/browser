"""Lightweight headless Chromium browser built for agents.

No UI. Pages are exposed as compact text "snapshots" where every interactive
element gets a short ref (e1, e2, ...) that an agent can click / type into.
"""
from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
from typing import Any

from playwright.async_api import Browser, BrowserContext, Page, Playwright, async_playwright

# Resource types we skip by default to keep the browser lean.
LEAN_BLOCKED = {"image", "media", "font"}

# Chromium flags that trim background work we don't need headless.
LEAN_ARGS = [
    "--disable-extensions",
    "--disable-background-networking",
    "--disable-sync",
    "--disable-translate",
    "--disable-default-apps",
    "--no-first-run",
    "--mute-audio",
    "--disable-features=Translate,MediaRouter,OptimizationHints",
]

# Injected into the page: tags interactive elements with data-agent-ref and
# returns a compact description of each.
_SNAPSHOT_JS = r"""
() => {
  const sel = 'a[href],button,input,select,textarea,[role=button],[role=link],' +
              '[role=checkbox],[role=tab],[role=menuitem],[contenteditable=true],summary';
  const visible = el => {
    const r = el.getBoundingClientRect();
    const s = getComputedStyle(el);
    return r.width > 0 && r.height > 0 && s.visibility !== 'hidden' && s.display !== 'none';
  };
  document.querySelectorAll('[data-agent-ref]').forEach(e => e.removeAttribute('data-agent-ref'));
  const out = [];
  let n = 0;
  for (const el of document.querySelectorAll(sel)) {
    if (!visible(el) || el.disabled) continue;
    const ref = 'e' + (++n);
    el.setAttribute('data-agent-ref', ref);
    const tag = el.tagName.toLowerCase();
    // Never expose typed values (passwords etc.); only button-like inputs show .value.
    const t = (el.getAttribute('type') || '').toLowerCase();
    const btnValue = (tag === 'input' && ['submit','button','reset'].includes(t)) ? el.value : '';
    // aria-labelledby="id1 id2": the name lives in other elements (e.g. Amazon's Continue).
    const byIds = (el.getAttribute('aria-labelledby') || '').split(/\s+/).filter(Boolean)
      .map(id => document.getElementById(id)?.innerText || '').join(' ').trim();
    const label = (el.getAttribute('aria-label') || byIds || el.labels?.[0]?.innerText ||
                   (tag === 'input' || tag === 'textarea' ? '' : el.innerText) ||
                   btnValue || el.placeholder || el.title || el.name || '')
                   .trim().replace(/\s+/g, ' ').slice(0, 80);
    out.push({
      ref, tag,
      type: el.getAttribute('type') || el.getAttribute('role') || '',
      name: el.getAttribute('name') || '',
      autocomplete: el.getAttribute('autocomplete') || '',
      label,
      href: tag === 'a' ? el.href : undefined,
    });
  }
  return out;
}
"""


@dataclass
class BrowserConfig:
    headless: bool = True  # False = normal window with address bar and tabs
    lean: bool = True  # block images/fonts/media
    user_agent: str | None = None
    viewport: dict = field(default_factory=lambda: {"width": 1280, "height": 900})
    timeout_ms: int = 30_000
    # Folder for a saved profile (cookies, sign-ins) that survives restarts.
    # None = a fresh, throwaway profile every launch.
    user_data_dir: str | None = None
    # Extra Chromium window flags (e.g. an off-screen position); replaces --start-maximized.
    window_args: list = field(default_factory=list)
    watch_signin: bool = False
    native_passkeys: bool = False


class AgentBrowser:
    def __init__(self, config: BrowserConfig | None = None):
        self.config = config or BrowserConfig()
        self._pw: Playwright | None = None
        self._browser: Browser | None = None
        self.context: BrowserContext | None = None
        self.pages: list[Page] = []
        self.active = 0
        # Set when the window is closed / the last tab is closed.
        self.closed = asyncio.Event()

    # ---- lifecycle -------------------------------------------------------
    async def start(self) -> "AgentBrowser":
        c = self.config
        self._pw = await async_playwright().start()
        launch = dict(
            headless=c.headless,
            chromium_sandbox=c.native_passkeys,
            args=LEAN_ARGS + (c.window_args or ([] if c.headless else ["--start-maximized"])),
        )
        # Headed pages follow the real window size; headless gets a fixed viewport.
        ctx = (dict(viewport=c.viewport) if c.headless else dict(no_viewport=True))
        ctx["user_agent"] = c.user_agent
        if c.user_data_dir:
            self.context = await self._pw.chromium.launch_persistent_context(
                c.user_data_dir, **launch, **ctx)
        else:
            self._browser = await self._pw.chromium.launch(**launch)
            self.context = await self._browser.new_context(**ctx)
        if c.watch_signin or c.native_passkeys:
            from .signin import WATCH, OBSERVE
            script = OBSERVE if c.native_passkeys else WATCH
            await self.context.add_init_script(script)
            for page in self.context.pages:
                for frame in page.frames:
                    try:
                        await frame.evaluate(script)
                    except Exception:
                        pass
        self.context.on("close", lambda _: self.closed.set())
        self.context.set_default_timeout(c.timeout_ms)
        if c.lean:
            await self.context.route(
                "**/*",
                lambda route: route.abort()
                if route.request.resource_type in LEAN_BLOCKED
                else route.continue_(),
            )
        self.context.on("page", self._on_new_page)
        if not c.headless:
            # Track the tab the user is looking at in the real window.
            await self.context.expose_binding(
                "__agentFocus", lambda source: self._focus(source["page"])
            )
            await self.context.add_init_script(
                "const f=()=>{ if(!document.hidden) window.__agentFocus().catch(()=>{}) };"
                "document.addEventListener('visibilitychange', f); window.addEventListener('focus', f);"
            )
        for p in list(self.context.pages):  # a saved profile opens with a tab already
            self._on_new_page(p)
        if not self.pages:
            await self.context.new_page()
        return self

    def _on_new_page(self, page: Page) -> None:
        if page in self.pages or page.is_closed():
            return  # a saved profile's first tab can be reported twice
        self.pages.append(page)
        self.active = len(self.pages) - 1
        page.on("close", self._on_close)

    def _focus(self, page: Page) -> None:
        if page in self.pages:
            self.active = self.pages.index(page)

    def _on_close(self, page: Page) -> None:
        if page in self.pages:
            current = self.pages[self.active] if self.active < len(self.pages) else None
            self.pages.remove(page)
            self.active = (self.pages.index(current) if current in self.pages
                           else max(0, len(self.pages) - 1))
            if not self.pages:
                self.closed.set()

    async def close(self) -> None:
        try:
            if self._browser:
                await self._browser.close()
            elif self.context:
                await self.context.close()
        except Exception:
            pass  # already closed by the user
        if self._pw:
            await self._pw.stop()

    async def __aenter__(self):
        return await self.start()

    async def __aexit__(self, *exc):
        await self.close()

    @property
    def page(self) -> Page:
        if not self.pages:
            raise RuntimeError("all tabs are closed; use new_tab <url>")
        return self.pages[self.active]

    # ---- navigation ------------------------------------------------------
    async def goto(self, url: str) -> dict:
        if "://" not in url:
            url = "https://" + url
        await self.page.goto(url, wait_until="domcontentloaded")
        return await self.snapshot()

    async def back(self) -> dict:
        await self.page.go_back(wait_until="domcontentloaded")
        return await self.snapshot()

    async def forward(self) -> dict:
        await self.page.go_forward(wait_until="domcontentloaded")
        return await self.snapshot()

    async def new_tab(self, url: str | None = None) -> dict:
        await self.context.new_page()
        return await self.goto(url) if url else {"tab": self.active}

    async def switch_tab(self, index: int) -> dict:
        self.active = index
        await self.page.bring_to_front()
        return await self.snapshot()

    async def tabs(self) -> list[dict]:
        return [
            {"index": i, "url": p.url, "title": await p.title(), "active": i == self.active}
            for i, p in enumerate(self.pages)
        ]

    # ---- reading ---------------------------------------------------------
    async def snapshot(self, max_text: int = 4000) -> dict:
        """Compact, agent-readable view of the current page."""
        # A click/Enter may have started a navigation; reading the page while it's
        # being replaced fails with "Execution context was destroyed". Wait and retry.
        for attempt in range(5):
            p = self.page
            try:
                await p.wait_for_load_state("domcontentloaded")
            except Exception:
                pass
            try:
                elements = await p.evaluate(_SNAPSHOT_JS)
                text = await p.evaluate("() => document.body ? document.body.innerText : ''")
                break
            except Exception as ex:
                if attempt == 4 or not any(s in str(ex) for s in (
                        "context was destroyed", "navigat", "Target closed")):
                    raise
                await asyncio.sleep(0.5)
        return {
            "url": p.url,
            "title": await p.title(),
            "text": " ".join(text.split())[:max_text],
            "elements": elements,
        }

    async def screenshot(self, path: str, full_page: bool = False) -> str:
        await self.page.screenshot(path=path, full_page=full_page)
        return path

    async def evaluate(self, js: str) -> Any:
        return await self.page.evaluate(js)

    # ---- acting ----------------------------------------------------------
    def _loc(self, ref: str):
        return self.page.locator(f'[data-agent-ref="{ref}"]')

    async def click(self, ref: str) -> dict:
        await self._loc(ref).click()
        await asyncio.sleep(0.3)
        return await self.snapshot()

    async def type(self, ref: str, text: str, submit: bool = False) -> dict:
        loc = self._loc(ref)
        await loc.fill(text)
        if submit:
            await loc.press("Enter")
            await asyncio.sleep(0.5)
        return await self.snapshot()

    async def fill_secret(self, ref: str, secret: str) -> None:
        """Fill a field without echoing the value back into a snapshot.

        Used by the credential layer so secrets never reach the agent/LLM.
        """
        await self._loc(ref).fill(secret)

    async def select(self, ref: str, value: str) -> dict:
        await self._loc(ref).select_option(value)
        return await self.snapshot()

    async def press(self, key: str) -> dict:
        await self.page.keyboard.press(key)
        await asyncio.sleep(0.3)
        return await self.snapshot()
