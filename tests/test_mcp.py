"""Offline policy tests plus genuine stdio calls to the pinned local Git server."""
import asyncio
from dataclasses import replace
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, Mock, patch

from capabilities import Budget, Effect, Policy, ToolRegistry
from coordinator import choose_capability, run_task
import mcp_adapter as adapter


class AdapterTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        (self.root / ".git").mkdir()
        self.profile = adapter.GitProfile()
        self.grant = Policy(project_read_roots=frozenset([str(self.root)]),
                            mcp_git_roots=frozenset([str(self.root)]))

    def test_both_root_grants_are_required_at_dispatch(self):
        tool = adapter.create_git_tools(self.root)[0]
        registry = ToolRegistry()
        registry.register(tool, Effect.MCP_GIT_READ, str(self.root))
        for policy in (Policy(), Policy(project_read_roots=self.grant.project_read_roots),
                       Policy(mcp_git_roots=self.grant.mcp_git_roots),
                       replace(self.grant, mcp_git_roots=frozenset([str(self.root / "other")]))):
            with patch.object(adapter, "read_git") as reader:
                self.assertEqual(registry.available(policy), [])
                receipt = registry.call(tool.name, {}, policy, Budget())
                self.assertEqual(receipt.status, "denied")
                reader.assert_not_called()

    def test_budget_rejects_entire_batch_without_starting_server(self):
        registry = ToolRegistry()
        for tool in adapter.create_git_tools(self.root):
            registry.register(tool, Effect.MCP_GIT_READ, str(self.root))
        with patch.object(adapter, "read_git") as reader:
            receipts = registry.call_batch([dict(name="mcp_git_status", args={}, id=str(i)) for i in range(2)],
                                          self.grant, Budget(max_tools=1))
        self.assertTrue(all(r.status == "denied" for r in receipts))
        reader.assert_not_called()

    def test_allowlist_and_static_schemas_precede_subprocess(self):
        with patch.object(adapter, "exchange") as exchange:
            for name, arguments in (("git_commit", {}), ("git_status", {"repo_path": "elsewhere"}),
                                    ("git_log", {"max_count": 21}), ("git_diff_staged", {"context_lines": -1}),
                                    ("git_log", {"max_count": True}), ("git_status", {"_name": "git_reset"})):
                with self.subTest(name=name, arguments=arguments), self.assertRaises(ValueError):
                    adapter.read_git(self.root, self.profile, name, arguments)
            exchange.assert_not_called()
        self.assertEqual({t.name for t in adapter.create_git_tools(self.root)},
                         {"mcp_" + name for name in adapter.ALLOWED_TOOLS})

    def test_host_configuration_cannot_add_commands_or_write_tools(self):
        original = json.loads(adapter.CONFIG_PATH.read_text())
        config = self.root / "config.json"
        for change in (lambda d: d["servers"]["git"].update(command="powershell"),
                       lambda d: d["servers"]["git"].update(tools=["git_commit"]),
                       lambda d: d["servers"].update(other={}),
                       lambda d: d["servers"]["git"].update(timeout_seconds=999),
                       lambda d: d["servers"]["git"].update(profile="remote")):
            data = json.loads(json.dumps(original))
            change(data)
            config.write_text(json.dumps(data))
            with self.assertRaises(ValueError):
                adapter.load_profile(config)
        original["servers"]["git"]["enabled"] = False
        config.write_text(json.dumps(original))
        self.assertIsNone(adapter.load_profile(config))

    def test_worktree_and_external_object_store_are_refused(self):
        (self.root / ".git").rmdir()
        (self.root / ".git").write_text("gitdir: elsewhere")
        with self.assertRaises(ValueError):
            adapter.repository_root(self.root)
        (self.root / ".git").unlink()
        alternates = self.root / ".git/objects/info/alternates"
        alternates.parent.mkdir(parents=True)
        alternates.write_text("elsewhere")
        with self.assertRaises(ValueError):
            adapter.repository_root(self.root)

    def test_environment_isolated_from_credentials_and_git_overrides(self):
        with patch.dict(os.environ, {"GIT_CONFIG_COUNT": "99", "GIT_SSH_COMMAND": "bad",
                                     "PYTHONPATH": "bad", "SECRET_TOKEN": "secret", "HTTPS_PROXY": "bad"}):
            parameters = adapter.server_parameters(self.root)
        for key in ("GIT_SSH_COMMAND", "PYTHONPATH", "SECRET_TOKEN", "HTTPS_PROXY"):
            self.assertNotIn(key, parameters.env)
        self.assertEqual(parameters.env["GIT_CONFIG_COUNT"], "1")
        self.assertEqual(parameters.env["GIT_CONFIG_VALUE_0"], str(self.root))
        self.assertEqual(parameters.args[:3], ["-I", "-m", "mcp_server_git"])
        self.assertNotEqual(Path(parameters.cwd), self.root)

    def test_schema_references_cannot_fetch_external_urls(self):
        with self.assertRaises(ValueError):
            adapter.validate_schema({"$ref": "https://example.com/schema"}, {})
        with self.assertRaises(ValueError):
            adapter.validate_schema({"$dynamicRef": "file:///secret"}, {})
        adapter.validate_schema({"type": "object", "properties": {"count": {"type": "integer"}}}, {"count": 2})

    def test_output_excerpts_and_server_errors_have_explicit_receipts(self):
        result = SimpleNamespace(content=[SimpleNamespace(type="text", text="x" * 500)], is_error=False)
        with patch.object(adapter, "exchange", new=AsyncMock(return_value=result)) as exchange:
            text, artifact = adapter.read_git(self.root, replace(self.profile, max_output_chars=256), "git_status", {})
        self.assertTrue(artifact["truncated"])
        self.assertTrue(artifact["ok"])
        self.assertIn("truncated", text)
        self.assertEqual(exchange.call_args.args[2], {"repo_path": str(self.root)})
        result.is_error = True
        with patch.object(adapter, "exchange", new=AsyncMock(return_value=result)):
            self.assertFalse(adapter.read_git(self.root, self.profile, "git_status", {})[1]["ok"])
        result.is_error = False
        result.content = [SimpleNamespace(type="resource_link")]
        with patch.object(adapter, "exchange", new=AsyncMock(return_value=result)):
            self.assertFalse(adapter.read_git(self.root, self.profile, "git_status", {})[1]["ok"])

    def test_changed_dependency_version_is_refused(self):
        with patch.object(adapter, "version", return_value="unreviewed"), patch.object(adapter, "exchange") as exchange:
            with self.assertRaises(ValueError):
                adapter.read_git(self.root, self.profile, "git_status", {})
            exchange.assert_not_called()

    def test_coordinator_denies_without_model_or_server(self):
        model = Mock()
        with patch.object(adapter, "create_git_tools") as factory:
            result = run_task("git status", model, project={"root_path": str(self.root)}, policy=Policy(), capability='inspect_git')
        self.assertEqual(result.status, "needs_permission")
        self.assertEqual(result.model_calls, 0)
        factory.assert_not_called()
        model.invoke.assert_not_called()
        self.assertEqual(choose_capability("git status then push"), "general")

    def test_wrapper_schema_cannot_override_bound_tool(self):
        tool = adapter.create_git_tools(self.root)[0]
        with patch.object(adapter, "read_git") as reader, self.assertRaises(ValueError):
            tool.invoke({"_name": "git_commit"})
        reader.assert_not_called()


class ExchangeTests(unittest.IsolatedAsyncioTestCase):
    async def test_real_unresponsive_stdio_process_is_terminated_on_timeout(self):
        from mcp import StdioServerParameters
        from mcp.client import stdio
        processes = []
        create = stdio._create_platform_compatible_process
        async def record(**arguments):
            process = await create(**arguments)
            processes.append(process)
            return process
        parameters = StdioServerParameters(command=sys.executable,
            args=["-I", "-c", "import time; time.sleep(60)"])
        with patch.object(stdio, "_create_platform_compatible_process", side_effect=record), self.assertRaises(TimeoutError):
            await adapter.exchange(parameters, "git_status", {}, adapter.GitProfile(timeout_seconds=2))
        self.assertEqual(len(processes), 1)
        self.assertIsNotNone(processes[0].returncode)

    async def test_timeout_exits_client_context(self):
        from mcp import Client
        client = AsyncMock(spec=Client)
        client.__aenter__.return_value = client
        async def slow():
            await asyncio.sleep(30)
        client.list_tools.side_effect = slow
        with patch("mcp.Client", return_value=client), self.assertRaises(TimeoutError):
            await adapter.exchange(None, "git_status", {}, adapter.GitProfile(timeout_seconds=1))
        client.__aexit__.assert_awaited_once()
        client.call_tool.assert_not_called()

    async def test_discovery_does_not_authorise_unlisted_tools(self):
        from mcp import Client
        client = AsyncMock(spec=Client)
        client.__aenter__.return_value = client
        client.list_tools.return_value = SimpleNamespace(tools=[SimpleNamespace(name="git_commit")])
        with patch("mcp.Client", return_value=client), self.assertRaises(ValueError):
            await adapter.exchange(None, "git_status", {}, adapter.GitProfile())
        client.call_tool.assert_not_called()


class RealGitServerTests(unittest.TestCase):
    def test_genuine_git_server_reads_without_changing_repository(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            executable = shutil.which("git")
            def git(*args):
                return subprocess.run([executable, "-c", "safe.directory=" + str(root), "-C", str(root), *args],
                    check=True, capture_output=True, text=True, timeout=15).stdout
            git("init")
            path = root / "sample.txt"
            path.write_text("original\n", encoding="utf-8")
            git("add", "sample.txt")
            git("-c", "user.name=Jarvis fixture", "-c", "user.email=fixture@example.invalid", "commit", "-m", "Initial fixture")
            path.write_text("staged change\n", encoding="utf-8")
            git("add", "sample.txt")
            path.write_text("unstaged change\n", encoding="utf-8")
            marker = root / "unexpected-execution"
            git("config", "diff.external", f'cmd /c echo unsafe > "{marker}"')
            git("config", "core.fsmonitor", f'cmd /c echo unsafe > "{marker}"')
            before = {name: (root / name).read_bytes() for name in ("sample.txt", ".git/index", ".git/HEAD", ".git/config")}
            project = {"root_path": str(root)}
            policy = Policy(project_read_roots=frozenset([str(root)]), mcp_git_roots=frozenset([str(root)]))
            result = run_task("Inspect repository", Mock(), project=project, policy=policy, git_view="overview")
            self.assertEqual(result.status, "completed", result.text)
            self.assertEqual(result.verification, "git_evidence")
            self.assertEqual((result.model_calls, result.tool_calls), (0, 4))
            self.assertIn("unstaged change", result.text)
            self.assertIn("staged change", result.text)
            self.assertIn("Initial fixture", result.text)
            self.assertFalse(marker.exists())
            self.assertEqual(before, {name: (root / name).read_bytes() for name in before})
            registry = ToolRegistry()
            for tool in adapter.create_git_tools(root):
                registry.register(tool, Effect.MCP_GIT_READ, str(root))
            with patch.object(adapter, "exchange") as exchange:
                denied = registry.call("mcp_git_commit", {"message": "unauthorised"}, policy, Budget())
            self.assertEqual(denied.status, "denied")
            exchange.assert_not_called()


if __name__ == "__main__":
    unittest.main()
