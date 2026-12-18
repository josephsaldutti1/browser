"""Simulate browser UI completion without creating or using any real passkeys."""
from unittest import IsolatedAsyncioTestCase
from unittest.mock import AsyncMock, patch

from agentbrowser.agent import BrowserAgent
from agentbrowser.browser import AgentBrowser, BrowserConfig
from agentbrowser.signin import passkey_state, SignInBlocked


class NativePasskeyTest(IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.b = await AgentBrowser(BrowserConfig(native_passkeys=True)).start()
        self.addAsyncCleanup(self.b.close)
        await self.b.context.route("**/*", lambda r: r.fulfill(
            body="<title>Sign in</title><button>Continue</button>", content_type="text/html"))
        await self.b.goto("https://www.amazon.com/ap/signin")
        self.agent = BrowserAgent(self.b, None, ask=AsyncMock(), log=lambda _: None)

    async def test_passkey_rules(self):
        self.assertIn("Prefer Sign in with a passkey", self.agent.system)
        self.assertNotIn("Never select a passkey", self.agent.system)
        self.assertTrue(await self.b.page.evaluate("typeof window.__abPasswordFallback === 'undefined'"))
        self.assertEqual(await self.b.page.evaluate("typeof window.__abWebAuthnState"), "function")

    async def test_wait_and_drop_queued_action(self):
        with patch("agentbrowser.agent.passkey_state",
                   AsyncMock(side_effect=["pending", "pending", "completed"])):
            with patch.object(self.b, "click", AsyncMock()) as click:
                text, failed = await self.agent.run_tool("click", {"ref": "e1"})
                self.assertFalse(failed)
                self.assertIn("Verify sign-in", text)
                self.assertTrue((await self.agent.run_tool("click", {"ref": "e1"}))[1])
                click.assert_not_awaited()
        self.agent.ask.assert_not_awaited()

    async def test_rejection_uses_password_path(self):
        # Invalid options reject locally without invoking an authenticator.
        await self.b.page.evaluate("navigator.credentials.get({publicKey:{}}).catch(() => {})")
        text, failed = await self.agent.run_tool("snapshot", {})
        self.assertFalse(failed)
        self.assertIn("Use password sign-in", text)
        self.assertIsNone(await passkey_state(self.b.page))
        self.agent._skip_batch = False
        await self.b.page.evaluate("navigator.credentials.get({publicKey:{}}).catch(() => {})")
        with self.assertRaises(SignInBlocked):
            await self.agent.run_tool("snapshot", {})
