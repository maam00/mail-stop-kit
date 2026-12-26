import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from mail_stop.mcp_server import handle_message, serve_stdio
from test_ingest import FAKE_JPEG, make_informed_delivery_eml
from test_policy import EXAMPLES, HOUSEHOLD


class McpServerTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)

    def tearDown(self):
        self.temp.cleanup()

    def test_stdio_lifecycle_resources_prompts_and_error_handling(self):
        requests = [
            {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2024-11-05"}},
            {"jsonrpc": "2.0", "method": "notifications/initialized"},
            {"jsonrpc": "2.0", "id": 2, "method": "ping"},
            {"jsonrpc": "2.0", "id": 3, "method": "tools/list"},
            {"jsonrpc": "2.0", "id": 4, "method": "resources/list"},
            {"jsonrpc": "2.0", "id": 5, "method": "resources/read", "params": {"uri": "mail-stop://routes"}},
            {"jsonrpc": "2.0", "id": 6, "method": "prompts/get", "params": {"name": "daily-mail-triage", "arguments": {"workspace": "/tmp/ws"}}},
            {"jsonrpc": "2.0", "id": 7, "method": "unknown/method"},
        ]
        stdin = io.StringIO("\n".join(json.dumps(r) for r in requests) + "\n{bad json\n")
        stdout = io.StringIO()
        with patch("socket.socket", side_effect=AssertionError("Network forbidden")):
            code = serve_stdio(stdin, stdout)
        self.assertEqual(code, 0)

        responses = [json.loads(line) for line in stdout.getvalue().strip().splitlines()]
        # Notification produces no output, so 7 requests + 1 parse error = 8 responses.
        self.assertEqual(len(responses), 8)
        self.assertEqual(responses[0]["result"]["serverInfo"]["name"], "mail-stop-kit")
        self.assertEqual(responses[1]["result"], {})

        tool_names = [t["name"] for t in responses[2]["result"]["tools"]]
        self.assertEqual(len(tool_names), 13)
        self.assertIn("mail_stop_status", tool_names)
        self.assertIn("mail_stop_audit", tool_names)
        self.assertIn("mail_stop_execute_preview", tool_names)
        # Paid Lob send must never be exposed over MCP.
        self.assertFalse(any("lob" in name for name in tool_names))

        routes_payload = json.loads(responses[4]["result"]["contents"][0]["text"])
        self.assertGreaterEqual(len(routes_payload["routes"]), 50)

        self.assertIn("/tmp/ws", responses[5]["result"]["messages"][0]["content"]["text"])
        self.assertIn("mail_stop_brief", responses[5]["result"]["messages"][0]["content"]["text"])
        self.assertEqual(responses[6]["error"]["code"], -32601)
        self.assertEqual(responses[7]["error"]["code"], -32700)

    def test_mcp_tools_end_to_end_offline(self):
        ws = self.root / "ws"
        eml = self.root / "digest.eml"
        eml.write_bytes(make_informed_delivery_eml(mailpiece_bytes=(FAKE_JPEG,), include_ads=True))

        with patch("socket.socket", side_effect=AssertionError("Network forbidden")):
            # Ingest
            res = handle_message({
                "jsonrpc": "2.0", "id": 10, "method": "tools/call",
                "params": {"name": "mail_stop_ingest", "arguments": {"source_path": str(eml), "data_dir": str(ws)}},
            })
            ingest_out = json.loads(res["result"]["content"][0]["text"])
            self.assertEqual(ingest_out["added_count"], 1)

            # Search routes
            res = handle_message({
                "jsonrpc": "2.0", "id": 11, "method": "tools/call",
                "params": {"name": "mail_stop_search_routes", "arguments": {"query": "spectrum", "channel": "form"}},
            })
            search_out = json.loads(res["result"]["content"][0]["text"])
            self.assertEqual(search_out["count"], 1)
            self.assertEqual(search_out["routes"][0]["directory_id"], "spectrum")

            # Plan + Brief
            res = handle_message({
                "jsonrpc": "2.0", "id": 12, "method": "tools/call",
                "params": {"name": "mail_stop_brief", "arguments": {"household": HOUSEHOLD, "mail": EXAMPLES, "format": "markdown"}},
            })
            self.assertIn("# Physical Mail Brief", res["result"]["content"][0]["text"])

            # Prepare -> List -> Export -> Record -> Next
            ledger_dir = self.root / "ledger"
            res = handle_message({
                "jsonrpc": "2.0", "id": 13, "method": "tools/call",
                "params": {"name": "mail_stop_prepare", "arguments": {"household": HOUSEHOLD, "mail": EXAMPLES, "data_dir": str(ledger_dir)}},
            })
            draft_ids = json.loads(res["result"]["content"][0]["text"])["draft_ids"]
            self.assertEqual(len(draft_ids), 3)

            res = handle_message({
                "jsonrpc": "2.0", "id": 14, "method": "tools/call",
                "params": {"name": "mail_stop_export_draft", "arguments": {"data_dir": str(ledger_dir), "draft_id": draft_ids[0]}},
            })
            self.assertIn("DRAFT", res["result"]["content"][0]["text"])

            res = handle_message({
                "jsonrpc": "2.0", "id": 15, "method": "tools/call",
                "params": {
                    "name": "mail_stop_record_event",
                    "arguments": {
                        "data_dir": str(ledger_dir),
                        "draft_id": draft_ids[0],
                        "event": "submitted",
                        "source": "user_report",
                        "evidence": "Submitted through sender form",
                    },
                },
            })
            self.assertEqual(json.loads(res["result"]["content"][0]["text"])["summary"]["state"], "submission_recorded")

            res = handle_message({
                "jsonrpc": "2.0", "id": 16, "method": "tools/call",
                "params": {"name": "mail_stop_list_cases", "arguments": {"data_dir": str(ledger_dir)}},
            })
            self.assertEqual(len(json.loads(res["result"]["content"][0]["text"])), 3)

            # Invalid input returns structured isError instead of crashing.
            res = handle_message({
                "jsonrpc": "2.0", "id": 17, "method": "tools/call",
                "params": {"name": "mail_stop_plan", "arguments": {"household": {}, "mail": []}},
            })
            self.assertTrue(res["result"]["isError"])


if __name__ == "__main__":
    unittest.main()
