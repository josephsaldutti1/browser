"""Offline WSL sign-in scenarios. All identities and forms are fixtures."""
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace as NS
from unittest import IsolatedAsyncioTestCase, skipUnless
from unittest.mock import AsyncMock, patch

from onepassword import AutofillBehavior, ItemCategory
from agentbrowser import onepassword_fill as op
from agentbrowser.agent import BrowserAgent
from agentbrowser.browser import AgentBrowser
from agentbrowser.session import AgentSession

EMAIL = '<form><input type="email" name="email" autocomplete="webauthn"></form>'
PASSWORD = '<form><input type="password" autocomplete="current-password"></form>'


def fake_fill(host, fields, title):
    assert host == "www.shop.test"
    return {"filled": [], "item": "Shop", "values": {k: "fixture-" + k for k in fields}}


class DesktopTest(IsolatedAsyncioTestCase):
    async def test_approval_and_rules(self):
        client = NS(vaults=NS(list=AsyncMock(return_value=[NS(id="v")])),
                    items=NS(get=AsyncMock(return_value=NS(fields=[NS(id="username", value="fixture"),
                             NS(id="password", value="private", field_type=None)]))))
        site = NS(url="https://shop.test", autofill_behavior=AutofillBehavior.ANYWHEREONWEBSITE)
        client.items.list = AsyncMock(return_value=[NS(id="id", title="Shop",
                                     category=ItemCategory.LOGIN, websites=[site])])
        request = ["www.shop.test", ["username"], None]
        with patch.dict(os.environ, {"OP_ACCOUNT": "fake"}), \
             patch.object(op.Client, "authenticate", AsyncMock(return_value=client)), \
             patch.object(op, "_desktop_approve", return_value=False) as approve:
            result = await op._desktop_request(request)
            self.assertEqual(result["filled"], [])
            client.items.get.assert_not_awaited()
            approve.return_value = True
            result = await op._desktop_request(request)
            self.assertEqual(result["values"], {"username": "fixture"})
            for rule in (AutofillBehavior.NEVER, AutofillBehavior.EXACTDOMAIN):
                site.autofill_behavior = rule
                self.assertNotIn("values", await op._desktop_request(request))
            client.items.get.assert_awaited_once()

    async def test_navigation_during_approval(self):
        async with AgentBrowser() as b:
            await b.page.route("https://*.test/**", lambda r: r.fulfill(body=EMAIL, content_type="text/html"))
            await b.goto("https://www.shop.test/")
            async def changed(*args):
                await b.page.goto("https://other.test/")
                return fake_fill("www.shop.test", ["username"], None)
            with patch.object(op, "_windows_fill") as fill, patch.object(op.asyncio, "to_thread", changed):
                result = await op.OnePasswordAutofill(None).autofill(b)
                self.assertFalse(result["filled"])
                self.assertEqual(await b.page.locator("input").input_value(), "")
                self.assertNotIn("values", result)

    @skipUnless(os.getenv("DISPLAY"), "needs a display")
    async def test_agent_button_and_tool(self):
        with TemporaryDirectory() as profile, patch.dict(os.environ, {"OP_SERVICE_ACCOUNT_TOKEN": ""}), \
             patch.object(op, "windows_python", return_value="fake"), \
             patch.object(op, "_windows_fill", side_effect=fake_fill) as fill:
            session = AgentSession(None, lambda *a: None, None, None, profile=Path(profile))
            try:
                b = await session.ensure_browser()
                await b.page.route("https://www.shop.test/**", lambda r: r.fulfill(
                    body=PASSWORD if r.request.url.endswith("/password") else EMAIL, content_type="text/html"))
                await b.goto("https://www.shop.test/")
                await b.page.wait_for_selector("html > div[style*='2147483647']", timeout=4000)
                await b.page.locator("html > div[style*='2147483647']").click()
                await b.page.wait_for_function("document.querySelector('input').value === 'fixture-username'", timeout=5000)
                await b.goto("https://www.shop.test/password")
                result = await BrowserAgent(b, None)._autofill("")
                self.assertEqual(result, {"filled": ["password"], "item": "Shop"})
                self.assertEqual(await b.page.locator("input").input_value(), "fixture-password")
                self.assertNotIn("fixture-password", json.dumps(await b.snapshot()))
                self.assertEqual(fill.call_count, 2)
            finally:
                await session.close()
