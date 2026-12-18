"""An AI model (Hugging Face open models or Claude) drives AgentBrowser to do a task.

    python -m agentbrowser.agent "Sign in to amazon.com and open my orders"
    python -m agentbrowser.agent --headless "..."      # no browser window

Claude only ever sees page *snapshots* (text + a numbered list of clickable /
typeable elements). It never sees passwords: logins go through the `autofill`
tool, which asks YOU (in this terminal) before 1Password fills anything.
Clicks that look like buying, paying, sending or deleting also need your OK.

Credentials: 1Password or HF_TOKEN for Hugging Face models (token with "Make calls to Inference
Providers"), ANTHROPIC_API_KEY for Claude.
1Password: OP_ACCOUNT, or "op_account" in %USERPROFILE%\\AgentBrowser\\config.json.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import os
import re
import sys
from pathlib import Path

import anthropic

from .browser import AgentBrowser, BrowserConfig
from .signin import SignInBlocked, password_fallback, passkey_state

# Picker name -> model id. Ids with a "/" are Hugging Face models (Inference Providers
# router, cheapest provider that supports tools); the rest are Claude.
MODELS = {
    "deepseek-v4.1-flash": "deepseek-ai/DeepSeek-V4.1-Flash-1214",
    "glm-5.3-flash": "zai-org/GLM-5.3-Flash",
    "glm-5.3": "zai-org/GLM-5.3",
    "qwen4-35b": "Qwen/Qwen4-35B-A3B",
    "sonnet": "claude-sonnet-5-5",
    "opus": "claude-opus-5-5",
    "haiku": "claude-haiku-5-5",
}
DEFAULT_MODEL = "deepseek-v4.1-flash"
MODEL = MODELS[DEFAULT_MODEL]
# Server-side refusal fallback isn't offered for Haiku.
FALLBACK_MODELS = {"claude-opus-5-5", "claude-sonnet-5-5"}
# $ per million tokens (input, output) for Claude; HF prices come from the router.
CLAUDE_PRICES = {"claude-opus-5-5": (4.0, 20.0), "claude-sonnet-5-5": (2.0, 10.0),
                 "claude-haiku-5-5": (0.10, 0.50)}
HF_ROUTER = "https://router.huggingface.co/v1"


def is_hf(model_id: str) -> bool:
    return "/" in model_id


_hf_prices: dict = {}


def hf_price(model_id: str) -> tuple[float, float] | None:
    """Cheapest tool-capable provider's (input, output) $/M tokens, from the router's
    public model list. Matches the ':cheapest' routing we use, so it's an estimate."""
    if model_id not in _hf_prices:
        try:
            import urllib.request
            with urllib.request.urlopen(f"{HF_ROUTER}/models", timeout=10) as r:
                data = json.load(r)["data"]
            for m in data:
                ps = [p["pricing"] for p in m.get("providers", [])
                      if p.get("supports_tools") and p.get("pricing")]
                if ps:
                    best = min(ps, key=lambda q: q["input"] + q["output"])
                    _hf_prices[m["id"]] = (best["input"], best["output"])
        except Exception:
            pass
        _hf_prices.setdefault(model_id, None)
    return _hf_prices[model_id]


# Our effort levels -> each model family's reasoning_effort values.
def hf_reasoning_effort(model_id: str, effort: str) -> str | None:
    m = model_id.lower()
    if "glm" in m:
        return {"low": "low", "medium": "high", "high": "high", "xhigh": "max", "max": "max"}[effort]
    if "qwen" in m:
        return {"low": "low", "medium": "high", "high": "high", "xhigh": "xhigh", "max": "xhigh"}[effort]
    return None  # DeepSeek: leave its default

SYSTEM = """You operate a web browser for the user to complete their task.

You see each page as a snapshot: URL, title, visible text, and a numbered list of
interactive elements like [e12] button "Continue". Act on elements by their ref.
Refs change after every page update, so always use refs from the latest snapshot.

Rules:
{signin_rules}
- If you need information or a decision only the user has (which account, a code
  sent to their phone, a CAPTCHA), stop and explain the required manual step.
- Don't buy, pay, send messages, post, or delete anything unless the task says
  to. The user is asked to confirm such clicks anyway.
- When the task is done, or can't be done, stop calling tools and reply with a
  short summary of what you did and where things stand."""


PASSWORD_RULES = """- To sign in, use the `autofill` tool on the login page. Never type a password,
  one-time code or card number yourself, and never ask the user for one in chat.
  Many sites ask for the username first, then the password on the next page:
  autofill, continue, then autofill again.
- If a page offers several ways forward (e.g. "sign in with a passkey" vs
  "password"), pick the one that fits the task; prefer password sign-in, since
  autofill can fill passwords but not passkeys. Never select a passkey on Amazon.
  If the browser cancelled a passkey request, choose "Use your password" or
  "Try another way", then use autofill. If no alternative exists, stop and explain.
"""
PASSKEY_RULES = """- Prefer Sign in with a passkey. Windows and 1Password handle authentication.
  If the site asks for email first, use autofill for the username and continue.
  Wait for the native prompt to finish. Never click behind it or retry a failed passkey.
  If unavailable, use the site's password option with approved 1Password autofill.
  Never type or request passwords, codes, card numbers or PINs. Never create, delete
  or change passkeys unless explicitly requested. Stop if sign-in requires other verification."""


def _tool(name, description, props=None, required=()):
    return {
        "name": name,
        "description": description,
        "strict": True,
        "input_schema": {
            "type": "object",
            "properties": props or {},
            "required": list(required),
            "additionalProperties": False,
        },
    }


TOOLS = [
    _tool("goto", "Open a URL in the current tab.",
          {"url": {"type": "string"}}, ["url"]),
    _tool("snapshot", "Re-read the current page (e.g. after waiting for it to load)."),
    _tool("click", "Click an element by its ref from the latest snapshot.",
          {"ref": {"type": "string"}}, ["ref"]),
    _tool("type", "Type text into a field (search boxes, names, addresses). "
                  "Not for passwords or codes: use autofill for logins.",
          {"ref": {"type": "string"}, "text": {"type": "string"},
           "submit": {"type": "boolean", "description": "Press Enter after typing."}},
          ["ref", "text", "submit"]),
    _tool("select", "Choose an option in a dropdown.",
          {"ref": {"type": "string"}, "value": {"type": "string"}}, ["ref", "value"]),
    _tool("press", "Press a key, e.g. Enter, Escape, Tab, PageDown.",
          {"key": {"type": "string"}}, ["key"]),
    _tool("back", "Go back one page."),
    _tool("autofill", "Fill the login form on the current page from the user's "
                      "1Password (username, password and/or one-time code). The user "
                      "approves first. You only learn which fields were filled.",
          {"item_title": {"type": "string", "description":
                          "Which 1Password login to use, only if a previous autofill "
                          "listed several candidates; otherwise empty string."}},
          ["item_title"]),
    _tool("ask_user", "Ask the user a question and wait for their answer.",
          {"question": {"type": "string"}}, ["question"]),
]

# Clicks on elements whose label matches this need the user's confirmation.
RISKY = re.compile(r"\b(buy|purchase|place (your )?order|pay|checkout|check out|"
                   r"subscribe|delete|remove|send|post|publish|transfer|confirm)\b", re.I)


def render(snap: dict, max_text: int = 3000, max_elements: int = 150) -> str:
    lines = [f"URL: {snap['url']}", f"Title: {snap['title']}", "",
             "Text:", snap["text"][:max_text], "", "Elements:"]
    for e in snap["elements"][:max_elements]:
        kind = e["tag"] + (f"[{e['type']}]" if e["type"] else "")
        extra = f" -> {e['href'][:80]}" if e.get("href") else ""
        lines.append(f"[{e['ref']}] {kind} \"{e['label']}\"{extra}")
    if len(snap["elements"]) > max_elements:
        lines.append(f"... {len(snap['elements']) - max_elements} more elements not shown")
    return "\n".join(lines)


def ask_console(prompt: str) -> str:
    """Read from the real console, so prompts work even if stdin is redirected."""
    try:
        with open("CONIN$" if sys.platform == "win32" else "/dev/tty") as tty, \
             open("CONOUT$" if sys.platform == "win32" else "/dev/tty", "w") as out:
            out.write(prompt)
            out.flush()
            return tty.readline().strip()
    except OSError:
        return ""


class BrowserAgent:
    def __init__(self, browser: AgentBrowser, client, effort: str = "high",
                 max_steps: int = 40, log=print, model: str = MODEL,
                 ask=None, approve=None, on_usage=None, pick_item=None, hf_preference=None):
        """ask: async (prompt) -> answer str.  approve: async (item, url, fields) -> bool,
        for 1Password fills. Both default to prompts in this terminal.
        on_usage(input_tokens, output_tokens, cost_usd_or_None) after every model call."""
        self.model = MODELS.get(model, model)   # accepts a picker name or a model id
        self.on_usage = on_usage or (lambda *a: None)
        self.usage = {"input": 0, "output": 0, "cost": 0.0, "calls": 0}
        self.ask = ask or (lambda prompt: asyncio.to_thread(ask_console, prompt))
        self.approve = approve
        self.b = browser
        self.client = client
        self.effort = effort
        self.max_steps = max_steps
        self.log = log
        self.last_snapshot: dict | None = None
        self._op = None
        self.pick_item = pick_item
        self.hf_preference = hf_preference
        self.native_passkeys = bool(browser and browser.config.native_passkeys)
        self.system = SYSTEM.replace("{signin_rules}", PASSKEY_RULES if self.native_passkeys else PASSWORD_RULES)
        self._fallbacks = 0
        self._unchanged = 0
        self._skip_batch = False

    # ---- tools -------------------------------------------------------------
    async def _autofill(self, item_title: str):
        if self._op is None:
            from .onepassword_fill import OnePasswordAutofill
            self._op = await OnePasswordAutofill.connect()
        return await self._op.autofill(self.b, item_title or None, approve=self.approve)

    def _element(self, ref: str) -> dict | None:
        for e in (self.last_snapshot or {}).get("elements", []):
            if e["ref"] == ref:
                return e
        return None

    async def _fallback_result(self):
        self._skip_batch = True
        self._unchanged = 0
        self._fallbacks += 1
        if self._fallbacks > 2:
            raise SignInBlocked("Amazon repeatedly requested a passkey. Password sign-in did not complete.")
        self.log("Cancelled Amazon passkey request. Checking for password sign-in.")
        await asyncio.sleep(0.3)
        self.last_snapshot = await self.b.snapshot()
        return ("Passkey request cancelled. Use password sign-in or Try another way. "
                "Do not retry passkeys. Stop if no password option exists.\n" + render(self.last_snapshot), False)

    async def _native_result(self):
        state = await passkey_state(self.b.page)
        if not state:
            return None
        self._skip_batch = True
        self._unchanged = 0
        if state == "pending":
            self.log("Waiting for Windows passkey approval. Choose 1Password.")
            try:
                async with asyncio.timeout(180):
                    while state == "pending":
                        await asyncio.sleep(0.25)
                        state = await passkey_state(self.b.page)
            except TimeoutError:
                raise SignInBlocked("Windows passkey prompt is still open. No further actions sent.") from None
        if state == "unavailable":
            self._fallbacks += 1
            if self._fallbacks > 1:
                raise SignInBlocked("Windows passkey unavailable. Sign-in stopped.")
            note = "Passkey cancelled or unavailable. Do not retry. Use password sign-in with approval if offered."
        else:
            note = "Passkey interaction ended. Verify sign-in from the refreshed page before continuing."
        self.log(note)
        await asyncio.sleep(0.5)
        self.last_snapshot = await self.b.snapshot()
        return note + "\n" + render(self.last_snapshot), False

    async def _check_signin(self):
        if self.native_passkeys:
            return await self._native_result()
        if await password_fallback(self.b.page):
            return await self._fallback_result()
        return None

    async def run_tool(self, name: str, args: dict) -> tuple[str, bool]:
        if self._skip_batch:
            return "Skipped stale action. Plan from the refreshed snapshot.", True
        if update := await self._check_signin():
            return update
        before = self.last_snapshot
        try:
            result = await self._perform_tool(name, args)
        except Exception:
            if update := await self._check_signin():
                return update
            raise
        if update := await self._check_signin():
            return update
        after = self.last_snapshot
        if before != after:
            self._unchanged = 0
        elif before and name in ("click", "press") and not result[1]:
            context = before["url"].split("?")[0] + " " + before["title"]
            if re.search(r"sign[ -]?in|log[ -]?in|passkey|password|/ap/", context, re.I):
                self._unchanged += 1
                if self._unchanged >= 2:
                    raise SignInBlocked("Sign-in did not advance after two actions. A browser prompt may be blocking it.")
        return result

    async def _perform_tool(self, name: str, args: dict) -> tuple[str, bool]:
        """Returns (text for Claude, is_error)."""
        b = self.b
        if name == "goto":
            snap = await b.goto(args["url"])
        elif name == "snapshot":
            snap = await b.snapshot()
        elif name == "click":
            el = self._element(args["ref"])
            if el is None:
                return "No such ref in the latest snapshot; take a new snapshot.", True
            if self._fallbacks and re.search(r"^(?:use (?:a |your )?passkey|sign in with (?:a |your )?passkey)$",
                                             (el["label"] or "").strip(), re.I):
                return "Passkey cancelled. Choose password sign-in or stop.", True
            if RISKY.search(el["label"] or ""):
                ok = (await self.ask(f"\n[agent] The agent wants to click \"{el['label']}\" on "
                                     f"{b.page.url}. Allow? [y/N] ")).lower() in ("y", "yes")
                if not ok:
                    return "The user declined this click.", True
            snap = await b.click(args["ref"])
        elif name == "type":
            el = self._element(args["ref"])
            if el and el["type"] == "password":
                return "Refused: never type into password fields. Use autofill.", True
            snap = await b.type(args["ref"], args["text"], args.get("submit", False))
        elif name == "select":
            snap = await b.select(args["ref"], args["value"])
        elif name == "press":
            snap = await b.press(args["key"])
        elif name == "back":
            snap = await b.back()
        elif name == "autofill":
            result = await self._autofill(args.get("item_title", ""))
            snap = await b.snapshot()
            self.last_snapshot = snap
            return f"Autofill result: {json.dumps(result)}\n\n{render(snap)}", False
        elif name == "ask_user":
            answer = await self.ask(f"\n[agent asks] {args['question']}\n> ")
            return f"User answered: {answer or '(no answer)'}", False
        else:
            return f"Unknown tool {name}", True
        self.last_snapshot = snap
        return render(snap), False

    # ---- usage -------------------------------------------------------------
    def _count(self, inp: int, out: int, cost: float | None) -> None:
        u = self.usage
        u["input"] += inp
        u["output"] += out
        u["calls"] += 1
        if cost is None:
            u["cost"] = None
        elif u["cost"] is not None:
            u["cost"] += cost
        self.on_usage(inp, out, cost)

    # ---- loop --------------------------------------------------------------
    async def run(self, task: str) -> str:
        try:
            return await self._run_task(task)
        except SignInBlocked as exc:
            return f"Stopped: {exc}"

    async def _run_task(self, task: str) -> str:
        if is_hf(self.model):
            return await self._run_hf(task)
        if self.client is None:
            self.client = anthropic.Anthropic()
        messages = [{"role": "user", "content": task}]
        for step in range(1, self.max_steps + 1):
            self._skip_batch = False
            response = await asyncio.to_thread(
                self.client.beta.messages.create,
                model=self.model,
                max_tokens=16000,
                system=self.system,
                tools=TOOLS,
                messages=messages,
                output_config={"effort": self.effort},
                cache_control={"type": "ephemeral"},   # re-use the growing history
                **({"betas": ["server-side-fallback-2026-07-01"],
                    "fallbacks": "default"}            # retry on another model if declined
                   if self.model in FALLBACK_MODELS else {}),
            )
            u = getattr(response, "usage", None)
            if u is not None:
                cached = getattr(u, "cache_read_input_tokens", 0) or 0
                written = getattr(u, "cache_creation_input_tokens", 0) or 0
                fresh, out = u.input_tokens or 0, u.output_tokens or 0
                pin, pout = CLAUDE_PRICES.get(self.model, (0, 0))
                cost = ((fresh + 1.25 * written + 0.1 * cached) * pin + out * pout) / 1e6
                self._count(fresh + written + cached, out, cost)
            # Keep every block (incl. thinking) so the next request stays valid.
            messages.append({"role": "assistant", "content": response.content})
            for block in response.content:
                if block.type == "text" and block.text.strip():
                    self.log(f"\n[claude] {block.text.strip()}")

            if response.stop_reason == "refusal":
                return "Claude declined to continue this task."
            if response.stop_reason == "max_tokens":
                return "Stopped: the response hit the token limit."
            tool_uses = [b for b in response.content if b.type == "tool_use"]
            if response.stop_reason != "tool_use" or not tool_uses:
                return next((b.text for b in response.content if b.type == "text"), "Done.")

            results = []
            for tu in tool_uses:
                shown = {k: v for k, v in tu.input.items() if k != "text"} if tu.name == "type" else tu.input
                self.log(f"  [{step}] {tu.name} {json.dumps(shown) if shown else ''}")
                try:
                    text, is_error = await self.run_tool(tu.name, tu.input)
                except SignInBlocked:
                    raise
                except Exception as ex:
                    text, is_error = f"Error: {ex}", True
                if is_error:
                    self.log(f"      ! {text[:200]}")
                results.append({"type": "tool_result", "tool_use_id": tu.id,
                                "content": text, "is_error": is_error})
            messages.append({"role": "user", "content": results})
        return f"Stopped after {self.max_steps} steps without finishing."

    # ---- Hugging Face (OpenAI-style chat completions with tools) -------------
    async def _hf_client(self):
        from huggingface_hub import InferenceClient
        from .hf_auth import console_picker, hf_token
        token = await hf_token(self.pick_item or console_picker, preference=self.hf_preference)
        return InferenceClient(api_key=token)

    @staticmethod
    def _trim(messages: list) -> None:
        """Old page snapshots are the bulk of the tokens and no longer useful:
        keep the last two snapshots whole, shorten earlier ones to one line."""
        snaps = [m for m in messages if m["role"] == "tool" and "\nElements:" in m["content"]]
        for m in snaps[:-2]:
            m["content"] = m["content"].split("\n", 1)[0] + "  (older page snapshot removed)"

    async def _run_hf(self, task: str) -> str:
        client = await self._hf_client()
        tools = [{"type": "function", "function": {"name": t["name"], "description": t["description"],
                                                   "parameters": t["input_schema"]}} for t in TOOLS]
        messages = [{"role": "system", "content": self.system}, {"role": "user", "content": task}]
        effort = hf_reasoning_effort(self.model, self.effort)
        extra = {"reasoning_effort": effort} if effort else {}
        price = await asyncio.to_thread(hf_price, self.model)
        name = self.model.split("/")[-1]
        for step in range(1, self.max_steps + 1):
            self._skip_batch = False
            self._trim(messages)
            while True:
                try:
                    resp = await asyncio.to_thread(
                        client.chat.completions.create,
                        model=f"{self.model}:cheapest", messages=messages, tools=tools,
                        tool_choice="auto", max_tokens=16000, extra_body=extra or None)
                    break
                except Exception as e:
                    if extra and "reasoning" in str(e).lower():
                        extra = {}   # this provider doesn't take reasoning_effort
                        continue
                    raise
            u = getattr(resp, "usage", None)
            if u is not None:
                inp, out = u.prompt_tokens or 0, u.completion_tokens or 0
                self._count(inp, out, (inp * price[0] + out * price[1]) / 1e6 if price else None)
            choice = resp.choices[0]
            msg = choice.message
            text = (msg.content or "").strip()
            calls = msg.tool_calls or []
            if text:
                self.log(f"\n[ai] {text}")
            messages.append({"role": "assistant", "content": msg.content or "",
                             **({"tool_calls": [{"id": c.id, "type": "function",
                                                 "function": {"name": c.function.name,
                                                              "arguments": c.function.arguments or "{}"}}
                                                for c in calls]} if calls else {})})
            if not calls:
                if choice.finish_reason == "length":
                    return "Stopped: the response hit the token limit."
                return text or "Done."
            for c in calls:
                try:
                    args = c.function.arguments
                    args = json.loads(args) if isinstance(args, str) and args.strip() else (args or {})
                    if not isinstance(args, dict):
                        raise ValueError("arguments must be a JSON object")
                except ValueError as ex:
                    text, is_error = f"Error: invalid tool arguments ({ex}). Send valid JSON.", True
                    args = None
                if args is not None:
                    shown = {k: v for k, v in args.items() if k != "text"} if c.function.name == "type" else args
                    self.log(f"  [{step}] {c.function.name} {json.dumps(shown) if shown else ''}")
                    try:
                        text, is_error = await self.run_tool(c.function.name, args)
                    except SignInBlocked:
                        raise
                    except Exception as ex:
                        text, is_error = f"Error: {type(ex).__name__}: {ex}", True
                if is_error:
                    self.log(f"      ! {text[:200]}")
                messages.append({"role": "tool", "tool_call_id": c.id,
                                 "content": ("ERROR: " if is_error else "") + text})
        return f"Stopped after {self.max_steps} steps without finishing ({name})."


def _k(n: int) -> str:
    return f"{n / 1000:.1f}k" if n >= 1000 else str(n)


def format_usage(u: dict) -> str:
    cost = "cost unknown" if u.get("cost") is None else f"~${u['cost']:.4f}"
    return f"{_k(u['input'])} in / {_k(u['output'])} out tokens, {u['calls']} calls, {cost}"


def _op_account_from_config() -> str:
    cfg = Path(os.environ.get("AGENTBROWSER_HOME", Path.home() / "AgentBrowser")) / "config.json"
    try:
        return json.loads(cfg.read_text(encoding="utf-8-sig")).get("op_account", "")
    except (OSError, ValueError):
        return ""


async def main_async(a) -> None:
    if not os.environ.get("OP_ACCOUNT") and not os.environ.get("OP_SERVICE_ACCOUNT_TOKEN"):
        acct = _op_account_from_config()
        if acct:
            os.environ["OP_ACCOUNT"] = acct
    cfg = BrowserConfig(headless=a.headless, lean=a.headless, watch_signin=True,
                        user_data_dir=a.profile or None)
    async with AgentBrowser(cfg) as b:
        if a.start:
            await b.goto(a.start)
        model = MODELS[a.model]
        agent = BrowserAgent(b, None, effort=a.effort, max_steps=a.max_steps, model=model)
        print(f"Task: {a.task}\n(Model: {model}, effort {a.effort}; "
              f"{'no window' if a.headless else 'browser window open'})")
        result = await agent.run(a.task)
        print(f"\n=== Result ===\n{result}")
        print(format_usage(agent.usage))
        if not a.headless:
            ask_console("\nPress Enter to close the browser... ")


def main() -> None:
    ap = argparse.ArgumentParser(prog="agentbrowser.agent", description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("task", help="what the agent should do, in plain words")
    ap.add_argument("--headless", action="store_true", help="don't open a browser window")
    ap.add_argument("--start", help="URL to open before Claude starts")
    ap.add_argument("--profile", help="folder for a saved browser profile (stay signed in)")
    ap.add_argument("--model", default=DEFAULT_MODEL, choices=list(MODELS))
    ap.add_argument("--effort", default="high", choices=["low", "medium", "high", "xhigh", "max"])
    ap.add_argument("--max-steps", type=int, default=40)
    a = ap.parse_args()
    try:
        asyncio.run(main_async(a))
    except anthropic.AuthenticationError:
        sys.exit("Claude API: the key or sign-in was rejected. Check ANTHROPIC_API_KEY (see README).")
    except anthropic.PermissionDeniedError as e:
        sys.exit(f"Claude API: permission denied: {e.message}")
    except anthropic.BadRequestError as e:
        sys.exit(f"Claude API: {e.message}")   # e.g. "credit balance is too low"
    except anthropic.RateLimitError:
        sys.exit("Claude API: rate limited even after retries. Try again in a minute.")
    except anthropic.APIStatusError as e:
        sys.exit(f"Claude API error {e.status_code}: {e.message}")
    except anthropic.APIConnectionError:
        sys.exit("Claude API: network error.")
    except TypeError as e:
        if "authentication" in str(e).lower() or "api_key" in str(e).lower():
            sys.exit("Claude API: no credentials. Set ANTHROPIC_API_KEY (see README).")
        raise
    except KeyboardInterrupt:
        print("\nStopped.")


if __name__ == "__main__":
    main()
