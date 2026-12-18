"""Local checks for the iPhone remote. No provider or vault needed."""
import argparse
from unittest import IsolatedAsyncioTestCase
from aiohttp.test_utils import TestClient, TestServer
from agentbrowser.remote import Remote, private_origin


class PhoneTest(IsolatedAsyncioTestCase):
    def test_origin(self):
        self.assertEqual(private_origin("https://pc.example.ts.net/"), "https://pc.example.ts.net")
        for bad in ("http://pc.example.ts.net", "https://example.net", "https://x.ts.net/path",
                    "https://user@pc.example.ts.net", "https://pc.ts.net?x"):
            with self.assertRaises(argparse.ArgumentTypeError):
                private_origin(bad)

    async def test_pairing(self):
        remote = Remote("test-only", None, windows_profile="temporary")
        async with TestClient(TestServer(remote.app(), host="127.0.0.1")) as phone:
            self.assertEqual((await phone.get("/state")).status, 403)
            page = await phone.get("/?key=test-only")
            self.assertEqual(page.status, 200)
            self.assertTrue(page.cookies["ab_key"]["secure"])
            self.assertEqual(page.headers["Referrer-Policy"], "no-referrer")
            state = await phone.get("/state", headers={"X-Key": "test-only"})
            self.assertTrue((await state.json())["windows_passkeys"])
            self.assertIsNone(remote.session.browser)
