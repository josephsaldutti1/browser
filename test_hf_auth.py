"""Offline checks. No vault, model provider or real credentials needed."""
import json
import os
import subprocess
from unittest import IsolatedAsyncioTestCase, TestCase, skipUnless
from unittest.mock import AsyncMock, patch

from agentbrowser.agent import BrowserAgent
from agentbrowser.hf_auth import hf_token, numbered_picker
from agentbrowser.remote import Remote


def response(*fields):
    return subprocess.CompletedProcess([], 0, json.dumps(fields).encode())


ONE = response({"label": "credential", "value": "hf_mock"})
TWO = response({"label": "API key", "section": {"label": "Work"}, "value": "hf_first"},
               {"label": "API key", "section": {"label": "Personal"}, "value": "hf_second"})


class AuthTest(IsolatedAsyncioTestCase):
    def setUp(self):
        self.enterContext(patch.dict(os.environ, {"HF_TOKEN": "old"}, clear=True))
        self.path = self.enterContext(patch("agentbrowser.hf_auth._cli_path")).return_value
        self.path.read_text.return_value = "/windows/op.exe"
        self.run_cli = self.enterContext(patch("agentbrowser.hf_auth.subprocess.run", return_value=ONE))
        self.choose = AsyncMock(return_value=0)

    async def test_single_requires_choice(self):
        self.assertEqual(await hf_token(self.choose), "hf_mock")
        self.choose.assert_awaited_once_with(["HF_BROWSER / credential"])

    async def test_second_field(self):
        self.run_cli.return_value = TWO
        self.choose.return_value = 1
        self.assertEqual(await hf_token(self.choose), "hf_second")
        self.choose.assert_awaited_once_with(["HF_BROWSER / Work / API key", "HF_BROWSER / Personal / API key"])

    async def test_refresh(self):
        self.run_cli.side_effect = [response(), TWO]
        self.choose.side_effect = ["refresh", 1]
        self.assertEqual(await hf_token(self.choose), "hf_second")
        self.assertEqual(self.run_cli.call_count, 2)

    async def test_cancel_no_fallback(self):
        self.choose.return_value = None
        with self.assertRaisesRegex(RuntimeError, "cancelled"):
            await hf_token(self.choose)

    async def test_reference_does_not_bypass(self):
        os.environ.update(HF_OP_REF="op://Private/HF_BROWSER/token", HF_OP_FIELD="credential")
        self.assertEqual(await hf_token(self.choose), "hf_mock")
        self.choose.assert_awaited_once()
        self.assertIn("Private", self.run_cli.call_args.args[0])

    async def test_unconfigured(self):
        self.path.is_file.return_value = False
        self.assertEqual(await hf_token(self.choose), "old")
        self.run_cli.assert_not_called()

    async def test_agent_prompts_each_task(self):
        agent = BrowserAgent(None, None, pick_field=self.choose)
        with patch("huggingface_hub.InferenceClient") as client:
            await agent._hf_client()
            await agent._hf_client()
            self.assertEqual(self.choose.await_count, 2)
            client.assert_called_with(api_key="hf_mock")

    async def test_safe_errors(self):
        for diagnostic, expected in [
            (b"cannot connect to 1Password app", "Cannot connect"),
            (b"authorization prompt dismissed", "declined"),
            (b"No accounts configured", "No connected"),
            (b"isn't an item", "could not find"),
            (b"multiple items", "Multiple"),
            (b"unknown", "exit 1"),
        ]:
            self.run_cli.return_value = subprocess.CompletedProcess([], 1, b"hf_mock", diagnostic + b" hf_mock")
            with self.assertRaisesRegex(RuntimeError, expected) as err:
                await hf_token(self.choose)
            self.assertNotIn("hf_mock", str(err.exception))
        self.choose.assert_not_awaited()

    async def test_invalid_selection(self):
        self.run_cli.return_value = response({"label": "notes", "value": "hf_mock plus notes"})
        with self.assertRaisesRegex(RuntimeError, "standalone") as err:
            await hf_token(self.choose)
        self.assertNotIn("hf_mock", str(err.exception))

    async def test_numbered(self):
        ask = AsyncMock(side_effect=["9", "2", "r", ""])
        for expected in [1, "refresh", None]:
            self.assertEqual(await numbered_picker(["A", "B"], ask), expected)

    async def test_remote(self):
        remote = Remote("mock", None)
        remote._question = AsyncMock(return_value="1")
        self.assertEqual(await hf_token(remote.session.pick_field), "hf_mock")
        self.assertNotIn("hf_mock", str(remote._question.call_args))


@skipUnless(os.getenv("DISPLAY"), "requires an X display")
class PickerTest(TestCase):
    def test_window(self):
        import tkinter as tk
        from agentbrowser.agent_app import FieldPicker
        root = tk.Tk()
        self.addCleanup(root.destroy)
        root.update()
        for action, expected in [("choose", 1), ("refresh", "refresh"), ("cancel", None)]:
            states = []

            def act():
                dialog = next(w for w in root.winfo_children() if isinstance(w, FieldPicker))
                states.append(str(dialog.use["state"]))
                if action == "choose":
                    dialog.listbox.selection_set(1)
                    dialog.ok()
                elif action == "refresh":
                    dialog.refresh()
                else:
                    dialog.cancel()

            root.after(100, act)
            self.assertEqual(FieldPicker(root, ["Work", "Home"]).result, expected)
            self.assertEqual(states, ["disabled"])
