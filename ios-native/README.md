# AgentBrowser for iPhone

The native SwiftUI build runs on iOS 17 or later. It uses one persistent
WebKit tab and the Hugging Face router. Windows, Tailscale and the desktop
agent are unnecessary once the app is installed. The ZIP in the older
`ios/` folder is a separate extension and cannot install this app.

## Install from Windows with TestFlight

### 1. Register the app

- [Join the Apple Developer Program](https://developer.apple.com/programs/enroll/) if needed.
  Accept any pending developer agreements. Install [TestFlight](https://apps.apple.com/app/testflight/id899247664) on the iPhone.
- In [Identifiers](https://developer.apple.com/account/resources/identifiers/list), register
  an explicit iOS App ID named AgentBrowser with bundle ID
  `com.josephsaldutti1.agentbrowser`. Standard capabilities are sufficient for
  this build. No special browser entitlement is included.
- In [App Store Connect → Apps](https://appstoreconnect.apple.com/apps), select
  **+ → New App**, choose iOS, select that bundle ID and enter an available name,
  primary language and an internal SKU such as `agentbrowser-ios-001`.
  If the display name is taken, use a unique one. If the bundle ID itself
  is unavailable, update both project.yml and the signing workflow first.

### 2. Configure signing once

The repository is public. Never put credentials in commits, chat, issues,
workflow inputs or screenshots. Use a dedicated team key. Team keys may
affect other apps on the same developer team. Review the
[upload workflow](../.github/workflows/testflight.yml) before granting it access.

1. Open [GitHub Environments](https://github.com/josephsaldutti1/browser/settings/environments)
   and create an environment named **testflight**. Restrict deployment branches
   to **main**. Use the **Environment secrets** section of this environment.
2. In App Store Connect → Users and Access → Integrations → App Store Connect API,
   request API access if needed. Create a dedicated **Team Key** with the
   App Manager role, following [Apple's API key instructions](https://developer.apple.com/help/app-store-connect/get-started/app-store-connect-api/).
   Download the .p8 file once and keep it in secure storage.
3. Save the following four values individually as environment secrets.
   Use the entire key text including BEGIN and END lines. No quotes or Base64 conversion.

| Secret name | Value |
| --- | --- |
| `APP_STORE_CONNECT_ISSUER_ID` | Team API issuer ID |
| `APP_STORE_CONNECT_KEY_IDENTIFIER` | Key ID of that team key |
| `APP_STORE_CONNECT_PRIVATE_KEY` | Full contents of the downloaded .p8 file |
| `CERTIFICATE_PRIVATE_KEY` | A separate RSA signing key generated once below |

For the fourth secret, run this once in your Ubuntu terminal. It creates the
signing key outside the repository and refuses to overwrite an existing key.

```bash
mkdir -p ~/.config/agentbrowser
(umask 077; set -C; openssl genrsa -traditional 2048 > ~/.config/agentbrowser/ios-distribution.pem)
```

Use a private local editor to transfer the PEM text directly into the GitHub
environment secret. Back up the key securely and reuse it for future builds.
Do not generate a new one for every run. Clear the clipboard after entry.
The [signing tools](https://docs.codemagic.io/yaml-code-signing/alternative-code-signing-methods/)
use this key to create or reuse an Apple distribution certificate and profile.
The app never receives these signing credentials.

### 3. Upload and install

1. Confirm the [unsigned iPhone build](https://github.com/josephsaldutti1/browser/actions/workflows/ios.yml)
   is green for the latest source changes. A simulator build is not installable on a phone.
2. Go to [TestFlight upload](https://github.com/josephsaldutti1/browser/actions/workflows/testflight.yml).
   Select **Run workflow**, choose **main**, and run it. This provisions signing
   files and uploads a signed build to App Store Connect. It does not release
   the app on the public App Store. Use a new workflow run for each new upload.
3. After Apple processes the build, open the app's TestFlight tab in App Store
   Connect. Complete any export compliance prompts accurately. Create an
   [internal group](https://developer.apple.com/help/app-store-connect/test-a-beta-version/add-internal-testers/),
   add yourself and the build, and accept the invitation in TestFlight.
4. If a build fails, share the failed step name and redacted error text only.

## First test on your phone

1. Enable 1Password in **Settings → General → AutoFill & Passwords**.
2. In AgentBrowser open Settings. Select the masked HF field and use iOS
   AutoFill → Passwords for a compatible 1Password Login. A custom API
   Credential may require copying only the token from 1Password and pasting it
   in this field. Use a dedicated inference token. Tap **Save token**.
   Keychain saves a device-only copy that the app can read when the phone is unlocked.
   Replace it manually if you rotate the token. Saving checks the format only.
3. Open example.com. Tap **Ask agent**, enter “Summarize this page” and tap
   **Run**. Confirm the data sharing prompt. Hugging Face charges may apply.
4. Sign in to Amazon directly in the browser before giving the agent a task.
   Verify the domain first. Try password AutoFill. Third-party passkeys in
   embedded views have [Apple restrictions](https://developer.apple.com/documentation/authenticationservices/supporting-passkeys/).
   Password sign-in is the expected fallback. If a site refuses this browser,
   stop there. Safari sign-ins do not transfer.
5. Close and reopen the app. It opens the last site's origin. Check whether
   the website retained its login, then try a product search. Sites control
   session expiry. The app does not automatically restore a checkout URL.

## What this build does

- Browse secure pages, search, go back and forward, reload, and clear site data.
- Ask questions and perform up to eight steps on the current origin. Review each
  proposed click and search before it runs. The app stops when backgrounded.
- Up to 6,000 characters of page text, the page title, up to 160 control labels,
  the task and previous actions go to Hugging Face and its inference provider.
  Text may include personal details. The sign-in and payment filters are best
  effort. Do not run on sensitive pages. Cookies and form field values are
  not intentionally included. The model key stays out of WebKit.
- The last 25 runs store domain, date, action count and outcome. No task text
  or model replies are saved in history. **Forget token** removes the Keychain
  copy. **Clear browsing data and history** is separate.
- No background agent, arbitrary form typing, desktop profile sync, built-in
  1Password vault browser or automated checkout is included.

## Development

Run `python ios-native/test_page.py` in the configured WSL environment to test
the page script on offline Chromium fixtures. On a Mac with Xcode 26 or later,
install XcodeGen, enter `ios-native`, run `xcodegen generate` and open
AgentBrowser.xcodeproj. GitHub runs the unsigned compiler checks separately
from the owner-triggered TestFlight upload.
