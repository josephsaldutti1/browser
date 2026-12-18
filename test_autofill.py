"""Offline test of the 1Password autofill flow using a fake SDK client."""
import asyncio, json
from types import SimpleNamespace as NS
from onepassword import AutofillBehavior, ItemCategory, ItemFieldType
from agentbrowser.browser import AgentBrowser
from agentbrowser.onepassword_fill import OnePasswordAutofill

HTML = """<form><input name=login placeholder=Email><input type=password name=pw>
<input name=totp_code><button>Sign in</button></form>"""

class FakeClient:
    vaults = NS(list=None); items = NS(list=None, get=None)
    def __init__(self):
        async def vlist(): return [NS(id="v1")]
        async def ilist(v): return [
            NS(id="i1", title="Test site", category=ItemCategory.LOGIN,
               websites=[NS(url="https://login.test", autofill_behavior=AutofillBehavior.ANYWHEREONWEBSITE)]),
            NS(id="i2", title="Other", category=ItemCategory.LOGIN,
               websites=[NS(url="https://evil-login.test", autofill_behavior=AutofillBehavior.ANYWHEREONWEBSITE)])]
        async def iget(v, i): return NS(fields=[
            NS(id="username", field_type=ItemFieldType.TEXT, value="fake-user", details=None),
            NS(id="password", field_type=ItemFieldType.CONCEALED, value="fake-pass-123", details=None),
            NS(id="otp", field_type=ItemFieldType.TOTP, value="otpauth://x",
               details=NS(content=NS(code="424242")))])
        self.vaults = NS(list=vlist); self.items = NS(list=ilist, get=iget)

async def main():
    async with AgentBrowser() as b:
        await b.page.route("https://*.test/**", lambda r: r.fulfill(body=HTML, content_type="text/html"))
        op = OnePasswordAutofill(FakeClient(), approve=lambda *a: True)
        await b.goto("https://app.login.test/")
        res = await op.autofill(b); print("subdomain:", res)
        vals = await b.evaluate("() => [...document.querySelectorAll('input')].map(i => i.value)")
        print("page values:", vals)
        snap = await b.snapshot(); print("secret in snapshot?", "fake-pass-123" in json.dumps(snap))
        await b.goto("https://phish.test/"); print("other domain:", await op.autofill(b))
        denied = OnePasswordAutofill(FakeClient(), approve=lambda *a: False)
        await b.goto("https://login.test/"); print("denied:", await denied.autofill(b))
asyncio.run(main())
