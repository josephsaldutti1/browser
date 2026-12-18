"""Resolve the HF credential outside Chromium and the model conversation."""
import json
import os
import re
from pathlib import Path
import subprocess
import sys


def _op_error(stderr, code):
    # Never forward raw CLI diagnostics to the agent log or phone remote.
    error = stderr.lower()
    if b"cannot connect" in error or b"connecting to desktop app" in error:
        return "Cannot connect to 1Password on Windows. Open and unlock the desktop app, then retry."
    if b"no accounts" in error or b"not signed in" in error:
        return "No connected 1Password account. Enable CLI integration in Windows 1Password."
    if any(word in error for word in (b"dismissed", b"denied", b"cancel", b"rejected")):
        return "1Password authorization was declined or cancelled."
    if b"multiple" in error or b"more than one" in error:
        return "Multiple 1Password matches. Specify the vault and field with HF_OP_REF."
    if any(word in error for word in (b"not found", b"isn't an item", b"not an item", b"no item", b"does not exist")):
        return "1Password could not find the requested item or field. Check the vault and HF_OP_REF."
    return f"1Password CLI failed (exit {code}). Check desktop integration and the selected field."


def _extract_token(data, label=None):
    """Recognize named API credentials and ignore unrelated plain text."""
    if isinstance(data, dict) and "fields" in data:
        data = data["fields"]
    fields = data if isinstance(data, list) else [data]
    candidates = set()
    matched = False
    for field in fields:
        if isinstance(field, str):
            field = {"value": field}
        if not isinstance(field, dict):
            continue
        name = field.get("label") or field.get("id") or ""
        if label and name and name.casefold() != label.casefold():
            continue
        key = re.sub("[^a-z0-9]", "", name.casefold())
        named = key in {"credential", "apikey", "apitoken", "token", "hftoken", "hfbrowser", "accesstoken"}
        if not (label or named) and field.get("type", "").upper() == "STRING":
            continue
        matched = True
        value = field.get("value")
        if isinstance(value, str) and re.fullmatch(r"hf_[A-Za-z0-9_-]+", value.strip()):
            candidates.add(value.strip())
    if len(candidates) == 1:
        return next(iter(candidates))
    if candidates:
        raise RuntimeError("Multiple Hugging Face tokens matched. Set HF_OP_FIELD or HF_OP_REF.")
    if not matched:
        raise RuntimeError("No matching 1Password field. Set HF_OP_FIELD to the exact field label.")
    raise RuntimeError("No matching field contains a standalone hf_ token. Check the field in 1Password.")


def _read_op(cli, ref):
    label = None if ref else os.getenv("HF_OP_FIELD")
    if label and "," in label:
        raise RuntimeError("Use HF_OP_REF for field labels containing commas.")
    selector = f"label={label}" if label else "type=concealed,type=string"
    args = (["read", ref] if ref else
            ["item", "get", "HF_BROWSER", "--fields", selector,
             "--format=json", "--reveal"])
    try:
        result = subprocess.run([cli, *args], capture_output=True, timeout=120,
                                stdin=subprocess.DEVNULL)
    except subprocess.TimeoutExpired:
        raise RuntimeError("1Password approval timed out.") from None
    except OSError:
        raise RuntimeError("Cannot launch 1Password CLI. Check the configured op.exe path.") from None
    if result.returncode:
        target = "HF_OP_REF" if ref else "HF_BROWSER"
        reason = _op_error(result.stderr, result.returncode)
        raise RuntimeError(f"1Password lookup for {target} failed. {reason}")
    try:
        raw = result.stdout.decode("utf-8-sig").strip()
        data = raw if ref else json.loads(raw)
    except ValueError:
        raise RuntimeError("Unexpected 1Password output. Set HF_OP_REF to the exact field.") from None
    return _extract_token(data, label)


def _cli_path():
    return Path.home() / ".config/agentbrowser/op-path"


def hf_token():
    ref = os.getenv("HF_OP_REF")
    path = _cli_path()
    if ref or path.is_file():
        if ref and not ref.startswith("op://"):
            raise RuntimeError("HF_OP_REF must be a 1Password secret reference.")
        cli = path.read_text().strip() if path.is_file() else "op.exe"
        return _read_op(cli, ref)
    token = os.getenv("HF_TOKEN")
    if not token:
        raise RuntimeError("Configure 1Password or set HF_TOKEN (see README).")
    return token


def main():
    from huggingface_hub import HfApi
    try:
        token = hf_token()
    except RuntimeError as exc:
        sys.exit(str(exc))
    try:
        HfApi(endpoint="https://huggingface.co").whoami(token=token)
    except Exception:
        sys.exit("Hugging Face identity check failed. Check the token and network connection.")
    print("Hugging Face accepted the token. No inference request was made.")


if __name__ == "__main__":
    main()
