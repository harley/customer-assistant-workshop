import importlib.util
import os
import sys
import types
import unittest
from pathlib import Path
from unittest.mock import Mock, patch


class _Logger:
    def warning(self, *_args, **_kwargs):
        pass

    def error(self, *_args, **_kwargs):
        pass


class _App:
    logger = _Logger()

    @staticmethod
    def entrypoint(function):
        return function


def _module_stubs():
    strands = types.ModuleType("strands")
    strands.Agent = object
    strands.tool = lambda function: function

    conversation_manager = types.ModuleType(
        "strands.agent.conversation_manager.null_conversation_manager"
    )
    conversation_manager.NullConversationManager = object

    strands_tools = types.ModuleType("strands_tools")
    strands_tools.current_time = object()

    runtime = types.ModuleType("bedrock_agentcore.runtime")
    runtime.BedrockAgentCoreApp = _App
    memory = types.ModuleType("bedrock_agentcore.memory")
    memory.MemoryClient = object

    model_load = types.ModuleType("model.load")
    model_load.load_model = Mock()
    mcp_client = types.ModuleType("mcp_client.client")
    mcp_client.get_streamable_http_mcp_client = Mock(return_value=None)

    return {
        "strands": strands,
        "strands.agent": types.ModuleType("strands.agent"),
        "strands.agent.conversation_manager": types.ModuleType(
            "strands.agent.conversation_manager"
        ),
        "strands.agent.conversation_manager.null_conversation_manager": conversation_manager,
        "strands_tools": strands_tools,
        "bedrock_agentcore": types.ModuleType("bedrock_agentcore"),
        "bedrock_agentcore.runtime": runtime,
        "bedrock_agentcore.memory": memory,
        "model": types.ModuleType("model"),
        "model.load": model_load,
        "mcp_client": types.ModuleType("mcp_client"),
        "mcp_client.client": mcp_client,
    }


def _load_main():
    path = Path(__file__).with_name("main.py")
    spec = importlib.util.spec_from_file_location("customer_assistant_main", path)
    module = importlib.util.module_from_spec(spec)
    with patch.dict(sys.modules, _module_stubs()), patch.dict(
        os.environ, {"MEMORY_CUSTOMERASSISTANTMEMORY_ID": "memory-id"}
    ):
        spec.loader.exec_module(module)
    return module


class MemoryPreferenceToolsTest(unittest.TestCase):
    def setUp(self):
        self.main = _load_main()
        self.main._memory_client = Mock()

    def test_customer_id_validation_rejects_namespace_injection(self):
        self.assertEqual("/users/C-01/preferences", self.main._preferences_namespace("C-01"))

        for customer_id in ("", "../admin", "C/01", "C 01", "客户"):
            with self.subTest(customer_id=customer_id):
                with self.assertRaises(ValueError):
                    self.main._preferences_namespace(customer_id)

    def test_get_rejects_invalid_customer_id_before_calling_memory(self):
        response = self.main.get_communication_preferences("../admin")

        self.assertEqual("Invalid customer ID format.", response)
        self.main._memory_client.retrieve_memories.assert_not_called()

    def test_get_skips_malformed_memory_records(self):
        self.main._memory_client.retrieve_memories.return_value = [
            None,
            "unexpected",
            {"content": None},
            {"content": {"text": None}},
            {"content": {"text": '{"preference": "Email only"}'}},
        ]

        response = self.main.get_communication_preferences("C-01")

        self.assertEqual(
            "Communication preferences for C-01:\n  - Email only", response
        )

    def test_save_rejects_invalid_or_empty_input(self):
        self.assertEqual(
            "Invalid customer ID format.",
            self.main.save_communication_preference("../admin", "Email"),
        )
        self.assertEqual(
            "Preference content cannot be empty.",
            self.main.save_communication_preference("C-01", "   "),
        )
        self.main._memory_client.create_event.assert_not_called()

    def test_save_strips_preference_before_creating_event(self):
        self.main.save_communication_preference("C-01", "  Email only  ")

        self.main._memory_client.create_event.assert_called_once_with(
            memory_id="memory-id",
            actor_id="C-01",
            session_id="preferences-C-01",
            messages=[("Email only", "USER")],
        )


if __name__ == "__main__":
    unittest.main()
