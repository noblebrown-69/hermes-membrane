"""Shared test helpers: load the plugin as a package and fake Hindsight."""
from __future__ import annotations

import importlib.util
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PKG = "membrane_plugin_under_test"


def load_pkg():
    if PKG in sys.modules:
        return sys.modules[PKG]
    spec = importlib.util.spec_from_file_location(PKG, ROOT / "__init__.py",
                                                  submodule_search_locations=[str(ROOT)])
    mod = importlib.util.module_from_spec(spec)
    sys.modules[PKG] = mod
    spec.loader.exec_module(mod)
    return mod


pkg = load_pkg()
from importlib import import_module  # noqa: E402

_LIB = PKG + ".hermes_membrane"
scanner = import_module(_LIB + ".scanner")
config = import_module(_LIB + ".config")
client_mod = import_module(_LIB + ".client")
bridge = import_module(_LIB + ".bridge")
tools = import_module(_LIB + ".plugin_tools")
cli = import_module(_LIB + ".cli")


def fake_class(cm):
    class FakeHindsight(cm.HindsightClient):
        """Real client guards, in-memory transport."""

        def __init__(self, write_bank="shared-memory", read_banks=(), memories=None, banks=None,
                     fail_retain=False, down=False):
            super().__init__("http://127.0.0.1:1", write_bank, read_banks=read_banks)
            self.banks = dict(banks or {})
            self.memories = dict(memories or {})
            self.retained = []
            self.calls = []
            self.fail_retain = fail_retain
            self.down = down

        def request(self, method, path, body=None, timeout=None):
            self.calls.append((method, path))
            if self.down:
                raise cm.HindsightError(f"{method} {path} failed: connection refused")
            if path == "/health":
                return 200, {"status": "healthy"}
            if path == "/version":
                return 200, {"api_version": "1.3.0"}
            if path.startswith("/v1/default/banks?"):
                return 200, {"banks": [{"bank_id": b, "fact_count": n} for b, n in self.banks.items()]}
            if method == "PUT":
                bank = path.rsplit("/", 1)[1]
                self.banks[bank] = 0
                return 201, {"bank_id": bank}
            if method == "POST" and path.endswith("/memories"):
                if self.fail_retain:
                    raise cm.HindsightError("POST retain HTTP 500: boom")
                self.retained.append(body)
                return 200, {"success": True, "operation_id": body["operation_id"]}
            if "/memories/list" in path:
                bank = path.split("/banks/")[1].split("/")[0]
                return 200, {"items": self.memories.get(bank, [])}
            raise AssertionError(f"unexpected {method} {path}")
    return FakeHindsight


FakeHindsight = fake_class(client_mod)


class TmpCase(unittest.TestCase):
    def setUp(self):
        self._td = tempfile.TemporaryDirectory()
        self.tmp = Path(self._td.name)
        self.base = self.tmp / "Shared-Memory"
        self.cfg = config.load_config(overrides={"base_dir": str(self.base)}, environ={})
        bridge.ensure_layout(self.cfg)

    def tearDown(self):
        self._td.cleanup()

    def note(self, name, text):
        p = self.base / "inbox" / name
        p.write_text(text, encoding="utf-8")
        return p


CLEAN = """---
author: test-assistant
as_of: 2030-01-02T09:00:00+00:00
sensitivity: P0
---

On 2030-01-02 the memory server was upgraded to 1.3.0 with knowledge banks off.
The plugin series was promoted to 2.0.0 on all agents; verify reported 103 ok,
0 warn, 0 fail. No rollback was needed.
"""
