# agentbrowser

A headless Chromium browser for agents, with optional 1Password autofill.

## Setup
    python -m venv C:\venvs\agentbrowser        # keep the venv on a short path
    C:\venvs\agentbrowser\Scripts\pip install -r requirements.txt
    # optional, to use Playwright's own Chromium instead of installed Chrome:
    C:\venvs\agentbrowser\Scripts\playwright install chromium

## Run
    python -m agentbrowser            # human REPL: goto example.com, click e1, type e3 hello
    python -m agentbrowser --jsonl    # agent mode: JSON lines on stdin/stdout
Flags: `--headed` (visible window with address bar and tabs; commands act on the tab in front),
`--channel chrome|msedge|bundled`, `--full` (load images/fonts/media).

Agent protocol: `{"id":1,"cmd":"goto","args":{"url":"example.com"}}`.
Each response is a snapshot: url, title, page text, and interactive elements with refs (e1, e2, ...).
Commands: goto back forward snapshot click type select press screenshot tabs new_tab switch_tab evaluate autofill.

## 1Password autofill
`autofill` finds the login form, matches a Login item by its website (respecting 1Password's
"Never" / "Exact domain" settings), asks *you* on the console to approve, fills the fields
directly in Chromium, and returns only the names of the fields it filled. The agent never sees a value.
It works only on HTTPS pages.

Auth (official `onepassword-sdk`):
- `OP_ACCOUNT=<account name>`: the 1Password desktop app prompts you to authorize. Turn on
  Settings > Developer > "Integrate with other apps".
- `OP_SERVICE_ACCOUNT_TOKEN=...`: a service account limited to the vaults you choose
  (for unattended runs; use a dedicated "Agent" vault).

In `--headed` mode a blue "🔑 1Password" button appears at the bottom right of any page with
a login form. Clicking it fills the form; your click is the approval. If several logins match,
it lists them to pick from. Page scripts can't press it (closed shadow root, trusted clicks only,
secret per-session token). Turn it off with `--no-button`.

`test_autofill.py` runs the whole flow offline with a fake vault.

## Windows app
- `agentbrowser/app.py` is the desktop entry point: a window with no console, a saved profile
  (stay signed in), the 1Password button, and it quits when the window or its last tab is closed.
  Settings, profile and log are in `%USERPROFILE%\AgentBrowser\`.
  First launch asks for the 1Password account name (stored in `config.json` there).
- Icon: `python tools/make_icon.py agentbrowser.ico preview.png`.
- Build: `pyinstaller --noconfirm --windowed --onedir --name AgentBrowser --icon agentbrowser.ico --paths . --collect-all onepassword launcher.py`
  (run from a short path; deep folders break Windows path limits).
- Install: `powershell -ExecutionPolicy Bypass -File install.ps1 -Source dist\AgentBrowser`
  copies it to `%USERPROFILE%\AgentBrowser\app` and adds Desktop + Start Menu shortcuts.

## Testing changes from source (no rebuild)
    powershell -ExecutionPolicy Bypass -File .\run-dev.ps1          # or add -Fresh to wipe the dev profile
Runs `agentbrowser.app` from this folder in seconds. It uses its own settings/profile
(`%USERPROFILE%\AgentBrowser-dev`) and its own taskbar button, so it can run next to the
installed app; the log prints in the terminal; close the window or press Ctrl-C to stop.
First run creates `%USERPROFILE%\AgentBrowser\dev-venv` (a minute or two). Rebuild and
reinstall only when you want the change in the installed app.

## Claude agent
    powershell -ExecutionPolicy Bypass -File .\run-agent.ps1 "Sign in to amazon.com and open my orders"
    ... -Headless          # no browser window
    ... -Start <url>       # open a page first
`agentbrowser/agent.py` runs Claude (claude-opus-5-5, effort high, server-side refusal
fallback on) in a loop over browser tools: goto, snapshot, click, type, select, press,
back, autofill, ask_user. Claude sees text snapshots only; passwords go through
`autofill` (you approve in the terminal; 1Password may ask too) and never reach Claude.
Typing into password fields is refused; clicks like buy/pay/send/delete ask you first.
Credentials: set `ANTHROPIC_API_KEY` (create a key at https://platform.claude.com/keys/api-keys).

### Agent app (one text box)
    powershell -ExecutionPolicy Bypass -File .\run-agent.ps1
Opens a window with a request box, model/effort pickers and a live action log.
The browser works off-screen and pops up on the resulting page when Claude is done.
1Password fills, risky clicks and Claude's questions appear as dialogs in the app.
Sign-ins persist in %USERPROFILE%\AgentBrowser\agent-profile. Requests reuse the same browser.

### Phone remote (iPhone home-screen web app)
    powershell -ExecutionPolicy Bypass -File .\run-agent.ps1 -Remote
Runs a small web server on this PC (port 8765) and prints a QR code + link with a
secret key. Open it on the iPhone (same Wi-Fi), then Safari -> Share -> Add to Home Screen.
The agent and browser stay on the PC; the phone sends requests, shows the live log,
answers approvals and shows a screenshot of the final page.
Delete %USERPROFILE%\AgentBrowser\remote.json to make a new key (old links stop working).
Uses the same browser profile as the desktop agent app, so run one or the other.

### Models (Hugging Face or Claude)
The model picker offers Hugging Face open models (default: deepseek-v4.1-flash; also
glm-5.3-flash, glm-5.3, qwen4-35b) through Inference Providers, routed to the cheapest
provider that supports tool calling, plus Claude (sonnet, opus, haiku).
Hugging Face: create a fine-grained token with "Make calls to Inference Providers" at
https://huggingface.co/settings/tokens and save it as the user environment variable HF_TOKEN.
Free accounts need purchased credits; PRO includes $2/month. Token counts and an
estimated cost (cheapest-provider prices from the router) show under the log.
