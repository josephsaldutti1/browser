"""Phone remote: serve the agent to your iPhone as a home-screen web app.

    python -m agentbrowser.remote [--port 8765]

The agent and browser run on this PC (the browser stays off-screen). The phone
sends requests, watches the action log live, answers approvals, and sees a
screenshot of the final page. Access needs the secret key in the link / QR code
printed at startup (kept in %USERPROFILE%\\AgentBrowser\\remote.json; delete
that file to make a new key and lock out old links).
"""
from __future__ import annotations

import argparse
import asyncio
import hmac
import itertools
import json
import os
import secrets
import socket
import sys
from pathlib import Path
from urllib.parse import urlparse

import anthropic
from aiohttp import web

from .agent import DEFAULT_MODEL, MODELS, _op_account_from_config, format_usage
from .session import HOME, AgentSession

PAGE = Path(__file__).with_name("remote_page.html")
ICON = Path(__file__).resolve().parent.parent / "agentbrowser.png"
EFFORTS = ["low", "medium", "high", "xhigh", "max"]


def load_key() -> str:
    f = HOME / "remote.json"
    try:
        return json.loads(f.read_text(encoding="utf-8-sig"))["key"]
    except (OSError, ValueError, KeyError):
        key = secrets.token_urlsafe(24)
        HOME.mkdir(parents=True, exist_ok=True)
        f.write_text(json.dumps({"key": key}), encoding="utf-8")
        return key


def lan_ip() -> str:
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect(("10.255.255.255", 1))  # no packet is sent; picks the LAN interface
        return s.getsockname()[0]
    except OSError:
        return "127.0.0.1"
    finally:
        s.close()


class Remote:
    def __init__(self, key: str, client, windows_profile=None):
        self.key = key
        self.events: list[dict] = []           # history, replayed to (re)connecting phones
        self.seq = itertools.count(1)
        self.subscribers: set[asyncio.Queue] = set()
        self.pending: dict[str, asyncio.Future] = {}
        self.task: asyncio.Task | None = None
        self.session = AgentSession(client, self.log, self.ask, self.approve,
                                    on_usage=self.usage, pick_item=self.pick_item, windows_profile=windows_profile)
        self.last_usage: dict | None = None

    def usage(self, request: dict, total: dict) -> None:
        self.last_usage = {"request": format_usage(request), "total": format_usage(total)}
        self.emit(type="usage", **self.last_usage)

    # ---- events ------------------------------------------------------------
    def emit(self, **event) -> None:
        event["id"] = next(self.seq)
        self.events = (self.events + [event])[-600:]
        for q in self.subscribers:
            q.put_nowait(event)

    def log(self, line: str, tag: str | None = None) -> None:
        print(line, flush=True)
        self.emit(type="log", text=line, tag=tag)

    async def _question(self, kind: str, title: str, text: str):
        qid = secrets.token_hex(6)
        fut = asyncio.get_running_loop().create_future()
        self.pending[qid] = fut
        self.emit(type="ask", qid=qid, kind=kind, title=title, text=text)
        try:
            return await fut
        finally:
            self.pending.pop(qid, None)
            self.emit(type="answered", qid=qid)

    async def pick_item(self, labels):
        # Keep the full vault inventory out of the remote event history.
        while True:
            title = await self._question("text", "1Password", "Enter the item title (never a token). "
                                         "Use /refresh after adding an item, or Skip to cancel.")
            if not title or not title.strip():
                return None
            if title.strip() == "/refresh":
                return "refresh"
            matches = [i for i, label in enumerate(labels)
                       if label.rsplit(" · ", 1)[0].casefold() == title.strip().casefold()]
            if len(matches) == 1:
                return matches[0]
            if matches:
                from .hf_auth import numbered_picker
                choice = await numbered_picker([labels[i] for i in matches],
                                               lambda text: self._question("text", "1Password", text))
                return matches[choice] if isinstance(choice, int) else choice
            self.log("No matching item. Check the title or refresh.", "dim")

    async def ask(self, prompt: str) -> str:
        prompt = prompt.strip()
        if "[y/N]" in prompt:
            q = prompt.replace("[agent]", "").replace("[y/N]", "").strip()
            ok = await self._question("yesno", "Allow?", q)
            self.log(f"you {'allowed' if ok else 'declined'}: {q}", "dim")
            return "y" if ok else "n"
        q = prompt.replace("[agent asks]", "").rstrip("> \n").strip()
        return await self._question("text", "Claude asks", q) or ""

    async def approve(self, title: str, url: str, fields: list[str]) -> bool:
        host = urlparse(url).hostname or url
        q = f"Fill {', '.join(fields)} from 1Password item '{title}' into {host}?"
        ok = await self._question("yesno", "1Password", q)
        self.log(f"1Password fill {'approved' if ok else 'declined'} ({', '.join(fields)})", "dim")
        return bool(ok)

    # ---- running requests -----------------------------------------------------
    @property
    def busy(self) -> bool:
        return self.task is not None and not self.task.done()

    async def _run(self, text: str, model: str, effort: str) -> None:
        self.emit(type="busy", value=True)
        result = None
        try:
            result = await self.session.run(text, model, effort, show_when_done=False)
        except asyncio.CancelledError:
            self.log("stopped.", "error")
        except anthropic.AuthenticationError:
            self.log("Claude API: key missing or rejected (ANTHROPIC_API_KEY).", "error")
        except anthropic.APIStatusError as e:
            self.log(f"Claude API error {e.status_code}: {e.message}", "error")
        except anthropic.APIConnectionError:
            self.log("Claude API: network error.", "error")
        except Exception as e:
            self.log(f"error: {type(e).__name__}: {e}", "error")
        finally:
            for fut in self.pending.values():
                fut.cancel()
            self.emit(type="done", result=result, url=self.session.url)
            self.emit(type="busy", value=False)

    # ---- http --------------------------------------------------------------
    def authed(self, request: web.Request) -> bool:
        given = (request.query.get("key") or request.headers.get("X-Key")
                 or request.cookies.get("ab_key") or "")
        return hmac.compare_digest(given.encode(), self.key.encode())

    @web.middleware
    async def auth(self, request: web.Request, handler):
        if request.path == "/icon.png" or self.authed(request):
            return await handler(request)
        await asyncio.sleep(1)  # slow down guessing
        return web.Response(status=403, text="AgentBrowser: open the link from the PC's terminal.")

    async def index(self, request):
        html = PAGE.read_text(encoding="utf-8").replace("__KEY__", self.key)
        resp = web.Response(text=html, content_type="text/html",
                            headers={"Cache-Control": "no-store"})
        resp.headers["Referrer-Policy"] = "no-referrer"
        private = bool(self.session.windows_profile)
        resp.set_cookie("ab_key", self.key, max_age=None if private else 365 * 86400,
                        secure=private, httponly=True, samesite="Strict")
        return resp

    async def manifest(self, request):
        return web.json_response({
            "name": "AgentBrowser", "short_name": "Agent",
            "start_url": f"/?key={self.key}", "display": "standalone",
            "background_color": "#0d0b14", "theme_color": "#0d0b14",
            "icons": [{"src": "/icon.png", "sizes": "512x512", "type": "image/png"}]})

    async def icon(self, request):
        return web.FileResponse(ICON)

    async def state(self, request):
        return web.json_response({"windows_passkeys": bool(self.session.windows_profile), "busy": self.busy, "url": self.session.url,
                                  "models": list(MODELS), "efforts": EFFORTS,
                                  "default_model": DEFAULT_MODEL, "usage": self.last_usage})

    async def run(self, request):
        data = await request.json()
        text = (data.get("text") or "").strip()
        model, effort = data.get("model", DEFAULT_MODEL), data.get("effort", "medium")
        if not text or model not in MODELS or effort not in EFFORTS:
            return web.json_response({"error": "bad request"}, status=400)
        if self.busy:
            return web.json_response({"error": "already running"}, status=409)
        self.emit(type="user", text=text, model=MODELS[model], effort=effort)
        self.task = asyncio.create_task(self._run(text, model, effort))
        return web.json_response({"ok": True})

    async def stop(self, request):
        if self.busy:
            self.task.cancel()
        return web.json_response({"ok": True})

    async def answer(self, request):
        data = await request.json()
        fut = self.pending.get(data.get("qid", ""))
        if fut and not fut.done():
            fut.set_result(data.get("value"))
        return web.json_response({"ok": True})

    async def screenshot(self, request):
        img = await self.session.screenshot()
        if img is None:
            return web.Response(status=404, text="no page yet")
        return web.Response(body=img, content_type="image/jpeg",
                            headers={"Cache-Control": "no-store"})

    async def stream(self, request):
        resp = web.StreamResponse(headers={"Content-Type": "text/event-stream",
                                           "Cache-Control": "no-store"})
        await resp.prepare(request)
        last = int(request.headers.get("Last-Event-ID") or 0)
        q: asyncio.Queue = asyncio.Queue()
        self.subscribers.add(q)
        try:
            for ev in [e for e in self.events if e["id"] > last]:
                await resp.write(f"id: {ev['id']}\ndata: {json.dumps(ev)}\n\n".encode())
            while True:
                try:
                    ev = await asyncio.wait_for(q.get(), 15)
                    await resp.write(f"id: {ev['id']}\ndata: {json.dumps(ev)}\n\n".encode())
                except asyncio.TimeoutError:
                    await resp.write(b": keepalive\n\n")
        except (ConnectionResetError, asyncio.CancelledError):
            pass
        finally:
            self.subscribers.discard(q)
        return resp

    def app(self) -> web.Application:
        app = web.Application(middlewares=[self.auth])
        app.add_routes([
            web.get("/", self.index), web.get("/manifest.json", self.manifest),
            web.get("/icon.png", self.icon), web.get("/state", self.state),
            web.get("/events", self.stream), web.get("/screenshot", self.screenshot),
            web.post("/run", self.run), web.post("/stop", self.stop),
            web.post("/answer", self.answer)])
        return app


def print_link(url: str) -> None:
    try:
        sys.stdout.reconfigure(encoding="utf-8")
        import qrcode
        qr = qrcode.QRCode(border=2)
        qr.add_data(url)
        qr.print_ascii(invert=True)
    except Exception:
        pass
    if url.startswith("https://"):
        print(f"Scan this private link in Safari. Keep it secret.\n{url}\n"
              "Leave Windows unlocked nearby. Ctrl-C ends this remote session.", flush=True)
        return
    print(f"\nOn your iPhone (same Wi-Fi), scan the QR code with the Camera app or open:\n  {url}\n"
          "Then in Safari: Share -> Add to Home Screen.\nCtrl-C here stops the server.\n", flush=True)


def private_origin(value):
    parsed = urlparse(value)
    if (parsed.scheme != "https" or not (parsed.hostname or "").endswith(".ts.net")
            or parsed.netloc != parsed.hostname or parsed.path not in ("", "/")
            or parsed.params or parsed.query or parsed.fragment):
        raise argparse.ArgumentTypeError("Use the HTTPS origin printed by Tailscale Serve, e.g. https://pc.example.ts.net")
    return "https://" + parsed.hostname


async def main_async(port: int, iphone=None) -> None:
    if not os.environ.get("OP_ACCOUNT") and not os.environ.get("OP_SERVICE_ACCOUNT_TOKEN"):
        acct = _op_account_from_config()
        if acct:
            os.environ["OP_ACCOUNT"] = acct
    if iphone:
        from .windows_browser import configure
        remote = Remote(secrets.token_urlsafe(32), None, windows_profile=configure())
    else:
        remote = Remote(load_key(), None)
    runner = web.AppRunner(remote.app(), access_log=None)
    await runner.setup()
    await web.TCPSite(runner, "127.0.0.1" if iphone else "0.0.0.0", port).start()
    origin = iphone or f"http://{lan_ip()}:{port}"
    print_link(f"{origin}/?key={remote.key}")
    try:
        await asyncio.Event().wait()
    finally:
        await remote.session.close()
        await runner.cleanup()


def main() -> None:
    ap = argparse.ArgumentParser(prog="agentbrowser.remote", description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--port", type=int, default=8765)
    ap.add_argument("--iphone", type=private_origin, metavar="HTTPS_ORIGIN",
                    help="Windows passkeys via private Tailscale Serve, loopback only")
    a = ap.parse_args()
    try:
        asyncio.run(main_async(a.port, a.iphone))
    except KeyboardInterrupt:
        print("stopped.")


if __name__ == "__main__":
    main()
