"""Resolve the HF credential outside Chromium and the model conversation."""
import asyncio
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


def _load_fields(cli, ref):
    item = "HF_BROWSER"
    vault = []
    if ref:
        parts = ref.removeprefix("op://").split("/")
        if not ref.startswith("op://") or len(parts) < 3 or not all(parts[:3]):
            raise RuntimeError("HF_OP_REF must be an op://vault/item/field reference.")
        item = parts[1]
        vault = ["--vault", parts[0]]
    args = ["item", "get", item, *vault, "--fields", "type=concealed,type=string",
            "--format=json", "--reveal"]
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
        data = json.loads(result.stdout.decode("utf-8-sig"))
    except ValueError:
        raise RuntimeError("Unexpected 1Password field list.") from None
    if isinstance(data, dict) and "fields" in data:
        data = data["fields"]
    fields = data if isinstance(data, list) else [data]
    choices = []
    for field in fields:
        if not isinstance(field, dict):
            continue
        section = (field.get("section") or {}).get("label")
        label = field.get("label") or field.get("id") or "Unnamed field"
        title = " / ".join(filter(None, (item, section, label)))
        title = re.sub(r"hf_[A-Za-z0-9_-]+", "[hidden]", " ".join(title.split()))
        choices.append((title, field.get("value")))
    return choices


async def numbered_picker(labels, ask):
    lines = [f"{i}. {label}" for i, label in enumerate(labels, 1)]
    prompt = "\n".join(["Choose a Hugging Face field in 1Password", *lines,
                        "Enter a number, R to refresh, or blank to cancel. "])
    while True:
        answer = (await ask(prompt) or "").strip()
        if not answer:
            return None
        if answer.lower() == "r":
            return "refresh"
        if answer.isdecimal() and len(answer) < 8 and 1 <= int(answer) <= len(labels):
            return int(answer) - 1


async def console_picker(labels):
    from .agent import ask_console
    return await numbered_picker(labels, lambda prompt: asyncio.to_thread(ask_console, prompt))


def _cli_path():
    return Path.home() / ".config/agentbrowser/op-path"


async def hf_token(choose=console_picker):
    ref = os.getenv("HF_OP_REF")
    path = _cli_path()
    if ref or path.is_file():
        cli = path.read_text().strip() if path.is_file() else "op.exe"
        while True:
            fields = await asyncio.to_thread(_load_fields, cli, ref)
            index = await choose([title for title, _ in fields])
            if index == "refresh":
                continue
            if type(index) is not int or not 0 <= index < len(fields):
                raise RuntimeError("1Password field selection cancelled.")
            value = fields[index][1]
            if isinstance(value, str) and re.fullmatch(r"hf_[A-Za-z0-9_-]+", value.strip()):
                return value.strip()
            raise RuntimeError("The selected field must contain a standalone hf_ token.")
    token = os.getenv("HF_TOKEN")
    if not token:
        raise RuntimeError("Configure 1Password or set HF_TOKEN (see README).")
    return token


def main():
    from huggingface_hub import HfApi
    try:
        token = asyncio.run(hf_token())
    except RuntimeError as exc:
        sys.exit(str(exc))
    try:
        HfApi(endpoint="https://huggingface.co").whoami(token=token)
    except Exception:
        sys.exit("Hugging Face identity check failed. Check the token and network connection.")
    print("Hugging Face accepted the token. No inference request was made.")


if __name__ == "__main__":
    main()
