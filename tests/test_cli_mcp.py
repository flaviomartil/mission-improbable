"""Unit tests for CLI subcommands, HTML dossier generation, and MCP JSON-RPC 2.0 server."""

import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from mission_improbable.cli import main as cli_main
from mission_improbable.mcp_server import handle_jsonrpc_request


class CliAndMcpTests(unittest.TestCase):
    def test_cli_subcommands(self) -> None:
        self.assertEqual(cli_main(["--no-color", "doctor"]), 0)
        self.assertEqual(cli_main(["--no-color", "check"]), 0)
        self.assertEqual(cli_main(["--no-color", "plan"]), 0)
        self.assertEqual(cli_main(["--no-color", "simulate", "--trials", "30", "--seed", "7"]), 0)
        self.assertEqual(cli_main(["--no-color", "explain"]), 0)
        self.assertEqual(cli_main(["--no-color", "verify"]), 0)
        self.assertEqual(cli_main(["--no-color", "install-host", "claude"]), 0)

    def test_cli_demo_html_output(self) -> None:
        from mission_improbable.engine import build_demo_mission, run_and_repair_mission
        from mission_improbable.reports import format_report

        spec = build_demo_mission()
        res = run_and_repair_mission(spec, dry_run=True, inject_failures={"primary_api_ds": "checksum_mismatch"})
        html_doc = format_report(res, fmt="html")
        self.assertIn("Interactive RCPSP Gantt Timeline", html_doc)
        self.assertIn("Local Subgraph Repair (Plan-Diff)", html_doc)
        self.assertIn("mirror_local_ds", html_doc)

    def test_mcp_jsonrpc_lifecycle(self) -> None:
        init_resp = handle_jsonrpc_request({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}})
        self.assertIsNotNone(init_resp)
        assert init_resp is not None
        self.assertEqual(init_resp["result"]["serverInfo"]["name"], "mission-improbable")

        list_resp = handle_jsonrpc_request({"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}})
        assert list_resp is not None
        tool_names = [t["name"] for t in list_resp["result"]["tools"]]
        self.assertIn("mission_run", tool_names)
        self.assertIn("mission_plan", tool_names)

        call_resp = handle_jsonrpc_request(
            {
                "jsonrpc": "2.0",
                "id": 3,
                "method": "tools/call",
                "params": {
                    "name": "mission_run",
                    "arguments": {
                        "dry_run": True,
                        "inject_failure_step": "primary_api_ds",
                        "inject_failure_reason": "checksum_mismatch",
                    },
                },
            }
        )
        assert call_resp is not None
        self.assertFalse(call_resp["result"]["isError"])
        payload = json.loads(call_resp["result"]["content"][0]["text"])
        self.assertEqual(payload["status"], "REPAIRED_COMPLETED")


if __name__ == "__main__":
    unittest.main()
