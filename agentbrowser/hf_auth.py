"""Resolve the HF credential outside Chromium and the model conversation."""
import asyncio
import json
import os
import re
from pathlib import Path
import subprocess
import sys
from tempfile import NamedTemporaryFile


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
        return "Multiple 1Password matches. Refresh and select the item again."
    if any(word in error for word in (b"not found", b"isn't an item", b"not an item", b"no item", b"does not exist")):
        return "1Password could not find the requested item or field. Refresh the item list."
    return f"1Password CLI failed (exit {code}). Check desktop integration and the selected field."


def _op_json(cli, *args):
    try:
        result = subprocess.run([cli, *args], capture_output=True, timeout=120,
                                stdin=subprocess.DEVNULL)
    except subprocess.TimeoutExpired:
        raise RuntimeError("1Password approval timed out.") from None
    except OSError:
        raise RuntimeError("Cannot launch 1Password CLI. Check the configured op.exe path.") from None
    if result.returncode:
        target = "item list" if args[1] == "list" else "selected item"
        reason = _op_error(result.stderr, result.returncode)
        raise RuntimeError(f"1Password lookup for {target} failed. {reason}")
    try:
        data = json.loads(result.stdout.decode("utf-8-sig"))
    except ValueError:
        raise RuntimeError("Unexpected 1Password response.") from None
    return data


def _items(cli):
    rows = _op_json(cli, "item", "list", "--format=json")
    if not isinstance(rows, list):
        raise RuntimeError("Unexpected 1Password item list.")
    items = []
    for row in rows:
        vault = row.get("vault") or {}
        if not row.get("id") or not vault.get("id"):
            continue
        title = row.get("title") or "Untitled"
        name = vault.get("name") or vault["id"]
        label = " ".join(f"{title}  ·  {name}".split())
        label = re.sub(r"hf_[A-Za-z0-9]{20,}", "[hidden]", label)
        items.append((label, row["id"], vault["id"]))
    return sorted(items, key=lambda item: item[0].casefold())


def _item_token(cli, item_id, vault_id):
    data = _op_json(cli, "item", "get", item_id, "--vault", vault_id,
                    "--fields", "type=concealed,type=string", "--format=json", "--reveal")
    if isinstance(data, dict) and "fields" in data:
        data = data["fields"]
    fields = data if isinstance(data, list) else [data]
    tokens = set()
    for field in fields:
        value = field.get("value") if isinstance(field, dict) else field
        if isinstance(value, str) and re.fullmatch(r"hf_[A-Za-z0-9_-]+", value.strip()):
            tokens.add(value.strip())
    if len(tokens) == 1:
        return tokens.pop()
    if tokens:
        raise RuntimeError("This item has multiple Hugging Face tokens. Save each in a separate item.")
    raise RuntimeError("This item has no standalone hf_ token in a text or concealed field.")


async def numbered_picker(labels, ask):
    query = ""
    while True:
        matches = [i for i, label in enumerate(labels) if query in label.casefold()]
        lines = [f"{n}. {labels[i]}" for n, i in enumerate(matches[:20], 1)]
        prompt = "\n".join([f"Choose a 1Password item ({len(matches)} matches, showing up to 20)",
                            *lines, "Enter a number, /search, R to refresh, or blank to cancel. "])
        answer = (await ask(prompt) or "").strip()
        if not answer:
            return None
        if answer.lower() == "r":
            return "refresh"
        if answer.startswith("/"):
            query = answer[1:].strip().casefold()
        elif answer.isdecimal() and len(answer) <= 2 and 1 <= int(answer) <= len(lines):
            return matches[int(answer) - 1]


async def console_picker(labels):
    from .agent import ask_console
    return await numbered_picker(labels, lambda prompt: asyncio.to_thread(ask_console, prompt))


def _cli_path():
    return Path.home() / ".config/agentbrowser/op-path"


def desktop_preference():
    return Path.home() / ".config/agentbrowser/hf-item.json"


def read_preference(path):
    if not path or not path.is_file():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(data, dict) and isinstance(data.get("label"), str):
            return data
    except (ValueError, OSError):
        pass
    return {}


def save_preference(path, label, item_id, vault_id):
    path.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile("w", encoding="utf-8", dir=path.parent, delete=False) as f:
        json.dump({"label": label, "item_id": item_id, "vault_id": vault_id}, f)
    Path(f.name).replace(path)


async def hf_token(choose=console_picker, *, preference=None, change=False):
    ref = os.getenv("HF_OP_REF")
    path = _cli_path()
    if ref or path.is_file():
        cli = path.read_text().strip() if path.is_file() else "op.exe"
        saved = {} if change else read_preference(preference)
        if saved.get("item_id") and saved.get("vault_id"):
            return await asyncio.to_thread(_item_token, cli, saved["item_id"], saved["vault_id"])
        while True:
            items = await asyncio.to_thread(_items, cli)
            # Resolve a title-only preference once. Never guess across vaults.
            matches = [i for i, (label, _, _) in enumerate(items)
                       if label.rsplit(" · ", 1)[0] == saved.get("label")]
            index = matches[0] if len(matches) == 1 else await choose([title for title, _, _ in items])
            if index == "refresh":
                continue
            if type(index) is not int or not 0 <= index < len(items):
                raise RuntimeError("1Password item selection cancelled.")
            label, item_id, vault_id = items[index]
            token = await asyncio.to_thread(_item_token, cli, item_id, vault_id)
            if preference:
                save_preference(preference, label, item_id, vault_id)
            return token
    if change:
        raise RuntimeError("Configure the 1Password CLI before choosing a saved item.")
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
