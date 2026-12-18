"""Prefer password sign-in for Amazon in agent-controlled Chromium."""
from urllib.parse import urlsplit


class SignInBlocked(Exception):
    """End the task instead of retrying clicks behind a native dialog."""


# Only wrap interactive sign-in. Preserve conditional suggestions, passkey
# registration, non-WebAuthn requests, and any cancellation by the site.
WATCH = r"""
(() => {
  if (window !== top || location.protocol !== 'https:' ||
      !['amazon.com', 'www.amazon.com'].includes(location.hostname) ||
      !globalThis.CredentialsContainer || !globalThis.AbortSignal?.abort ||
      '__abPasswordFallback' in window) return;
  const proto = CredentialsContainer.prototype;
  const get = proto.get;
  let cancelled = false;
  Object.defineProperty(window, '__abPasswordFallback', {
    value: () => { const previous = cancelled; cancelled = false; return previous; }
  });
  proto.get = function(...args) {
    const opts = args[0];
    if (!location.pathname.startsWith('/ap/') || !opts?.publicKey ||
        ['conditional', 'silent'].includes(opts.mediation)) {
      return Reflect.apply(get, this, args);
    }
    if (opts.signal?.aborted) return Reflect.apply(get, this, args);
    // Cancel before dispatch so Chromium need not open a native chooser.
    cancelled = true;
    return Reflect.apply(get, this, [{...opts, signal: AbortSignal.abort()}]);
  };
})();
"""


async def password_fallback(page):
    if urlsplit(page.url).hostname not in ("amazon.com", "www.amazon.com"):
        return False
    try:
        return await page.evaluate("() => window.__abPasswordFallback?.() === true")
    except Exception:
        return False  # Navigation already replaced the sign-in document.


# Only monitor the lifetime of interactive operations. No credential values
# or WebAuthn options are sent to Python. Windows handles the native UI.
OBSERVE = r"""
(() => {
  if (!globalThis.CredentialsContainer || '__abWebAuthnState' in window) return;
  let active = 0, status = '';
  Object.defineProperty(window, '__abWebAuthnState', {value: () => {
    if (active) return 'pending';
    const result = status;
    status = '';
    return result;
  }});
  const proto = CredentialsContainer.prototype;
  for (const method of ['get', 'create']) {
    const original = proto[method];
    proto[method] = function(...args) {
      const request = Reflect.apply(original, this, args);
      if (args[0]?.publicKey && !['silent','conditional'].includes(args[0].mediation)) {
        active++;
        request.then(() => { active--; status = 'completed'; },
                     () => { active--; status = 'unavailable'; });
      }
      return request;
    };
  }
})();
"""


async def passkey_state(page):
    states = []
    for frame in page.frames:
        try:
            states.append(await frame.evaluate("() => window.__abWebAuthnState?.()"))
        except Exception:
            continue  # frame navigated
    return next((s for s in ("pending", "completed", "unavailable") if s in states), None)
