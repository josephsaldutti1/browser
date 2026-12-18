"""Offline Chromium tests. All pages are synthetic; no Amazon requests leave Chromium."""
import os
from unittest import IsolatedAsyncioTestCase
from unittest.mock import AsyncMock
from agentbrowser.agent import BrowserAgent
from agentbrowser.browser import AgentBrowser, BrowserConfig
from agentbrowser.signin import password_fallback, SignInBlocked

HTML = """<title>Sign in</title><button id="go">Continue</button>
<script>
go.onclick = async () => {
  try {
    await navigator.credentials.get({publicKey: {challenge: new Uint8Array(32), timeout: 2000}});
  } catch (error) {
    document.body.textContent = error.name + ' Use your password';
  }
};
</script>"""


class SigninTest(IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.b = await AgentBrowser(BrowserConfig(watch_signin=True, headless=not os.getenv("DISPLAY"))).start()
        self.addAsyncCleanup(self.b.close)
        await self.b.context.route("**/*", lambda r: r.fulfill(body=HTML, content_type="text/html"))
        self.agent = BrowserAgent(self.b, None, ask=AsyncMock(), log=lambda _: None)
        await self.agent.run_tool("goto", {"url": "https://www.amazon.com/ap/signin"})

    async def test_native_abort_and_no_stale_click(self):
        text, error = await self.agent.run_tool("click", {"ref": "e1"})
        self.assertFalse(error)
        self.assertIn("AbortError Use your password", text)
        self.assertIn("Passkey request cancelled", text)
        self.agent.ask.assert_not_awaited()
        stale, error = await self.agent.run_tool("click", {"ref": "e1"})
        self.assertTrue(error)
        self.assertIn("Skipped stale", stale)
        self.assertFalse(await password_fallback(self.b.page))

    async def test_unrelated_origin(self):
        await self.b.goto("https://www.amazon.com.example.test/ap/signin")
        self.assertTrue(await self.b.page.evaluate("typeof window.__abPasswordFallback === 'undefined'"))

    async def test_unaffected_requests(self):
        # Invalid options settle without showing an authenticator dialog.
        await self.b.page.evaluate("""async () => {
          for (const opts of [{publicKey:{},mediation:'conditional'}, {password:true, mediation:'silent'}])
            await navigator.credentials.get(opts).catch(() => {});
          await navigator.credentials.create({publicKey:{}}).catch(() => {});
        }""")
        self.assertFalse(await password_fallback(self.b.page))

    async def test_stalled_signin(self):
        await self.b.page.evaluate("document.querySelector('button').onclick = null")
        await self.agent.run_tool("click", {"ref": "e1"})
        await self.agent.run_tool("snapshot", {})
        with self.assertRaises(SignInBlocked):
            await self.agent.run_tool("click", {"ref": "e1"})
        self.agent.ask.assert_not_awaited()
