"""Desktop-app entry point: a normal browser window with the 1Password button.

No console. Settings, the saved browser profile and a log live in
%USERPROFILE%\\AgentBrowser\\. Closing the window (or its last tab) quits.
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import sys
from pathlib import Path

from .autofill_button import install
from .browser import AgentBrowser, BrowserConfig

HOME = Path(os.environ.get("AGENTBROWSER_HOME", Path.home() / "AgentBrowser"))
CONFIG = HOME / "config.json"
START_URL = "https://www.google.com"

log = logging.getLogger("agentbrowser")


def find_icon() -> str:
    """The installer drops a versioned icon-<hash>.ico next to the exe (dodges
    Windows' icon cache); otherwise use the bundled / source-tree icon."""
    if getattr(sys, "frozen", False):
        app_dir = Path(sys.executable).parent
        versioned = sorted(app_dir.glob("icon-*.ico"))
        if versioned:
            return str(versioned[-1])
        return str(Path(getattr(sys, "_MEIPASS", app_dir)) / "agentbrowser.ico")
    return str(Path(__file__).resolve().parent.parent / "agentbrowser.ico")


def load_config() -> dict:
    try:
        return json.loads(CONFIG.read_text(encoding="utf-8-sig"))  # tolerate BOM (PowerShell 5.1)
    except (OSError, ValueError):
        return {}


def save_config(cfg: dict) -> None:
    HOME.mkdir(parents=True, exist_ok=True)
    CONFIG.write_text(json.dumps(cfg, indent=2), encoding="utf-8")


def first_run_setup(cfg: dict) -> dict:
    """Ask once for the 1Password account name (not a secret)."""
    import tkinter as tk
    from tkinter import simpledialog

    root = tk.Tk()
    root.withdraw()
    name = simpledialog.askstring(
        "AgentBrowser setup",
        "Your 1Password account name, as shown at the top of the\n"
        "1Password app's sidebar (leave blank to skip):\n\n"
        "Also turn on Settings > Developer > 'Integrate with other apps'\n"
        "in the 1Password app.",
        parent=root,
    )
    root.destroy()
    cfg["op_account"] = (name or "").strip()
    cfg.setdefault("start_url", START_URL)
    save_config(cfg)
    return cfg


def show_error(msg: str) -> None:
    try:
        import tkinter as tk
        from tkinter import messagebox
        root = tk.Tk()
        root.withdraw()
        messagebox.showerror("AgentBrowser", msg, parent=root)
        root.destroy()
    except Exception:
        pass


async def run(cfg: dict) -> None:
    if cfg.get("op_account") and not os.environ.get("OP_SERVICE_ACCOUNT_TOKEN"):
        os.environ["OP_ACCOUNT"] = cfg["op_account"]

    _op = None
    lock = asyncio.Lock()

    async def get_autofill():
        nonlocal _op
        async with lock:
            if _op is None:
                from .onepassword_fill import OnePasswordAutofill
                _op = await OnePasswordAutofill.connect()
            return _op

    browser_cfg = BrowserConfig(
        headless=False,
        lean=False,
        user_data_dir=str(HOME / "profile"),
    )
    async with AgentBrowser(browser_cfg) as b:
        await install(b, get_autofill)
        try:
            await b.page.goto(cfg.get("start_url", START_URL))
        except Exception as ex:
            log.warning("start page failed: %s", ex)
        log.info("browser open")
        stop_branding = None
        if sys.platform == "win32":
            import threading
            from .win_identity import start_branding
            stop_branding = threading.Event()
            exe = sys.executable if getattr(sys, "frozen", False) else None
            start_branding(browser_cfg.user_data_dir, find_icon(), exe, stop_branding)
        await b.closed.wait()
        if stop_branding:
            stop_branding.set()
        log.info("window closed, exiting")


def main() -> None:
    HOME.mkdir(parents=True, exist_ok=True)
    handlers = [logging.FileHandler(HOME / "agentbrowser.log", encoding="utf-8")]
    if os.environ.get("AGENTBROWSER_DEV"):  # run-dev.ps1: also show the log in the terminal
        handlers.append(logging.StreamHandler())
    logging.basicConfig(handlers=handlers, level=logging.INFO,
                        format="%(asctime)s %(levelname)s %(message)s")
    cfg = load_config()
    from .onepassword_fill import windows_python
    if "op_account" not in cfg and not windows_python():
        cfg = first_run_setup(cfg)
    try:
        asyncio.run(run(cfg))
    except KeyboardInterrupt:  # Ctrl-C in the run-dev.ps1 terminal
        log.info("stopped with Ctrl-C")
        os._exit(0)
    except Exception as ex:
        msg = str(ex)
        if "existing browser session" in msg or "ProcessSingleton" in msg:
            # Already running: Chromium has opened a new tab in that window.
            log.info("already running; opened a tab there")
            os._exit(0)
        log.exception("crashed")
        show_error(f"AgentBrowser stopped:\n\n{msg}\n\nDetails: {HOME / 'agentbrowser.log'}")
        sys.exit(1)


if __name__ == "__main__":
    main()
