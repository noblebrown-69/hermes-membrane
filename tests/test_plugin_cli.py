import io
import json
import os
import re
import subprocess
import sys
import unittest
from contextlib import redirect_stdout, redirect_stderr
from pathlib import Path

from helpers import CLEAN, ROOT, FakeHindsight, TmpCase, cli, pkg, tools


class FakeCtx:
    def __init__(self, settings=None):
        self.tools, self.commands, self.cli = {}, {}, {}
        self.settings = settings or {}

    def register_tool(self, name, toolset, schema, handler, **kw):
        self.tools[name] = (toolset, schema, handler)

    def register_command(self, name, handler, **kw):
        self.commands[name] = handler

    def register_cli_command(self, name, **kw):
        self.cli[name] = kw

    def get_config(self, key, default=None):
        return self.settings.get(key, default)


def manifest_tools():
    text = (ROOT / "plugin.yaml").read_text()
    block = text.split("provides_tools:")[1].split("provides_hooks:")[0]
    return re.findall(r"-\s+(\w+)", block)


class PluginTests(TmpCase):
    def setUp(self):
        super().setUp()
        self.fake = FakeHindsight()
        tools._client_factory = lambda cfg: self.fake
        self.ctx = FakeCtx({"base_dir": str(self.base)})
        pkg.register(self.ctx)

    def tearDown(self):
        tools._client_factory = None
        tools._config_getter = None
        super().tearDown()

    def test_registers_exactly_the_manifest_tools(self):
        self.assertEqual(sorted(self.ctx.tools), sorted(manifest_tools()))
        self.assertEqual(len(self.ctx.tools), 4)
        for toolset, schema, _ in self.ctx.tools.values():
            self.assertEqual(toolset, "membrane")
            self.assertFalse(schema["parameters"]["additionalProperties"])
        self.assertIn("membrane", self.ctx.commands)
        self.assertIn("membrane", self.ctx.cli)

    def test_ingest_tool_via_hermes_dict_call(self):
        self.note("ops.md", CLEAN)
        handler = self.ctx.tools["membrane_ingest"][2]
        out = json.loads(handler({"dry_run": True}, task_id="t1"))
        self.assertEqual(out["counts"]["would_retain"], 1)
        out = json.loads(handler({}))
        self.assertEqual(out["counts"]["retained"], 1)
        self.assertEqual(len(self.fake.retained), 1)

    def test_export_status_check_tools_return_json(self):
        for name in ("membrane_export_digest", "membrane_status", "membrane_check_hindsight"):
            out = json.loads(self.ctx.tools[name][2]({}))
            self.assertIn("ok", out, name)
        self.assertTrue((self.base / "hermes-digest" / "latest.md").exists())

    def test_config_error_becomes_json_error(self):
        tools._config_getter = {"base_dir": str(self.base), "shared_bank": "BAD BANK"}.get
        out = json.loads(self.ctx.tools["membrane_status"][2]({}))
        self.assertFalse(out["ok"])
        self.assertIn("config", out["error"])

    def test_slash_command(self):
        self.note("ops.md", CLEAN)
        out = self.ctx.commands["membrane"]("ingest --dry-run")
        self.assertIn("would_retain", out)
        self.assertIn("Unknown subcommand", self.ctx.commands["membrane"]("bogus"))
        self.assertIn("counts", self.ctx.commands["membrane"]("status"))


class CliTests(TmpCase):
    def setUp(self):
        super().setUp()
        self.fake = FakeHindsight()
        tools._client_factory = lambda cfg: self.fake

    def tearDown(self):
        tools._client_factory = None
        super().tearDown()

    def run_cli(self, *argv):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = cli.main(list(argv))
        return code, out.getvalue(), err.getvalue()

    def test_sync_json(self):
        self.note("ops.md", CLEAN)
        code, out, _ = self.run_cli("sync", "--json", "--base-dir", str(self.base))
        self.assertEqual(code, 0)
        data = json.loads(out)
        self.assertEqual(data["ingest"]["counts"]["retained"], 1)
        self.assertTrue(data["export"]["ok"])

    def test_dry_run_human_output(self):
        self.note("bad.md", "password: x")
        code, out, _ = self.run_cli("ingest", "--dry-run", "--base-dir", str(self.base))
        self.assertEqual(code, 0)
        self.assertIn("rejected", out)
        self.assertTrue((self.base / "inbox" / "bad.md").exists())

    def test_config_error_exit_2(self):
        code, _, err = self.run_cli("status", "--bank", "Not Valid", "--base-dir", str(self.base))
        self.assertEqual(code, 2)
        self.assertIn("config error", err)

    def test_check_exit_1_when_unwired(self):
        env_home = self.tmp / "hermes"
        os.environ["HERMES_HOME"] = str(env_home)
        try:
            code, out, _ = self.run_cli("check", "--base-dir", str(self.base))
        finally:
            os.environ.pop("HERMES_HOME", None)
        self.assertEqual(code, 1)
        self.assertIn("recall_additional_banks", out)

    def test_runs_as_standalone_script(self):
        env = {k: v for k, v in os.environ.items() if not k.startswith("MEMBRANE_")}
        r = subprocess.run([sys.executable, str(ROOT / "membrane-cli.py"), "ingest", "--dry-run", "--json",
                            "--base-dir", str(self.base)], capture_output=True, text=True, env=env, timeout=60)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertTrue(json.loads(r.stdout)["dry_run"])

    def test_runs_as_python_m(self):
        env = {k: v for k, v in os.environ.items() if not k.startswith("MEMBRANE_")}
        r = subprocess.run([sys.executable, "-m", "hermes_membrane", "ingest", "--dry-run", "--json",
                            "--base-dir", str(self.base)], capture_output=True, text=True, env=env,
                           cwd=str(ROOT), timeout=60)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertTrue(json.loads(r.stdout)["dry_run"])


class RepoHygiene(unittest.TestCase):
    def test_stdlib_only(self):
        allowed_local = {"hermes_membrane"}
        for py in [*ROOT.glob("*.py"), *(ROOT / "hermes_membrane").glob("*.py")]:
            for m in re.findall(r"^\s*(?:from|import)\s+([A-Za-z_][\w]*)", py.read_text(), re.M):
                if m in allowed_local or m in {"__future__", "hermes_constants", "agent"} or py.parent.name == "dashboard":
                    continue
                self.assertIn(m, sys.stdlib_module_names, f"{py.name}: {m}")

    def test_no_python_dependencies_declared(self):
        self.assertIn("python_dependencies: []", (ROOT / "plugin.yaml").read_text())


if __name__ == "__main__":
    unittest.main()
