#!/bin/sh
# Playwright passes its Linux cli.js as argv[1]. Use the matching Windows
# runtime and driver together, retaining the private stdin/stdout transport.
set -eu
python=$(cat "$HOME/.config/agentbrowser/windows-python")
driver="$(dirname "$(dirname "$python")")/Lib/site-packages/playwright/driver"
shift
exec "$driver/node.exe" "$(wslpath -w "$driver/package/cli.js")" "$@"
