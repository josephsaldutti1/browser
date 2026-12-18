# AgentBrowser

**Native iPhone app** · [Source and Windows-to-TestFlight guide](ios-native/README.md) · [Unsigned build status](https://github.com/josephsaldutti1/browser/actions/workflows/ios.yml)

The native SwiftUI app uses a persistent WebKit tab and a device-only Keychain entry.
It is a separate installation from the desktop browser, phone remote and extension.

Desktop modes use Chromium managed by Playwright. For an experimental agent
running in the active browser tab on iPhone, see [iOS extension setup](ios/README.md).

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
`AGENTBROWSER_HOME`. Linux and Windows browser profiles are separate.

### Windows passkeys from the WSL desktop agent

The Python agent and GUI run in Ubuntu. In passkey mode Playwright launches
its Windows driver over private standard input and output and keeps Windows
Chromium visible. Windows offers its registered passkey providers. Select
1Password when prompted. The app cannot force a particular provider.

1. Enable [1Password for Windows passkeys](https://support.1password.com/save-use-passkeys-windows/).
   Turn on **Show passkey suggestions** in 1Password and enable 1Password
   under Windows **Accounts → Passkeys → Advanced options**.
2. Use the Windows virtual environment configured below in
   `~/.config/agentbrowser/windows-python`. Install Playwright in that environment
   with the same major and minor version as Ubuntu. From Windows PowerShell,
   use the following commands for Playwright 1.66.

   ```powershell
   $py = "$env:USERPROFILE\AgentBrowser\dev-venv\Scripts\python.exe"
   & $py -m pip install "playwright==1.66.*" onepassword-sdk
   & $py -m playwright install chromium --no-shell
   ```

3. In Ubuntu, run `python -m agentbrowser.agent_app --auth passkey --browser-only`.
   Navigate to the site, then register or use a passkey via 1Password. This
   test uses no AI model. Keep your previous sign-in method until you have
   confirmed your new passkey works.
4. Close the test window and run `python -m agentbrowser.agent_app`. With the
   Windows Python path configured, passkey mode is the desktop default.
   Use `--auth ask` to choose at startup, or `--auth password` for the original
   WSL browser. The default phone remote and headless agent keep their original mode.

The test and desktop agent share a dedicated Windows profile at
`%USERPROFILE%\AgentBrowser\passkey-profile`. Only one can use it at a time.
The old Linux profile remains separate. During an interactive WebAuthn
request the agent waits up to three minutes and discards queued page actions.
Windows and the provider handle credential creation, signing and confirmation.
The agent sees request status and checks the resulting page. If a request
fails it can try the site's password option through approved 1Password autofill.
Windows may require provider selection, a PIN or biometric authentication.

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

The file holds only the executable path. The desktop app remembers your
first valid 1Password selection across sessions. Use **Change** next to
**HF token** to choose a different item. **Forget** clears the preference
and prompts again on the next Hugging Face task. Neither action edits the vault.

The local file `~/.config/agentbrowser/hf-item.json` stores the display label
and item and vault IDs. Each task reads the current token from 1Password.
If you move or delete the item, use **Change** to select it again.
The CLI and phone remote still ask independently for each task. In the
terminal, type `/random` to filter and enter a number. On the phone, enter
the exact item title.

Store one Hugging Face token per item in a text or concealed field.
The field label can be anything. The app lists item metadata, then reads
fields only for the selected item. It automatically uses the single distinct
standalone `hf_` token. If none or several are found, the task stops.
Cancel before selection to skip the read. Windows controls desktop approval
separately.

To add a token, save a new item in 1Password and click **Refresh** (terminal
`R`, phone `/refresh`). Previous `HF_OP_FIELD` and `HF_OP_REF` settings no longer
limit the list or preselect a credential. A standalone `HF_TOKEN` setup
without 1Password has no item picker.

To check the selected credential, run

```bash
python -m agentbrowser.hf_auth
```

This checks the token with Hugging Face without running inference. It does not
check provider credits or inference permissions. Run `python -m agentbrowser.agent_app`
and choose a Hugging Face model to try a task. Each new task can trigger a CLI
lookup. The desktop app controls when approval is required. The token is passed
in process memory to the Python client. This does not set a shell variable
or fill a web page. Website login uses the separate SDK setup below.

## Run
    python -m agentbrowser            # human REPL: goto example.com, click e1, type e3 hello
    python -m agentbrowser --jsonl    # agent mode: JSON lines on stdin/stdout
Flags: `--headed` (visible window with address bar and tabs; commands act on the tab in front),
`--full` (load images/fonts/media).

Agent protocol: `{"id":1,"cmd":"goto","args":{"url":"example.com"}}`.
Each response is a snapshot: url, title, page text, and interactive elements with refs (e1, e2, ...).
Commands: goto back forward snapshot click type select press screenshot tabs new_tab switch_tab evaluate autofill.

## 1Password autofill

The desktop agent and headed browser include a blue **1Password** button
on login pages. The agent can also request a fill through its autofill tool.
The SDK matches Login items by website and respects Never and Exact Domain.
The page must use HTTPS on port 443 with a same-origin form. If a site asks
for an email and password on separate screens, approve each step separately.
The tool returns the item title and filled field names, without their values.

### Amazon password sign-in

Only password-mode agent sessions on the US Amazon sign-in pages at `amazon.com/ap/` and
`www.amazon.com/ap/` automatically cancel interactive passkey sign-in
requests before Chromium opens the chooser. The agent refreshes its view,
discards pending actions from that batch and looks for password sign-in.
It stops after repeated passkey requests or two clicks or key presses on
an unchanged sign-in screen. A required passkey or human verification can
still prevent completion. The standalone browser, passkey registration and
conditional autofill suggestions keep their usual behavior.

Run `python -m unittest -v test_signin` for offline Chromium tests with
simulated sign-in pages.

### WSL using the Windows desktop app

Enable **Settings → Developer → Integrate with other apps** in 1Password
on Windows. The Windows Python environment must have `onepassword-sdk`
installed. The helper reads the account name from `op_account` in
`%USERPROFILE%\AgentBrowser\config.json`. Set the path to that Python
interpreter in Ubuntu once, adjusting the example to your installation.

```bash
mkdir -p ~/.config/agentbrowser
printf '%s\n' '/mnt/c/Users/YOUR_NAME/AgentBrowser/dev-venv/Scripts/python.exe' > ~/.config/agentbrowser/windows-python
```

Windows may request SDK authorization. A separate Windows dialog asks you
to approve the login item, site and requested fields before the SDK reads
the login. This also applies to button clicks and phone requests. Approval
requires someone at the Windows desktop. Approved values pass to the local
WSL app in memory for filling. The app does not submit the form as part of
autofill. When testing, use a matching website on the saved Login item.
For example, use `https://www.amazon.com` for the US Amazon sign-in page.

### Other configurations

Native desktop SDK setups use `OP_ACCOUNT`. An explicit
`OP_SERVICE_ACCOUNT_TOKEN` selects the service account instead of the Windows
bridge. The CLI browser accepts `--headed --no-button` to hide the button.

`python test_autofill.py` runs offline with a fake vault. Use
`python -m unittest -v test_windows_autofill` to test the button and tool
with simulated forms and approvals on a graphical desktop.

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

### iPhone remote with Windows passkeys

The Windows PC hosts the browser. Close the desktop agent and browser-only
test first because they share the passkey profile. Install Tailscale on both
devices, sign into the same private network, then run this in Windows PowerShell.

```powershell
tailscale serve 8765
```

Keep Serve running. Enable HTTPS if prompted. Use the exact HTTPS origin
from the [Serve output](https://tailscale.com/docs/reference/tailscale-cli/serve)
in Ubuntu, replacing the example below. Do not use Funnel.

```bash
cd ~/browser
source .venv/bin/activate
python -m agentbrowser.remote --iphone https://pc.example.ts.net
```

Scan the terminal QR code with the iPhone Camera and open Safari. Keep the
link private. It grants control of the agent until this server stops.
This mode binds only to loopback and uses a fresh access key per launch.
Enter the 1Password item title (e.g. `HF_BROWSER`) when prompted for an HF
item. Windows may still prompt separately for CLI or password authorization.

Enable 1Password in iPhone Settings → General → AutoFill & Passwords.
For a site sign-in using an iPhone passkey, turn on Bluetooth on both devices
and stay near the PC. Choose the phone option in Windows, scan the Windows
passkey QR code and approve in 1Password. Return to Safari. A fresh site
sign-in may require another scan. Stop both terminals with Ctrl+C when done.

### Legacy LAN remote (password mode, plain HTTP)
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
