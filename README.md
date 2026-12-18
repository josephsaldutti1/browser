# AgentBrowser

Every mode uses Chromium managed by Playwright. No separate browser install is required.

## Ubuntu 24.04 and WSL2

From PowerShell, enter Ubuntu with `wsl -d Ubuntu-24.04`. For a fresh installation,
run the following in Ubuntu.

```bash
sudo apt update
sudo apt install -y git python3-venv python3-tk
git clone https://github.com/josephsaldutti1/browser.git ~/browser
cd ~/browser
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
python -m playwright install --with-deps chromium
```

Repeat the last command after upgrading Playwright.

## Local tests

In a new Ubuntu terminal, activate the environment and run the offline checks.
They use temporary profiles and require no model key or vault.

```bash
cd ~/browser
source .venv/bin/activate
python -m unittest -v test_browser
python test_autofill.py
```

The form test should report `OK`. The fake vault should print
`secret in snapshot? False` and empty fills for the unrelated domain and denied request.

For live navigation, run `python -m agentbrowser`, enter `goto example.com`,
look for **Example Domain**, then enter `quit`. Add `--headed --no-button` for
a visible Chromium window. GUI modes need WSLg or a Linux graphical desktop.

## Agent on Linux

Configure 1Password below or set `HF_TOKEN` for the default Hugging Face model or `ANTHROPIC_API_KEY` for
Claude in your Ubuntu shell. Model calls may incur charges. To try Claude,
enter the key at the hidden prompt.

```bash
read -rsp 'Anthropic API key: ' ANTHROPIC_API_KEY
echo
export ANTHROPIC_API_KEY
python -m agentbrowser.agent --model sonnet --headless --start https://example.com "Report the page title"
```

- `python -m agentbrowser.agent_app` opens the agent window. Choose a model matching your key.
- `python -m agentbrowser.app` opens the persistent browser.
- `python -m agentbrowser.remote` runs the optional phone server on all interfaces. WSL networking may limit LAN access. Keep its link private.

Linux settings and profiles live in `~/AgentBrowser` by default. Override with
`AGENTBROWSER_HOME`. Windows profiles and desktop 1Password integrations are separate.

### Windows 1Password from WSL

Install the Windows 1Password CLI and enable **Settings → Developer → Integrate
with 1Password CLI** in the Windows desktop app. Enable Windows Hello in Security
if desired. In WSL, save the absolute path to the Windows CLI once. If
`command -v op.exe` finds nothing, use the full Linux path to the Windows
executable in its place.

```bash
mkdir -p ~/.config/agentbrowser
command -v op.exe > ~/.config/agentbrowser/op-path
```

The file holds only the executable path. Each Hugging Face task using
1Password asks you to choose a field from `HF_BROWSER`, even for one field.
The desktop app starts with no selection. Select a field and click **Use field**.
In the terminal or phone remote, enter its number. **Cancel** or a blank reply
stops the task without using a fallback. Windows controls when it asks for
desktop authentication, separately from this picker.

To add another credential, create a token at Hugging Face and save it as a
new, distinctly named concealed field on `HF_BROWSER` in 1Password. Choose
**Refresh** (or enter `R`) to reload the list. Use a standalone `hf_` token.
The CLI returns text and concealed fields to the local app in memory. Only
item, section and field names appear in the picker, including on the phone
remote. Keep secrets out of labels. Only the selected token goes to the client.

`HF_OP_FIELD` no longer preselects a field. To target another vault or item,
`HF_OP_REF` still accepts a reference like `op://Private/HF_BROWSER/credential`.
Only its vault and item determine the list. The field choice is always yours.
A standalone `HF_TOKEN` environment setup without 1Password has no field picker.

To try the picker and check the selected credential, run

```bash
python -m agentbrowser.hf_auth
```

This checks the token with Hugging Face without running inference. It does not
check provider credits or inference permissions. Run `python -m agentbrowser.agent_app`
and choose a Hugging Face model to try a task. Each new task can trigger a CLI
lookup. The desktop app controls when approval is required. The token is passed
in process memory to the Python client. This does not set a shell variable,
fill a web page or connect the separate website autofill SDK to Windows.

## Run
    python -m agentbrowser            # human REPL: goto example.com, click e1, type e3 hello
    python -m agentbrowser --jsonl    # agent mode: JSON lines on stdin/stdout
Flags: `--headed` (visible window with address bar and tabs; commands act on the tab in front),
`--full` (load images/fonts/media).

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

For Windows source runs, install the packages in a Python environment with
`python -m pip install -r requirements.txt`, then run
`python -m playwright install chromium`. The PowerShell launchers also check
for the managed browser. For a packaged build, install the matching browser
under the account running the app.

- `agentbrowser/app.py` is the desktop entry point: a window with no console, a saved profile
  (stay signed in), the 1Password button, and it quits when the window or its last tab is closed.
  Settings, profile and log are in `%USERPROFILE%\AgentBrowser\`.
  First launch asks for the 1Password account name (stored in `config.json` there).
- Icon: `python tools/make_icon.py agentbrowser.ico preview.png`.
- Build: `pyinstaller --noconfirm --windowed --onedir --name AgentBrowser --icon agentbrowser.ico --paths . --collect-all onepassword launcher.py`
  (run from a short path; deep folders break Windows path limits).
- Install: `powershell -ExecutionPolicy Bypass -File install.ps1 -Source dist\AgentBrowser`
  copies it to `%USERPROFILE%\AgentBrowser\app` and adds Desktop + Start Menu shortcuts.

## Windows source runs
    powershell -ExecutionPolicy Bypass -File .\run-dev.ps1          # or add -Fresh to wipe the dev profile
Runs `agentbrowser.app` from this folder in seconds. It uses its own settings/profile
(`%USERPROFILE%\AgentBrowser-dev`) and its own taskbar button, so it can run next to the
installed app; the log prints in the terminal; close the window or press Ctrl-C to stop.
First run creates `%USERPROFILE%\AgentBrowser\dev-venv` (a minute or two). Rebuild and
reinstall only when you want the change in the installed app.

## Windows agent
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
