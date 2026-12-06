"""Semantic action protocol validation, with no Ollama/network requirement."""
import json
import unittest
from unittest.mock import Mock

from langchain_core.messages import AIMessage, HumanMessage, SystemMessage, ToolMessage
from langchain_core.tools import tool

from local_model import LocalAgentModel


@tool
def discover_fixture() -> str:
    """Discover fixture filenames."""
    return "test.xlsx"


@tool
def change_fixture(relative_path: str, value: int) -> str:
    """Propose a fixture value change."""
    return "proposal"


class LocalModelTests(unittest.TestCase):
    def setUp(self):
        self.chat = Mock(model="qwen3:4b")
        self.chat.bind.return_value = self.chat
        self.model = LocalAgentModel(self.chat).bind_tools([discover_fixture])

    def reply(self, action="answer", name="none", arguments=None, text="Hello."):
        self.chat.invoke.return_value = AIMessage(content=json.dumps(dict(objective="Help the user", action=name if action == "tool" else action,
            arguments=arguments or {}, text=text)))

    def test_selected_tool_is_exposed_as_a_normal_registry_call(self):
        self.reply("tool", "discover_fixture", text="")
        response = self.model.invoke([HumanMessage(content="What is in the folder?")])
        self.assertEqual(response.tool_calls[0]["name"], "discover_fixture")
        self.assertEqual(response.content, "")
        self.assertFalse(self.chat.bind.call_args.kwargs["reasoning"])
        self.assertIn("discover_fixture", self.chat.bind.call_args.kwargs["format"]["properties"]["action"]["enum"])
        self.assertNotIn("tool", self.chat.bind.call_args.kwargs["format"]["properties"])

    def test_answer_and_clarification_need_no_tool(self):
        for action in ("answer", "clarify", "unsupported"):
            self.reply(action)
            response = self.model.invoke([HumanMessage(content="Hello")])
            self.assertEqual(response.additional_kwargs["jarvis_action"], action)
            self.assertFalse(response.tool_calls)

    def test_instant_copy_excludes_delegation_without_mutating_shared_adapter(self):
        self.reply("answer")
        instant = self.model.with_delegation(False).for_task(None).bind_tools([discover_fixture])
        instant.invoke([HumanMessage(content="Hello")])
        self.assertNotIn("delegate", self.chat.bind.call_args.kwargs["format"]["properties"]["action"]["enum"])
        self.assertTrue(self.model.delegation_enabled)
        self.model.invoke([HumanMessage(content="Hello")])
        self.assertIn("delegate", self.chat.bind.call_args.kwargs["format"]["properties"]["action"]["enum"])

    def test_tool_selection_and_typed_arguments_are_separate_calls(self):
        model = LocalAgentModel(self.chat).bind_tools([change_fixture])
        self.reply("tool", "change_fixture", text="")
        messages = [HumanMessage(content="Set the value in test.xlsx to 7")]
        selected = model.invoke(messages)
        self.assertTrue(selected.additional_kwargs["argument_generation_required"])
        self.assertEqual(selected.tool_calls[0]["args"], {})
        self.chat.invoke.return_value = AIMessage(content='{"relative_path":"test.xlsx","value":7}')
        response = model.generate_arguments(messages, selected)
        self.assertEqual(response.tool_calls[0]["args"], {"relative_path": "test.xlsx", "value": 7})
        self.assertEqual(response.tool_calls[0]["id"], selected.tool_calls[0]["id"])
        self.assertEqual(self.chat.invoke.call_count, 2)
        schema = self.chat.bind.call_args.kwargs["format"]
        self.assertEqual(set(schema["properties"]), {"relative_path", "value"})
        self.assertFalse(self.chat.bind.call_args.kwargs["reasoning"])
        prompt = self.chat.invoke.call_args.args[0][0].content
        self.assertEqual(json.loads(prompt.split("Selected argument schema:\n", 1)[1]), schema)

    def test_incomplete_argument_generation_never_dispatches(self):
        model = LocalAgentModel(self.chat).bind_tools([change_fixture])
        self.reply("tool", "change_fixture", text="")
        selected = model.invoke([HumanMessage(content="Change test.xlsx")])
        self.chat.invoke.return_value = AIMessage(content="", response_metadata={"done_reason": "length"})
        response = model.generate_arguments([], selected)
        self.assertFalse(response.tool_calls)

    def test_host_composition_metadata_enables_private_reasoning_without_exposing_it(self):
        from unittest.mock import patch
        model = LocalAgentModel(self.chat).bind_tools([change_fixture])
        self.reply("tool", "change_fixture", text="")
        selected = model.invoke([HumanMessage(content="Set the value to 7")])
        self.chat.invoke.return_value = AIMessage(content='{"relative_path":"test.xlsx","value":7}',
            additional_kwargs={"reasoning_content": "Private composition"})
        with patch.object(change_fixture, "metadata", {"requires_composition": True}):
            response = model.generate_arguments([], selected)
        self.assertTrue(self.chat.bind.call_args.kwargs["reasoning"])
        self.assertNotIn("reasoning_content", response.additional_kwargs)

    def test_selector_cannot_smuggle_arguments_into_dispatch(self):
        self.reply("tool", "discover_fixture", arguments={"untrusted": True})
        with self.assertRaises(ValueError):
            self.model.invoke([HumanMessage(content="Find files")])

    def test_invented_tool_is_rejected_without_dispatch(self):
        self.reply("tool", "approve_edit")
        response = self.model.invoke([HumanMessage(content="Write without permission")])
        self.assertFalse(response.tool_calls)
        self.assertEqual(response.additional_kwargs["jarvis_action"], "clarify")
        self.assertIn("No action was taken", response.content)

    def test_tool_arguments_on_an_answer_are_rejected(self):
        self.reply("answer", arguments={"relative_path": "test.xlsx"})
        with self.assertRaises(ValueError):
            self.model.invoke([HumanMessage(content="Hello")])

    def test_incomplete_generation_never_dispatches_a_tool(self):
        self.chat.invoke.return_value = AIMessage(content='{"action":"tool"', response_metadata={"done_reason": "length"})
        response = self.model.invoke([HumanMessage(content="Find files")])
        self.assertFalse(response.tool_calls)
        self.assertEqual(response.response_metadata["done_reason"], "length")

    def test_successful_tool_remains_available_for_refresh(self):
        self.reply()
        self.model.invoke([HumanMessage(content="Find files"), ToolMessage(content="test.xlsx", name="discover_fixture", tool_call_id="done")])
        schema = self.chat.bind.call_args.kwargs["format"]
        self.assertFalse(self.chat.bind.call_args.kwargs["reasoning"])
        self.assertIn("discover_fixture", schema["properties"]["action"]["enum"])

    def test_evidence_uses_an_explicit_ledger_and_single_host_system_message(self):
        self.reply()
        self.model.invoke([SystemMessage(content="Original host instruction"), HumanMessage(content="Find files"),
                           ToolMessage(content="test.xlsx", name="discover_fixture", tool_call_id="done")])
        sent = self.chat.invoke.call_args.args[0]
        self.assertEqual(sum(isinstance(message, SystemMessage) for message in sent), 1)
        ledger = json.loads(sent[-1].content.split("\n\nCURRENT USER REQUEST:")[0].split(":\n", 1)[1])
        self.assertEqual(ledger[-1]["tool"], "discover_fixture")
        self.assertEqual(ledger[-1]["status"], "success")

    def test_catalogue_compacts_before_discarding_the_latest_short_tool_result(self):
        tools = [discover_fixture.model_copy(update={"name": f"fixture_{index}", "description": "Capability " * 50})
                 for index in range(24)]
        self.reply()
        evidence = "FACT-NONCE-735 " * 60
        LocalAgentModel(self.chat).bind_tools(tools).invoke([HumanMessage(content="Use the returned facts"),
            ToolMessage(content=evidence, name="fixture_0", tool_call_id="read")])
        sent = self.chat.invoke.call_args.args[0]
        self.assertIn(evidence, sent[-1].content)
        self.assertNotIn("Excerpt truncated", sent[-1].content)
        self.assertIn("fixture_23", sent[0].content)

    def test_private_reasoning_is_not_forwarded_to_tools_or_replies(self):
        self.reply("tool", "discover_fixture", text="")
        self.chat.invoke.return_value.additional_kwargs["reasoning_content"] = "private internal reasoning"
        response = self.model.invoke([HumanMessage(content="Find files")])
        self.assertNotIn("reasoning_content", response.additional_kwargs)
        self.assertEqual(response.content, "")

    def test_host_denial_resolves_every_call_id(self):
        from capabilities import ToolRegistry, Effect
        registry = ToolRegistry()
        registry.register(discover_fixture, Effect.WORKSPACE_READ)
        receipts = registry.deny_batch([dict(name="discover_fixture", args={}, id="one"),
                                        dict(name="unknown", args={"x": 1}, id="two")], "Host loop guard")
        self.assertEqual([receipt.call_id for receipt in receipts], ["one", "two"])
        self.assertEqual(receipts[0].effect, "workspace_read")
        self.assertEqual(receipts[1].effect, "unknown")
        self.assertTrue(all(receipt.status == "denied" for receipt in receipts))
        self.assertEqual(len(registry.history), 2)



if __name__ == "__main__":
    unittest.main()
