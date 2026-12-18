"""Exercise the browser offline with a temporary profile and no API keys."""
from unittest import IsolatedAsyncioTestCase
from agentbrowser.browser import AgentBrowser


class BrowserTest(IsolatedAsyncioTestCase):
    async def test_form(self):
        async with AgentBrowser() as browser:
            await browser.page.set_content("""
                <title>Offline test</title>
                <input id="name" aria-label="Name">
                <button onclick="document.title = document.querySelector('input').value">OK</button>
            """)
            initial = await browser.snapshot()
            self.assertEqual(initial["title"], "Offline test")
            typed = await browser.type(initial["elements"][0]["ref"], "Hello WSL")
            result = await browser.click(typed["elements"][1]["ref"])
            self.assertEqual(result["title"], "Hello WSL")
