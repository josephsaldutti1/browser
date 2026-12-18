"""Offline tests. Never contact a vault or a model provider."""
from unittest import TestCase
from unittest.mock import MagicMock, patch
import subprocess

from agentbrowser.hf_auth import hf_token
from agentbrowser.agent import BrowserAgent


@patch.dict("os.environ", {"HF_TOKEN": "old"}, clear=True)
@patch("agentbrowser.hf_auth._cli_path", return_value=MagicMock(**{
    "is_file.return_value": True, "read_text.return_value": "/windows/op.exe",
}))
@patch("agentbrowser.hf_auth.subprocess.run")
class AuthTest(TestCase):
    def test_item(self, run, *_):
        run.return_value = subprocess.CompletedProcess([], 0, b'{"value":"hf_mock"}')
        self.assertEqual(hf_token(), "hf_mock")
        self.assertEqual(run.call_args.args[0][:4], ["/windows/op.exe", "item", "get", "HF_BROWSER"])

    def test_denial_no_fallback(self, run, *_):
        run.return_value = subprocess.CompletedProcess([], 1, b"", b"hf_mock")
        with self.assertRaises(RuntimeError) as err:
            hf_token()
        self.assertNotIn("hf_mock", str(err.exception))

    def test_ambiguous(self, run, *_):
        run.return_value = subprocess.CompletedProcess([], 0, b'[{"label":"credential","value":"hf_a"},{"type":"CONCEALED","value":"hf_b"}]')
        with self.assertRaises(RuntimeError):
            hf_token()

    @patch.dict("os.environ", {"HF_OP_REF": "op://Private/HF_BROWSER/token"})
    def test_specific_field(self, run, *_):
        run.return_value = subprocess.CompletedProcess([], 0, b"hf_mock\r\n")
        self.assertEqual(hf_token(), "hf_mock")
        self.assertEqual(run.call_args.args[0][1:], ["read", "op://Private/HF_BROWSER/token"])

    def test_unconfigured(self, run, path):
        path.return_value.is_file.return_value = False
        self.assertEqual(hf_token(), "old")
        run.assert_not_called()

    @patch("huggingface_hub.InferenceClient")
    def test_agent_client(self, client, run, *_):
        run.return_value = subprocess.CompletedProcess([], 0, b'[{"value":"hf_mock"}]')
        agent = BrowserAgent.__new__(BrowserAgent)
        agent._hf = None
        self.assertIs(agent._hf_client(), client.return_value)
        self.assertIs(agent._hf_client(), client.return_value)
        client.assert_called_once_with(api_key="hf_mock")
        run.assert_called_once()

    def test_safe_cli_errors(self, run, *_):
        for diagnostic, expected in [
            (b"cannot connect to 1Password app", "Cannot connect"),
            (b"authorization prompt dismissed", "declined"),
            (b"No accounts configured", "No connected"),
            (b"isn't an item", "could not find"),
            (b"multiple items", "Multiple"),
            (b"unknown", "exit 1"),
        ]:
            with self.subTest(expected=expected):
                run.return_value = subprocess.CompletedProcess([], 1, b"hf_mock", diagnostic + b" hf_mock")
                with self.assertRaises(RuntimeError) as err:
                    hf_token()
                self.assertIn(expected, str(err.exception))
                self.assertIn("HF_BROWSER", str(err.exception))
                self.assertNotIn("hf_mock", str(err.exception))

    def test_api_fields(self, run, *_):
        for name in ("credential", "API key", "api_key"):
            with self.subTest(name=name):
                import json
                payload = {"fields": [
                    {"label": name, "type": "STRING", "value": " hf_mock "},
                    {"label": "username", "type": "STRING", "value": "hf_other"},
                ]}
                run.return_value = subprocess.CompletedProcess([], 0, json.dumps(payload).encode())
                self.assertEqual(hf_token(), "hf_mock")
                self.assertIn("type=concealed,type=string", run.call_args.args[0])

    @patch.dict("os.environ", {"HF_OP_FIELD": "API key"})
    def test_field_label(self, run, *_):
        run.return_value = subprocess.CompletedProcess([], 0, b'{"label":"API key","value":"hf_mock"}')
        self.assertEqual(hf_token(), "hf_mock")
        self.assertIn("label=API key", run.call_args.args[0])

    def test_reject_extra_text(self, run, *_):
        run.return_value = subprocess.CompletedProcess([], 0, b'{"value":"hf_mock plus notes"}')
        with self.assertRaises(RuntimeError) as err:
            hf_token()
        self.assertNotIn("hf_mock", str(err.exception))
