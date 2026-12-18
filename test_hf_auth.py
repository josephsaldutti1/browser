"""Offline checks. No vault, model provider or real credentials needed."""
import json
import os
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import IsolatedAsyncioTestCase, TestCase, skipUnless
from unittest.mock import AsyncMock, patch

from agentbrowser.agent import BrowserAgent
from agentbrowser.hf_auth import hf_token, numbered_picker
from agentbrowser.remote import Remote


def response(*fields):
    return subprocess.CompletedProcess([], 0, json.dumps(fields).encode())


def item(title, uid, vault="Personal"):
    return {"title": title, "id": uid, "vault": {"id": "id-" + vault, "name": vault}}


ONE = response(item("HF_BROWSER", "a"))
TWO = response(item("random-name-token", "b"), item("HF_NEW", "c", "Work"))
TOKEN = response({"label": "username", "value": "joe"},
                 {"label": "custom", "value": "hf_mock"})


class AuthTest(IsolatedAsyncioTestCase):
    def setUp(self):
        self.enterContext(patch.dict(os.environ, {"HF_TOKEN": "old"}, clear=True))
        self.path = self.enterContext(patch("agentbrowser.hf_auth._cli_path")).return_value
        self.path.read_text.return_value = "/windows/op.exe"
        self.run_cli = self.enterContext(patch("agentbrowser.hf_auth.subprocess.run", side_effect=[ONE, TOKEN]))
        self.choose = AsyncMock(return_value=0)

    async def test_single_requires_choice(self):
        self.assertEqual(await hf_token(self.choose), "hf_mock")
        self.choose.assert_awaited_once_with(["HF_BROWSER · Personal"])

    async def test_arbitrary_title(self):
        self.run_cli.side_effect = [TWO, TOKEN]
        self.choose.return_value = 1
        self.assertEqual(await hf_token(self.choose), "hf_mock")
        self.choose.assert_awaited_once_with(["HF_NEW · Work", "random-name-token · Personal"])
        self.assertEqual(self.run_cli.call_count, 2)
        self.assertEqual(self.run_cli.call_args.args[0][1:6], ["item", "get", "b", "--vault", "id-Personal"])

    async def test_duplicate_titles(self):
        self.run_cli.side_effect = [response(item("Same", "x"), item("Same", "y", "Work")), TOKEN]
        self.choose.return_value = 1
        await hf_token(self.choose)
        self.assertEqual(self.run_cli.call_args.args[0][3:6], ["y", "--vault", "id-Work"])

    async def test_ambiguous_tokens(self):
        self.run_cli.side_effect = [ONE, response({"value": "hf_first"}, {"value": "hf_second"})]
        with self.assertRaisesRegex(RuntimeError, "multiple"):
            await hf_token(self.choose)
        self.choose.assert_awaited_once()

    async def test_auto_credential(self):
        self.run_cli.side_effect = [ONE, response({"label": "credential", "value": " hf_mock "})]
        self.assertEqual(await hf_token(self.choose), "hf_mock")

    async def test_refresh(self):
        self.run_cli.side_effect = [response(), TWO, TOKEN]
        self.choose.side_effect = ["refresh", 1]
        self.assertEqual(await hf_token(self.choose), "hf_mock")
        self.assertEqual(self.run_cli.call_count, 3)

    async def test_cancel_no_fallback(self):
        self.choose.return_value = None
        with self.assertRaisesRegex(RuntimeError, "cancelled"):
            await hf_token(self.choose)

        self.run_cli.assert_called_once()

    async def test_reference_does_not_bypass(self):
        os.environ.update(HF_OP_REF="op://Private/HF_BROWSER/token", HF_OP_FIELD="credential")
        self.assertEqual(await hf_token(self.choose), "hf_mock")
        self.choose.assert_awaited_once()
        self.assertIn("list", self.run_cli.call_args_list[0].args[0])

    async def test_unconfigured(self):
        self.path.is_file.return_value = False
        self.assertEqual(await hf_token(self.choose), "old")
        self.run_cli.assert_not_called()

    async def test_agent_prompts_each_task(self):
        self.run_cli.side_effect = [ONE, TOKEN, TWO, TOKEN]
        agent = BrowserAgent(None, None, pick_item=self.choose)
        with patch("huggingface_hub.InferenceClient") as client:
            await agent._hf_client()
            await agent._hf_client()
            self.assertEqual(self.choose.await_count, 2)
            client.assert_called_with(api_key="hf_mock")

    async def test_desktop_remembers_item_and_reads_current_value(self):
        with TemporaryDirectory() as folder:
            pref = Path(folder) / "hf-item.json"
            pref.write_text('{"label":"HF_BROWSER"}')
            self.run_cli.side_effect = [ONE, TOKEN, response({"value": "hf_rotated"})]
            self.assertEqual(await hf_token(self.choose, preference=pref), "hf_mock")
            self.assertEqual(json.loads(pref.read_text()), {
                "label": "HF_BROWSER · Personal", "item_id": "a", "vault_id": "id-Personal"})
            self.assertEqual(await hf_token(self.choose, preference=pref), "hf_rotated")
            self.choose.assert_not_awaited()
            self.assertEqual(self.run_cli.call_count, 3)
            self.assertEqual(self.run_cli.call_args.args[0][1:6], ["item", "get", "a", "--vault", "id-Personal"])

    async def test_duplicate_preference_and_change(self):
        with TemporaryDirectory() as folder:
            pref = Path(folder) / "hf-item.json"
            pref.write_text('{"label":"HF_BROWSER"}')
            duplicates = response(item("HF_BROWSER", "a"), item("HF_BROWSER", "b", "Work"))
            self.run_cli.side_effect = [duplicates, TOKEN, TWO, TWO, TOKEN]
            self.choose.side_effect = [1, None, 0]
            await hf_token(self.choose, preference=pref)
            self.assertEqual(json.loads(pref.read_text())["item_id"], "b")
            with self.assertRaisesRegex(RuntimeError, "cancelled"):
                await hf_token(self.choose, preference=pref, change=True)
            self.assertEqual(json.loads(pref.read_text())["item_id"], "b")
            await hf_token(self.choose, preference=pref, change=True)
            self.assertEqual(json.loads(pref.read_text())["item_id"], "c")

    async def test_safe_errors(self):
        self.run_cli.side_effect = None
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
        self.run_cli.side_effect = [ONE, response({"label": "notes", "value": "hf_mock plus notes"})]
        with self.assertRaisesRegex(RuntimeError, "standalone") as err:
            await hf_token(self.choose)
        self.assertNotIn("hf_mock", str(err.exception))

    async def test_numbered(self):
        ask = AsyncMock(side_effect=["9", "/B", "1", "r", ""])
        for expected in [1, "refresh", None]:
            self.assertEqual(await numbered_picker(["A", "B"], ask), expected)

    async def test_remote(self):
        remote = Remote("mock", None)
        remote._question = AsyncMock(return_value="HF_BROWSER")
        self.assertEqual(await hf_token(remote.session.pick_item), "hf_mock")
        self.assertNotIn("hf_mock", str(remote._question.call_args))


@skipUnless(os.getenv("DISPLAY"), "requires an X display")
class PickerTest(TestCase):
    def test_window(self):
        import tkinter as tk
        from agentbrowser.agent_app import ItemPicker
        root = tk.Tk()
        self.addCleanup(root.destroy)
        root.update()
        for action, expected in [("choose", 1), ("refresh", "refresh"), ("cancel", None)]:
            states = []

            def act():
                dialog = next(w for w in root.winfo_children() if isinstance(w, ItemPicker))
                states.append(str(dialog.use["state"]))
                if action == "choose":
                    dialog.query.set("hom")
                    dialog.listbox.selection_set(0)
                    dialog.ok()
                elif action == "refresh":
                    dialog.refresh()
                else:
                    dialog.cancel()

            root.after(100, act)
            self.assertEqual(ItemPicker(root, ["Work", "Home"]).result, expected)
            self.assertEqual(states, ["disabled"])
