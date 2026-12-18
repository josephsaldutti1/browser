"""A floating "1Password" button inside the browser window (headed mode).

It appears on pages with a login form. Clicking it fills the form from
1Password. Your physical click is the approval, so there is no y/N prompt.

The website must not be able to press the button for you:
  * the button lives in a *closed* shadow root, so page scripts can't reach it;
  * it reacts only to real clicks (event.isTrusted), not scripted ones;
  * the hook into Python is removed from `window` before page scripts run, and
    every call must carry a random per-session token known only to this script
    (Playwright's low-level binding channel is visible to pages, so a call
    without the token is rejected).
"""
from __future__ import annotations

import json
import secrets

BINDING = "__agentbrowser_autofill"

_BUTTON_JS = r"""
(() => {
  if (window.top !== window) return;               // top-level pages only
  const call = window[BINDING]; delete window[BINDING];
  if (typeof call !== 'function') return;
  const TOKEN = TOKEN_VALUE;

  const start = () => {
    const host = document.createElement('div');
    host.style.cssText = 'all:initial;position:fixed;right:16px;bottom:16px;z-index:2147483647;display:none';
    const root = host.attachShadow({mode: 'closed'});
    // Built with createElement/textContent, never innerHTML: sites that enforce
    // Trusted Types (e.g. Google sign-in) block innerHTML and the button would vanish.
    const el = (tag, cls, text) => { const e = document.createElement(tag);
      if (cls) e.className = cls; if (text) e.textContent = text; return e; };
    root.appendChild(el('style', '', `
        * { font: 13px system-ui, sans-serif; box-sizing: border-box; }
        .wrap { display:flex; flex-direction:column; align-items:flex-end; gap:6px; }
        button { cursor:pointer; border:0; border-radius:18px; padding:8px 14px;
                 background:#0572ec; color:#fff; box-shadow:0 2px 8px rgba(0,0,0,.3); }
        button:hover { background:#0360c8; }
        button.pick { background:#fff; color:#111; border-radius:8px; }
        .msg { background:#222; color:#fff; padding:6px 10px; border-radius:8px; max-width:280px; display:none; }`));
    const wrap = el('div', 'wrap'), msg = el('div', 'msg'), picks = el('div', 'picks wrap');
    const main = el('button', 'main', '🔑 1Password');
    main.title = 'Fill this login from 1Password';
    wrap.append(msg, picks, main);
    root.appendChild(wrap);
    const show = t => { msg.textContent = t; msg.style.display = 'block';
                        clearTimeout(show.t); show.t = setTimeout(() => msg.style.display = 'none', 5000); };

    const run = async (ev, title) => {
      if (!ev.isTrusted) return;                    // ignore scripted clicks
      picks.replaceChildren(); show('Filling…');
      let r;
      try { r = await call(TOKEN, title || null); } catch (e) { r = {filled: [], reason: String(e)}; }
      if (r.filled && r.filled.length) show('Filled ' + r.filled.join(', ') + ' from "' + r.item + '"');
      else if (r.candidates) show('Several logins match this site. Pick one:');
      else show(r.reason || 'Nothing filled');
      for (const c of r.candidates || []) {         // several logins match: let the user pick
        const b = document.createElement('button');
        b.className = 'pick'; b.textContent = c;
        b.addEventListener('click', e => run(e, c));
        picks.appendChild(b);
      }
    };
    main.addEventListener('click', e => run(e));

    // Show the button only while the page has a login-looking field.
    const hasLogin = () => [...document.querySelectorAll('input')].some(el =>
      el.type === 'password' || el.type === 'email' || /username|email|one-time-code/.test(el.autocomplete || '') ||
      /user|e-?mail|login|sign.?in|identifier/i.test((el.name || '') + ' ' + (el.id || '')));
    const tick = () => {
      if (!host.isConnected) document.documentElement.appendChild(host);
      host.style.display = hasLogin() ? 'block' : 'none';
    };
    tick(); setInterval(tick, 1000);
  };
  if (document.documentElement) start();
  else document.addEventListener('DOMContentLoaded', start);
})();
"""


async def install(browser, get_autofill) -> None:
    """Add the button to every page in `browser`.

    get_autofill: async () -> OnePasswordAutofill (connected on first use).
    """
    token = secrets.token_hex(32)

    async def handler(source, call_token, item_title):
        if not isinstance(call_token, str) or not secrets.compare_digest(call_token, token):
            return {"filled": [], "reason": "rejected: call did not come from the button"}
        try:
            op = await get_autofill()
            # The trusted click on our button is the user's approval.
            return await op.autofill(browser, item_title, page=source["page"],
                                     approve=lambda *a: True)
        except Exception as ex:
            return {"filled": [], "reason": f"1Password error: {ex}"}

    await browser.context.expose_binding(BINDING, handler)
    script = (_BUTTON_JS.replace("BINDING", json.dumps(BINDING))
                        .replace("TOKEN_VALUE", json.dumps(token)))
    await browser.context.add_init_script(script)
    for p in browser.pages:  # pages already open before install
        try:
            await p.reload()
        except Exception:
            pass
