"""Run the desktop agent with Windows passkeys or password sign-in.

    python -m agentbrowser.agent_app --auth passkey
    python -m agentbrowser.agent_app --auth passkey --browser-only
    python -m agentbrowser.agent_app --auth password

Windows passkey mode keeps Chromium visible for native authentication.
"""
from __future__ import annotations

import argparse
import asyncio
import concurrent.futures
import os
import queue
import threading
import tkinter as tk
from pathlib import Path
from tkinter import messagebox, simpledialog
from urllib.parse import urlparse

import anthropic

from .agent import DEFAULT_MODEL, MODELS, _op_account_from_config, format_usage
from .session import AgentSession
from .hf_auth import desktop_preference, read_preference, hf_token

BG, PANEL, FG, DIM = "#0d0b14", "#15121f", "#e4e4e7", "#8b8794"
PURPLE, GREEN, RED = "#a78bfa", "#4ade80", "#f87171"


class ItemPicker(simpledialog.Dialog):
    def __init__(self, parent, labels):
        self.labels = labels
        super().__init__(parent, "1Password · Hugging Face")

    def body(self, master):
        tk.Label(master, text="Choose a 1Password item for Hugging Face", font=("TkDefaultFont", 13, "bold")).pack(anchor="w")
        tk.Label(master, text="Search by item title or vault. Refresh after adding an item.").pack(anchor="w", pady=6)
        self.query = tk.StringVar()
        search = tk.Entry(master, textvariable=self.query)
        search.pack(fill="x", pady=(0, 8))
        frame = tk.Frame(master)
        frame.pack(fill="both", expand=True)
        self.listbox = tk.Listbox(frame, width=62, height=min(10, max(4, len(self.labels))),
                                  exportselection=False, activestyle="dotbox")
        scroll = tk.Scrollbar(frame, command=self.listbox.yview)
        scroll.pack(side="right", fill="y")
        self.listbox.configure(yscrollcommand=scroll.set)
        self.listbox.pack(side="left", fill="both", expand=True)
        self.query.trace_add("write", self.filter_items)
        self.filter_items()
        if not self.labels:
            tk.Label(master, text="No items found. Add an item in 1Password and refresh.").pack()
        self.listbox.bind("<Double-Button-1>", self.ok)
        return search

    def filter_items(self, *_):
        query = self.query.get().strip().casefold()
        self.rows = [i for i, label in enumerate(self.labels) if query in label.casefold()]
        self.listbox.delete(0, "end")
        for i in self.rows:
            self.listbox.insert("end", self.labels[i])
        if hasattr(self, "use"):
            self.use.configure(state="disabled")

    def buttonbox(self):
        bar = tk.Frame(self)
        bar.pack(fill="x", padx=8, pady=8)
        tk.Button(bar, text="Refresh", command=self.refresh).pack(side="left")
        self.use = tk.Button(bar, text="Use item", command=self.ok, state="disabled")
        self.use.pack(side="right")
        tk.Button(bar, text="Cancel", command=self.cancel).pack(side="right", padx=8)
        self.listbox.bind("<<ListboxSelect>>", lambda _: self.use.configure(
            state="normal" if self.listbox.curselection() else "disabled"))
        self.bind("<Return>", self.ok)
        self.bind("<Escape>", self.cancel)

    def refresh(self):
        self.result = "refresh"
        self.cancel()

    def validate(self):
        return bool(self.listbox.curselection())

    def apply(self):
        self.result = self.rows[self.listbox.curselection()[0]]


class Worker:
    """Owns the asyncio loop (browser + agent) on a background thread."""

    def __init__(self, app: "App", model: str, effort: str, windows_profile=None):
        self.app, self.model, self.effort = app, model, effort
        self.loop = asyncio.new_event_loop()
        self.task: asyncio.Task | None = None
        self.session = AgentSession(None, app.log, self._ask, self._approve, pick_item=self.pick_item, windows_profile=windows_profile,
                                    hf_preference=desktop_preference(),
                                    on_usage=lambda r, t: app.call(lambda: app.show_usage(r, t)))
        threading.Thread(target=self.loop.run_forever, daemon=True).start()

    def submit(self, text: str, model: str, effort: str) -> None:
        self.model, self.effort = model, effort
        def start():
            self.task = self.loop.create_task(self._run(text))
        self.loop.call_soon_threadsafe(start)

    def stop(self) -> None:
        self.loop.call_soon_threadsafe(lambda: self.task and self.task.cancel())

    def shutdown(self) -> None:
        fut = asyncio.run_coroutine_threadsafe(self.session.close(), self.loop)
        try:
            fut.result(timeout=5)
        except Exception:
            pass

    async def _run(self, text: str) -> None:
        app = self.app
        try:
            await self.session.run(text, self.model, self.effort, show_when_done=True)
        except asyncio.CancelledError:
            app.log("stopped.", "error")
        except anthropic.AuthenticationError:
            app.log("Claude API: key missing or rejected (ANTHROPIC_API_KEY).", "error")
        except anthropic.APIStatusError as e:
            app.log(f"Claude API error {e.status_code}: {e.message}", "error")
        except anthropic.APIConnectionError:
            app.log("Claude API: network error.", "error")
        except Exception as e:  # keep the app alive for the next request
            app.log(f"error: {type(e).__name__}: {e}", "error")
        finally:
            app.call(app.idle)

    # ---- dialogs (run on the Tk thread, awaited here) --------------------
    async def change_hf(self):
        try:
            await hf_token(self.pick_item, preference=desktop_preference(), change=True)
        except (RuntimeError, OSError) as ex:
            self.app.log(str(ex), "error")
        finally:
            self.app.call(self.app.idle)

    async def pick_item(self, labels):
        return await self.app.dialog(lambda: ItemPicker(self.app.root, labels).result)

    async def _ask(self, prompt: str) -> str:
        prompt = prompt.strip()
        if "[y/N]" in prompt:
            q = prompt.replace("[agent]", "").replace("[y/N]", "").strip()
            ok = await self.app.dialog(lambda: messagebox.askyesno("Allow?", q, parent=self.app.root))
            self.app.log(f"you {'allowed' if ok else 'declined'}: {q}", "dim")
            return "y" if ok else "n"
        await self.session.set_window(show=True)
        q = prompt.replace("[agent asks]", "").rstrip("> \n").strip()
        ans = await self.app.dialog(
            lambda: simpledialog.askstring("AgentBrowser asks", q, parent=self.app.root))
        return ans or ""

    async def _approve(self, title: str, url: str, fields: list[str]) -> bool:
        host = urlparse(url).hostname or url
        q = f"Fill {', '.join(fields)} from 1Password item '{title}' into {host}?"
        ok = await self.app.dialog(lambda: messagebox.askyesno("1Password", q, parent=self.app.root))
        self.app.log(f"1Password fill {'approved' if ok else 'declined'} ({', '.join(fields)})", "dim")
        return ok


class App:
    def __init__(self, model: str, effort: str, windows_profile=None):
        self.q: queue.Queue = queue.Queue()
        root = self.root = tk.Tk()
        root.title("AgentBrowser · Windows passkeys" if windows_profile else "AgentBrowser · Passwords")
        root.geometry("760x560")
        root.configure(bg=BG)
        ico = Path(__file__).resolve().parent.parent / "agentbrowser.ico"
        if ico.exists():
            try:
                root.iconbitmap(str(ico))
            except tk.TclError:
                pass

        top = tk.Frame(root, bg=BG)
        top.pack(fill="x", padx=14, pady=(14, 8))
        self.entry = tk.Entry(top, font=("Segoe UI", 13), bg=PANEL, fg=FG,
                              insertbackground=FG, relief="flat", highlightthickness=1,
                              highlightbackground="#2a2540", highlightcolor=PURPLE)
        self.entry.pack(side="left", fill="x", expand=True, ipady=8, ipadx=8)
        self.entry.bind("<Return>", lambda e: self.go())
        self.button = tk.Button(top, text="Go", width=7, command=self.go, font=("Segoe UI", 11, "bold"),
                                bg=PURPLE, fg="#0d0b14", activebackground="#c4b5fd",
                                relief="flat", cursor="hand2")
        self.button.pack(side="left", padx=(8, 0), ipady=5)

        opts = tk.Frame(root, bg=BG)
        opts.pack(fill="x", padx=14, pady=(0, 8))
        self.model_var = tk.StringVar(value=model)
        self.effort_var = tk.StringVar(value=effort)
        for label, var, choices in (("Model", self.model_var, list(MODELS)),
                                    ("Effort", self.effort_var,
                                     ["low", "medium", "high", "xhigh", "max"])):
            tk.Label(opts, text=label, bg=BG, fg=DIM, font=("Segoe UI", 9)).pack(side="left")
            m = tk.OptionMenu(opts, var, *choices)
            m.configure(bg=PANEL, fg=FG, activebackground="#2a2540", activeforeground=FG,
                        relief="flat", highlightthickness=0, font=("Segoe UI", 9),
                        width=max(len(c) for c in choices))
            m["menu"].configure(bg=PANEL, fg=FG, activebackground=PURPLE)
            m.pack(side="left", padx=(4, 14))

        hf = tk.Frame(root, bg=BG)
        hf.pack(fill="x", padx=14, pady=(0, 8))
        self.hf_label = tk.Label(hf, bg=BG, fg=FG, anchor="w")
        self.hf_change = tk.Button(hf, text="Change", command=self.change_hf, bg=PANEL, fg=FG)
        self.hf_forget = tk.Button(hf, text="Forget", command=self.forget_hf, bg=PANEL, fg=FG)
        self.hf_forget.pack(side="right")
        self.hf_change.pack(side="right", padx=6)
        self.hf_label.pack(side="left", fill="x", expand=True)
        self.show_hf()

        self.text = tk.Text(root, bg="#08070d", fg=FG, font=("Consolas", 10), relief="flat",
                            wrap="word", padx=10, pady=8, state="disabled",
                            highlightthickness=0)
        self.text.pack(fill="both", expand=True, padx=14, pady=(0, 6))
        self.usage = tk.Label(root, text="tokens: none yet", bg=BG, fg=DIM, anchor="w",
                              font=("Consolas", 9))
        self.usage.pack(fill="x", padx=14, pady=(0, 10))
        for tag, color in (("claude", PURPLE), ("error", RED), ("result", GREEN), ("dim", DIM),
                           ("you", "#ffffff")):
            self.text.tag_configure(tag, foreground=color)

        self.busy = False
        self.worker = Worker(self, MODELS[model], effort, windows_profile)
        self.log("Type a request and press Enter. Approvals pop up here.", "dim")
        root.protocol("WM_DELETE_WINDOW", self.quit)
        root.after(50, self._pump)
        self.entry.focus_set()

    # ---- thread-safe helpers ---------------------------------------------
    def call(self, fn) -> concurrent.futures.Future:
        fut: concurrent.futures.Future = concurrent.futures.Future()
        self.q.put((fn, fut))
        return fut

    def dialog(self, fn):
        def wrapped():
            self.root.deiconify()
            self.root.lift()
            return fn()
        return asyncio.wrap_future(self.call(wrapped))

    def log(self, line: str, tag: str | None = None) -> None:
        print(line, flush=True)  # terminal copy for debugging
        self.call(lambda: self._append(line, tag))

    def _append(self, line: str, tag: str | None) -> None:
        self.text.configure(state="normal")
        self.text.insert("end", line + "\n", tag or ())
        self.text.see("end")
        self.text.configure(state="disabled")

    def _pump(self) -> None:
        try:
            while True:
                fn, fut = self.q.get_nowait()
                try:
                    fut.set_result(fn())
                except Exception as e:
                    fut.set_exception(e)
        except queue.Empty:
            pass
        self.root.after(50, self._pump)

    # ---- actions -----------------------------------------------------------
    def show_hf(self):
        saved = read_preference(desktop_preference())
        self.hf_label.configure(text="HF token  ·  " + saved.get("label", "Choose on next HF task"))
        self.hf_change.configure(state="normal")
        self.hf_forget.configure(state="normal" if saved else "disabled")

    def forget_hf(self):
        desktop_preference().unlink(missing_ok=True)
        self.show_hf()

    def change_hf(self):
        self.busy = True
        self.button.configure(state="disabled")
        self.hf_change.configure(state="disabled")
        self.hf_forget.configure(state="disabled")
        self.hf_label.configure(text="Loading 1Password items…")
        asyncio.run_coroutine_threadsafe(self.worker.change_hf(), self.worker.loop)

    def go(self) -> None:
        if self.button.cget("state") == "disabled":
            return
        if self.busy:
            self.worker.stop()
            return
        text = self.entry.get().strip()
        if not text:
            return
        self.entry.delete(0, "end")
        self._append("", None)
        self._append(f"> {text}", "you")
        model, effort = self.model_var.get(), self.effort_var.get()
        self._append(f"  ({MODELS[model]}, effort {effort})", "dim")
        self.busy = True
        self.button.configure(text="Stop", bg=RED)
        self.hf_change.configure(state="disabled")
        self.hf_forget.configure(state="disabled")
        self.worker.submit(text, model, effort)

    def show_usage(self, request: dict, total: dict) -> None:
        self.usage.configure(text=f"this request: {format_usage(request)}\n"
                                  f"since start:  {format_usage(total)}")

    def idle(self) -> None:
        self.busy = False
        self.button.configure(text="Go", bg=PURPLE, state="normal")
        self.show_hf()
        self.entry.focus_set()

    def quit(self) -> None:
        self.worker.stop()
        self.worker.shutdown()
        self.root.destroy()
        os._exit(0)

    def run(self) -> None:
        self.root.mainloop()


async def browser_only(profile):
    from .browser import AgentBrowser, BrowserConfig
    cfg = BrowserConfig(headless=False, lean=False, user_data_dir=profile, native_passkeys=True)
    async with AgentBrowser(cfg) as browser:
        print("Windows passkey profile open. Navigate to the site and choose 1Password. Close Chromium to exit.")
        await browser.closed.wait()


def main() -> None:
    ap = argparse.ArgumentParser(prog="agentbrowser.agent_app", description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--model", default=DEFAULT_MODEL, choices=list(MODELS))
    ap.add_argument("--effort", default="medium", choices=["low", "medium", "high", "xhigh", "max"])
    ap.add_argument("--auth", choices=["passkey", "password", "ask"],
                    default="passkey" if (Path.home() / ".config/agentbrowser/windows-python").is_file()
                    or os.name == "nt" else "password")
    ap.add_argument("--browser-only", action="store_true", help="open the passkey profile without an AI model")
    a = ap.parse_args()
    if a.auth == "ask":
        root = tk.Tk()
        root.withdraw()
        answer = messagebox.askyesnocancel("Sign-in method", "Use Windows passkeys? Choose No for password mode.", parent=root)
        root.destroy()
        if answer is None:
            return
        a.auth = "passkey" if answer else "password"
    windows_profile = None
    if a.auth == "passkey":
        from .windows_browser import configure
        windows_profile = configure()
    if a.browser_only:
        if not windows_profile:
            ap.error("--browser-only requires --auth passkey")
        asyncio.run(browser_only(windows_profile))
        return
    if not os.environ.get("OP_ACCOUNT") and not os.environ.get("OP_SERVICE_ACCOUNT_TOKEN"):
        acct = _op_account_from_config()
        if acct:
            os.environ["OP_ACCOUNT"] = acct
    app = App(a.model, a.effort, windows_profile)
    try:
        app.run()
    except KeyboardInterrupt:
        app.quit()


if __name__ == "__main__":
    main()
