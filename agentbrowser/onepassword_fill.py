"""1Password autofill for AgentBrowser.

Design rule: the agent (LLM) NEVER sees a secret. It can only say "autofill
this page". This module looks up the matching Login item, asks a human to
approve, fills the fields directly in Chromium, and reports back only *which*
fields were filled, never their values.

Auth (official SDK, `pip install onepassword-sdk`):
  * OP_SERVICE_ACCOUNT_TOKEN=...   -> service account (scoped to chosen vaults)
  * OP_ACCOUNT=<account name>      -> DesktopAuth: the 1Password desktop app
                                      prompts you to authorize (needs
                                      Settings > Developer > "Integrate with
                                      other apps" turned on)
"""
from __future__ import annotations

import asyncio
import json
import os
from pathlib import Path
import subprocess
import sys
from dataclasses import dataclass
from urllib.parse import urlparse

from onepassword import AutofillBehavior, Client, DesktopAuth, ItemCategory, ItemFieldType

INTEGRATION_NAME = "agentbrowser"
INTEGRATION_VERSION = "0.1.0"

# Finds login fields on the page and tags them; returns tags only.
_FIND_FIELDS_JS = r"""
() => {
  const vis = el => { const r = el.getBoundingClientRect();
    return r.width > 0 && r.height > 0 && getComputedStyle(el).visibility !== 'hidden'; };
  document.querySelectorAll('[data-op-fill]').forEach(el => el.removeAttribute('data-op-fill'));
  const inputs = [...document.querySelectorAll('input')].filter(vis);
  const ac = (el, ...v) => v.some(x => (el.autocomplete || '').includes(x));
  const pw = inputs.find(el => el.type === 'password' && !ac(el, 'new-password'));
  const otp = inputs.find(el => ac(el, 'one-time-code') ||
      /otp|totp|2fa|mfa|one.?time|verification/i.test(el.name + ' ' + el.id));
  let user = inputs.find(el => ac(el, 'username', 'email'));
  if (!user && pw) {           // nearest text/email input before the password box
    const before = inputs.filter(el => ['text','email','tel'].includes(el.type) &&
      (el.compareDocumentPosition(pw) & Node.DOCUMENT_POSITION_FOLLOWING));
    user = before[before.length - 1];
  }
  // Username-first flows (Amazon, Microsoft, ...): no visible password yet, and the
  // field may only be marked by its name/id/label, e.g. name="email" autocomplete="webauthn".
  const textLike = el => ['text', 'email', 'tel', ''].includes(el.type);
  const HINT = /user|e-?mail|login|sign.?in|account|identifier|phone|mobile/i;
  const hinted = el => HINT.test([el.name, el.id, el.autocomplete, el.placeholder,
      el.getAttribute('aria-label'), el.labels?.[0]?.innerText].join(' '));
  if (!user) user = inputs.find(el => textLike(el) && hinted(el) && !/search/i.test(el.name + el.id));
  if (!user && !pw) user = inputs.find(el => el.type === 'email');
  const out = {};
  for (const [k, el] of Object.entries({username: user, password: pw, otp})) {
    if (el && (!el.form || new URL(el.form.action || location.href, location.href).origin === location.origin)) {
      el.setAttribute('data-op-fill', k); out[k] = true; }
  }
  return out;
}
"""


def _host(url: str) -> str:
    h = (urlparse(url if "://" in url else "https://" + url).hostname or "").lower()
    return h


def _matches(page_host: str, site_url: str, behavior) -> bool:
    site = _host(site_url)
    if not site or behavior == AutofillBehavior.NEVER:
        return False
    if behavior == AutofillBehavior.EXACTDOMAIN:
        return page_host == site
    site = site.removeprefix("www.")
    return page_host == site or page_host.endswith("." + site)


@dataclass
class Match:
    vault_id: str
    item_id: str
    title: str


class OnePasswordAutofill:
    def __init__(self, client: Client, approve=None):
        self.client = client
        self.approve = approve or console_approve
        self._index: list[tuple[str, str, str, list]] | None = None

    @classmethod
    async def connect(cls, approve=None) -> "OnePasswordAutofill":
        token = os.environ.get("OP_SERVICE_ACCOUNT_TOKEN")
        account = os.environ.get("OP_ACCOUNT")
        if not token and windows_python():
            return cls(None, approve)
        if not (token or account):
            raise RuntimeError("Configure the Windows 1Password SDK bridge in WSL or set OP_ACCOUNT.")
        client = await Client.authenticate(
            auth=token or DesktopAuth(account),
            integration_name=INTEGRATION_NAME,
            integration_version=INTEGRATION_VERSION,
        )
        return cls(client, approve)

    async def _build_index(self):
        # Item overviews include websites but no secret values.
        self._index = []
        for v in await self.client.vaults.list():
            for it in await self.client.items.list(v.id):
                if it.category == ItemCategory.LOGIN and it.websites:
                    self._index.append((v.id, it.id, it.title, it.websites))

    async def find(self, url: str) -> list[Match]:
        if self._index is None:
            await self._build_index()
        host = _host(url)
        return [
            Match(vid, iid, title)
            for vid, iid, title, sites in self._index
            if any(_matches(host, w.url, w.autofill_behavior) for w in sites)
        ]

    async def autofill(self, browser, item_title: str | None = None,
                       page=None, approve=None) -> dict:
        """Fill a page's login form (default: the active tab). Returns no secret values."""
        page = page or browser.page
        approve = approve or self.approve
        if urlparse(page.url).scheme != "https" or urlparse(page.url).port not in (None, 443):
            return {"filled": [], "reason": "autofill requires HTTPS on port 443"}
        url = page.url
        fields = await page.evaluate(_FIND_FIELDS_JS)
        if not fields:
            return {"filled": [], "reason": "no login fields found"}
        # Pin the original elements before any approval or vault prompts.
        handles = {k: await page.query_selector(f'[data-op-fill="{k}"]')
                   for k in fields if k in ("username", "password", "otp")}
        if page.url != url or not handles or not all(handles.values()):
            return {"filled": [], "reason": "login form changed; retry"}
        if self.client is None:
            # Windows displays its own mandatory native confirmation.
            result = await asyncio.to_thread(_windows_fill, urlparse(url).hostname,
                                             list(handles), item_title)
        else:
            result = await self._approved_values(url, handles, item_title, approve)
        values = result.pop("values", {})
        try:
            for key, handle in handles.items():
                if not values.get(key):
                    continue
                if page.url != url or not await handle.evaluate(
                    """(e, key) => e.isConnected && e.dataset.opFill === key &&
                       (key !== 'password' || e.type === 'password') &&
                       (!e.form || new URL(e.form.action || location.href, location.href).origin === location.origin)""", key):
                    result["reason"] = "login form changed; retry"
                    break
                await handle.fill(values[key], timeout=5000)
                result["filled"].append(key)
        except Exception:
            result["reason"] = "login form changed or could not be filled"
        finally:
            values.clear()
            for handle in handles.values():
                await handle.dispose()
        return result

    async def _approved_values(self, url, fields, item_title, approve):
        matches = await self.find(url)
        if item_title:
            matches = [m for m in matches if m.title == item_title]
        if not matches:
            return {"filled": [], "reason": f"no 1Password login for {_host(url)}"}
        if len(matches) > 1:
            return {"filled": [], "reason": "multiple logins match; pass item_title",
                    "candidates": [m.title for m in matches]}
        m = matches[0]
        ok = approve(m.title, url, sorted(fields))
        if hasattr(ok, "__await__"):   # the app window asks asynchronously
            ok = await ok
        if not ok:
            return {"filled": [], "reason": "denied by user"}

        item = await self.client.items.get(m.vault_id, m.item_id)
        values = {}
        for f in item.fields:
            if f.id == "username" or (f.field_type == ItemFieldType.EMAIL and "username" not in values):
                values["username"] = f.value
            elif f.id == "password":
                values["password"] = f.value
            elif f.field_type == ItemFieldType.TOTP and f.details is not None:
                code = getattr(getattr(f.details, "content", None), "code", None)
                if code:
                    values["otp"] = code
        return {"filled": [], "item": m.title,
                "values": {k: values[k] for k in fields if values.get(k)}}


def windows_python():
    path = Path.home() / ".config/agentbrowser/windows-python"
    if sys.platform == "linux" and path.is_file():
        return path.read_text().strip()
    return None


def _windows_fill(host, fields, title):
    # No secrets or query strings in process arguments, environment or logs.
    try:
        script = subprocess.check_output(["wslpath", "-w", str(Path(__file__).resolve())],
                                         text=True, timeout=5).strip()
        proc = subprocess.run([windows_python(), "-I", script, "--desktop-fill"],
                              input=json.dumps([host, fields, title]).encode(),
                              capture_output=True, timeout=180, check=True)
        return json.loads(proc.stdout)
    except (ValueError, OSError, subprocess.SubprocessError):
        raise RuntimeError("Windows 1Password bridge unavailable or timed out.") from None


def _desktop_approve(title, url, fields):
    import ctypes
    message = f"Fill {', '.join(fields)} from 1Password item {title!r}?\n\nSite: {url}"
    # Yes/No, default No, foreground and topmost.
    return ctypes.windll.user32.MessageBoxW(None, message, "AgentBrowser · 1Password",
                                           0x4 | 0x100 | 0x10000 | 0x40000) == 6


async def _desktop_request(request):
    host, fields, title = request
    if not host or _host("https://" + host) != host or any(
            c not in "abcdefghijklmnopqrstuvwxyz0123456789.-" for c in host):
        return {"filled": [], "reason": "invalid site"}
    fields = [k for k in ("username", "password", "otp") if k in fields]
    if not fields:
        return {"filled": [], "reason": "no login fields"}
    config = Path.home() / "AgentBrowser" / "config.json"
    account = os.getenv("OP_ACCOUNT")
    if not account and config.exists():
        account = json.loads(config.read_text(encoding="utf-8-sig")).get("op_account")
    if not account:
        return {"filled": [], "reason": "Set op_account in the Windows AgentBrowser config."}
    client = await Client.authenticate(auth=DesktopAuth(account), integration_name=INTEGRATION_NAME,
                                       integration_version=INTEGRATION_VERSION)
    op = OnePasswordAutofill(client)
    return await op._approved_values("https://" + host, fields, title, _desktop_approve)


def console_approve(title: str, url: str, fields: list[str]) -> bool:
    """Human-in-the-loop approval on the local console (not via the agent's stdin)."""
    prompt = f"\n[1Password] Fill {', '.join(fields)} from '{title}' into {url}? [y/N] "
    try:
        tty = open("CONIN$" if sys.platform == "win32" else "/dev/tty", "r")
        out = open("CONOUT$" if sys.platform == "win32" else "/dev/tty", "w")
    except OSError:
        return False  # no human present -> deny
    with tty, out:
        out.write(prompt)
        out.flush()
        return tty.readline().strip().lower() in ("y", "yes")

if __name__ == "__main__" and sys.platform == "win32" and sys.argv[1:] == ["--desktop-fill"]:
    try:
        response = asyncio.run(_desktop_request(json.load(sys.stdin)))
    except Exception:
        response = {"filled": [], "reason": "Windows 1Password unavailable. Unlock the app and enable Developer > Integrate with other apps."}
    print(json.dumps(response))
