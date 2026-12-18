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
