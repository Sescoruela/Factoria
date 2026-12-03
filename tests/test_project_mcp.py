import json
from pathlib import Path
import subprocess
import tempfile
import tomllib
import unittest

from factoria.application.projects.mcp import manage_project_mcp


class ProjectMcpTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        subprocess.run(["git", "init", "-q", str(self.root)], check=True)

    def invoke(self, provider, action, **data):
        return manage_project_mcp(self.root, provider, {"action": action, **data})

    def test_codex_imports_multiple_transports_and_toggles_only_the_selected_server(self):
        project_config = self.root / ".codex/config.toml"
        project_config.parent.mkdir()
        original = 'model = "example"\n\n[mcp_servers.manual]\nurl = "https://example.com/manual"\n'
        project_config.write_text(original, encoding="utf-8")
        current = self.invoke("codex", "list")
        result = self.invoke(
            "codex", "import", revision=current["revision"],
            source='''[mcp_servers.docs]
url = "https://example.com/mcp"
enabled = true
[mcp_servers.local]
command = "node"
args = ["local.mjs"]
''',
        )
        parsed = tomllib.loads(project_config.read_text(encoding="utf-8"))
        self.assertFalse(parsed["mcp_servers"]["docs"]["enabled"])
        self.assertFalse(parsed["mcp_servers"]["local"]["enabled"])
        self.assertTrue(project_config.read_text(encoding="utf-8").startswith(original))
        self.invoke("codex", "toggle", revision=result["revision"], name="docs", enabled=True)
        parsed = tomllib.loads(project_config.read_text(encoding="utf-8"))
        self.assertTrue(parsed["mcp_servers"]["docs"]["enabled"])
        self.assertFalse(parsed["mcp_servers"]["local"]["enabled"])
        self.assertEqual(parsed["mcp_servers"]["manual"]["url"], "https://example.com/manual")
        ignored = subprocess.run(
            ["git", "-C", str(self.root), "check-ignore", ".codex/config.toml"], capture_output=True
        )
        self.assertEqual(ignored.returncode, 0)
        with self.assertRaisesRegex(ValueError, "cambió"):
            self.invoke("codex", "toggle", revision=result["revision"], name="docs", enabled=False)

    def test_opencode_preserves_other_settings_and_persists_both_states(self):
        target = self.root / "opencode.json"
        target.write_text('{"model":"example","mcp":{"timeout":2500}}', encoding="utf-8")
        current = self.invoke("opencode", "list")
        result = self.invoke(
            "opencode", "import", revision=current["revision"],
            source='{"mcpServers":{"docs":{"url":"https://example.com/mcp"}}}',
        )
        self.assertFalse(result["servers"][0]["enabled"])
        for enabled in (True, False):
            result = self.invoke(
                "opencode", "toggle", revision=result["revision"], name="docs", enabled=enabled,
            )
            data = json.loads(target.read_text(encoding="utf-8"))
            self.assertEqual(data["model"], "example")
            self.assertEqual(data["mcp"]["timeout"], 2500)
            self.assertEqual(data["mcp"]["servers"]["docs"]["disabled"], not enabled)

    def test_invalid_multi_import_changes_nothing(self):
        current = self.invoke("codex", "list")
        with self.assertRaisesRegex(ValueError, "credenciales"):
            self.invoke(
                "codex", "import", revision=current["revision"],
                source='{"valid":{"url":"https://example.com"},"invalid":{"url":"https://example.com/?token=demo"}}',
            )
        self.assertFalse((self.root / ".codex/config.toml").exists())
