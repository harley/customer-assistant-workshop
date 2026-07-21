import importlib.util
import sys
import types
import unittest
from pathlib import Path
from unittest.mock import Mock, patch


def _identity_decorator(function):
    return function


streamlit = types.ModuleType("streamlit")
streamlit.cache_data = _identity_decorator
streamlit.cache_resource = _identity_decorator
streamlit.set_page_config = Mock()
streamlit.session_state = {}


def _load_app():
    path = Path(__file__).with_name("streamlit_app.py")
    spec = importlib.util.spec_from_file_location("streamlit_operator_app", path)
    module = importlib.util.module_from_spec(spec)
    with patch.dict(sys.modules, {"streamlit": streamlit}):
        spec.loader.exec_module(module)
    return module


class StreamlitOperatorClientTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = _load_app()

    def test_login_defaults_do_not_commit_credentials(self):
        self.assertEqual(self.app.DEFAULT_EMAIL, "")
        self.assertEqual(self.app.DEFAULT_PASSWORD, "")

    def test_auth_parameters_add_secret_hash_only_when_configured(self):
        public_config = {"client_id": "public-client", "client_secret": ""}
        secret_config = {"client_id": "secret-client", "client_secret": "secret"}

        self.assertNotIn(
            "SECRET_HASH",
            self.app.auth_parameters("admin@example.invalid", "password", public_config),
        )
        self.assertIn(
            "SECRET_HASH",
            self.app.auth_parameters("admin@example.invalid", "password", secret_config),
        )

    def test_runtime_chunk_decoder_handles_event_stream_shapes(self):
        response = {
            "response": [
                {"chunk": {"bytes": b'{"text": "first"}'}},
                b'data: {"output": "second"}',
                b"plain text",
            ]
        }

        self.assertEqual(
            list(self.app.displayable_runtime_chunks(response)),
            ["first", "second", "plain text"],
        )

    def test_extract_response_text_reads_strands_delta(self):
        event = {
            "event": {
                "contentBlockDelta": {
                    "delta": {"text": "hello"},
                }
            }
        }

        self.assertEqual(self.app.extract_response_text(event), "hello")


if __name__ == "__main__":
    unittest.main()
