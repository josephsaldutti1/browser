"""Run the Playwright driver in Windows over WSL interop's stdio pipes."""
import os
from pathlib import Path, PureWindowsPath
import subprocess
import sys


def configure():
    """Called once at desktop startup before any Playwright instance exists."""
    if sys.platform == "win32":
        return str(Path.home() / "AgentBrowser" / "passkey-profile")
    from .onepassword_fill import windows_python
    python = windows_python()
    if not python or not Path(python).is_file():
        raise RuntimeError("Configure ~/.config/agentbrowser/windows-python for Windows passkeys.")
    driver = Path(python).parent.parent / "Lib/site-packages/playwright/driver"
    if not (driver / "node.exe").is_file() or not (driver / "package/cli.js").is_file():
        raise RuntimeError("Install Playwright in the configured Windows Python environment.")
    home = subprocess.check_output(
        [python, "-I", "-X", "utf8", "-c", "from pathlib import Path; print(Path.home())"],
        text=True, timeout=15).strip()
    profile = PureWindowsPath(home) / "AgentBrowser" / "passkey-profile"
    if not profile.is_absolute() or not profile.drive.endswith(":"):
        raise RuntimeError("Windows passkeys require a local Windows profile directory.")
    os.environ["PLAYWRIGHT_NODEJS_PATH"] = str(Path(__file__).with_name("windows-driver.sh"))
    # Absolute to both Linux's path checks and the Windows driver.
    return "//?/" + profile.as_posix()
