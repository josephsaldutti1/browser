"""Resolve the HF credential outside Chromium and the model conversation."""
import json
import os
from pathlib import Path
import subprocess
import sys


def _read_op(cli, ref):
    args = (["read", ref] if ref else
            ["item", "get", "HF_BROWSER", "--fields", "type=concealed",
             "--format=json", "--reveal"])
    try:
        result = subprocess.run([cli, *args], capture_output=True, timeout=120,
                                stdin=subprocess.DEVNULL)
    except subprocess.TimeoutExpired:
        raise RuntimeError("1Password approval timed out.") from None
    except OSError:
        raise RuntimeError("Cannot launch 1Password CLI. Check the configured op.exe path.") from None
    if result.returncode:
        raise RuntimeError("1Password did not return HF_BROWSER. Check desktop approval, "
                           "CLI integration and the item name or HF_OP_REF.")
    try:
        raw = result.stdout.decode("utf-8-sig").strip()
        data = raw if ref else json.loads(raw)
    except ValueError:
        raise RuntimeError("Unexpected 1Password output. Set HF_OP_REF to the exact field.") from None
    fields = data if isinstance(data, list) else [data]
    values = [f.get("value") if isinstance(f, dict) else f for f in fields]
    tokens = [v.strip() for v in values if isinstance(v, str) and v.strip().startswith("hf_")]
    if len(tokens) != 1:
        raise RuntimeError("Expected one concealed Hugging Face token in HF_BROWSER. "
                           "Set HF_OP_REF to the exact op://vault/item/field reference.")
    return tokens[0]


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
