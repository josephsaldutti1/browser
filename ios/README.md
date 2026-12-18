# AgentBrowser for iPhone · experimental web extension

The phone browser owns tabs and logins. Windows, WSL, and Tailscale are not
involved at runtime. This is a Manifest V3 web extension, not an installable
native app. The desktop Chromium test uses simulated responses. Neither
iOS runtime nor Hugging Face service compatibility has been verified.

## First test without a Mac

1. In iOS Settings → General → AutoFill & Passwords, enable password and
   passkey AutoFill and select 1Password.
2. Save the extension ZIP to Files on the iPhone. Install Orion by Kagi.
   Enable Chrome extensions in Orion's settings. Use the Extensions menu
   and + to try the file installer. Choose the ZIP. Orion documents
   [experimental iOS support](https://help.kagi.com/orion/browser-extensions/ios-ipados-extensions.html).
   If the file picker rejects the ZIP or the required APIs are missing,
   the Apple packaging route below is the alternative.
3. Open https://example.com in a normal tab. Open AgentBrowser from the
   extensions menu. Choose **Check tab**. A count confirms script access
   without a model request. If this fails, stop before entering credentials.
4. Separately, sign into your site in a normal tab using iOS AutoFill and
   1Password. Check the domain and approve with Face ID if prompted.
   Close and reopen the browser to verify the site still recognizes you.
   Safari and Orion maintain separate website data. Sites can expire sessions.
5. On a non-sensitive page open AgentBrowser, enter a request, then select
   the masked HF field. Try **AutoFill → Passwords** and choose a Login item
   holding a dedicated, inference-only Hugging Face token as its password.
   AutoFill availability depends on the browser. A 1Password API Credential
   or custom field may require manually copying just the token in 1Password
   and pasting it into the extension. Clear the clipboard afterwards.
   Never enter the token in a webpage, request, or chat.
6. Start with “Summarize this page.” Keep the panel open and the browser
   in the foreground. Use **Clear** when finished.

The extension has no 1Password vault API access. It does not save a token
between panel sessions. It sends the token as an authorization header only
to the Hugging Face router. Run shares the task, page title, up to 6,000
characters of visible text, and up to 160 control labels with Hugging Face
and its inference provider. These can include personal information.
Avoid sensitive pages. The sign-in and checkout checks are best effort.

The agent supports search form submission, reviewed clicks and summaries
on the same origin for up to eight steps. Search terms may be submitted
automatically. Inspect click proposals before approving. Navigation can
close the popup or revoke access, requiring a new task. No automatic
checkout or background execution is provided.

## Safari from Windows

Apple's [Safari web extension packager](https://developer.apple.com/documentation/safariservices/packaging-and-distributing-safari-web-extensions-with-app-store-connect)
accepts a ZIP through App Store Connect with a paid Apple Developer Program
membership. Create an iOS app record, upload the web extension resources
and check Apple's compatibility report. Use TestFlight after signing and
processing. A bare ZIP cannot be installed directly in Safari.

## Reproduce the test and package

From the WSL checkout with the Python environment activated, run

```bash
python ios/test_extension.py
python ios/package.py /tmp/AgentBrowser-iPhone.zip
```
