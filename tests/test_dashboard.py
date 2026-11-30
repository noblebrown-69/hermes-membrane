"""Dashboard backend, metrics and static page tests (synthetic temp folders only)."""
import importlib.util
import json
import re
import sys
import types
import unittest
from pathlib import Path
from unittest import mock

from helpers import CLEAN, ROOT, FakeHindsight, TmpCase, bridge, fake_class

DASH = ROOT / "dashboard"

try:
    import fastapi  # noqa: F401
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    HAVE_FASTAPI = True
except Exception:  # pragma: no cover - plain python without the dashboard stack
    HAVE_FASTAPI = False


def _stub_fastapi():
    """Tiny stand-in so route functions can be called directly without FastAPI."""
    fa = types.ModuleType("fastapi")

    class HTTPException(Exception):
        def __init__(self, status_code, detail=None):
            super().__init__(detail)
            self.status_code, self.detail = status_code, detail

    class APIRouter:
        def __init__(self):
            self.routes = {}

        def _reg(self, method, path):
            def deco(fn):
                self.routes[(method, path)] = fn
                return fn
            return deco

        def get(self, path, **kw):
            return self._reg("GET", path)

        def post(self, path, **kw):
            return self._reg("POST", path)

    class FileResponse:
        def __init__(self, path, media_type=None, **kw):
            self.path, self.media_type = Path(path), media_type

    fa.APIRouter, fa.HTTPException = APIRouter, HTTPException
    resp = types.ModuleType("fastapi.responses")
    resp.FileResponse = FileResponse
    fa.responses = resp
    return {"fastapi": fa, "fastapi.responses": resp}


class DashboardCase(TmpCase):
    def setUp(self):
        super().setUp()
        self.settings = {"base_dir": str(self.base), "shared_bank": "shared-memory"}
        hc = types.ModuleType("hermes_cli.config")
        hc.load_config_readonly = lambda: {"plugins": {"entries": {"membrane": {"settings": self.settings}}}}
        parent = types.ModuleType("hermes_cli")
        parent.config = hc
        mods = {"hermes_cli": parent, "hermes_cli.config": hc}
        if not HAVE_FASTAPI:
            mods.update(_stub_fastapi())
        self._patch = mock.patch.dict(sys.modules, mods)
        self._patch.start()
        spec = importlib.util.spec_from_file_location("membrane_dash_api_under_test", DASH / "plugin_api.py")
        self.api = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(self.api)
        self.home = self.tmp / "hermes"
        Fake = fake_class(sys.modules[self.api.plugin_tools.__name__.rsplit(".", 1)[0] + ".client"])
        self.fake = Fake(banks={"shared-memory": 5},
                                  memories={"shared-memory": [{"text": "Build cache resized to 8 GB.",
                                                               "created_at": "2030-01-02T10:00:00Z"}]})
        self.api.plugin_tools._client_factory = lambda cfg: self.fake
        self._env = mock.patch.dict("os.environ", {"HERMES_HOME": str(self.home)})
        self._env.start()

    def tearDown(self):
        self.api.plugin_tools._client_factory = None
        self._env.stop()
        self._patch.stop()
        super().tearDown()

    def wire(self, name, banks):
        p = (self.home / "profiles" / name if name else self.home) / "hindsight" / "config.json"
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps({"bank_id": name or "main", "recall_additional_banks": banks}))


class DashboardRoutes(DashboardCase):
    def test_overview_status_wiring_and_metrics(self):
        self.wire(None, ["shared-memory"])
        self.wire("coder", ["shared-memory"])
        self.wire("writer", [])
        self.note("a.md", CLEAN)
        (self.base / "rejected" / "x.md").write_text("x")
        (self.base / "rejected" / "x.md.reason.txt").write_text("secrets\n")
        (self.base / "rejected" / "y.md.reason.txt").write_text("parse-error: Expecting value\n")
        o = self.api.overview()
        self.assertTrue(o["ok"])
        self.assertEqual(o["hindsight"], {**o["hindsight"], "reachable": True, "api_version": "1.3.0", "fact_count": 5})
        self.assertEqual(o["wiring"]["profiles"]["wired"], ["coder", "default"])
        self.assertEqual(o["wiring"]["profiles"]["unwired"], ["writer"])
        self.assertEqual(o["folders"]["counts"]["inbox"], 1)
        self.assertEqual(o["metrics"]["rejected_by_category"], {"parse-error": 1, "secrets": 1})
        self.assertEqual(o["config"]["shared_bank"], "shared-memory")
        self.assertNotIn("api_key", json.dumps(o))

    def test_overview_reads_plugin_settings(self):
        self.settings["shared_bank"] = "team-shared"
        self.fake.write_bank = "team-shared"
        self.fake.read_banks = ("team-shared",)
        self.assertEqual(self.api.overview()["config"]["shared_bank"], "team-shared")

    def test_bad_settings_are_a_400(self):
        self.settings["shared_bank"] = "Not Valid"
        with self.assertRaises(Exception) as ctx:
            self.api.overview()
        self.assertEqual(getattr(ctx.exception, "status_code", None), 400)

    def test_dry_run_writes_nothing(self):
        self.note("ok.md", CLEAN)
        self.note("bad.md", "password: hunter2")
        r = self.api.dry_run()
        self.assertTrue(r["ok"] and r["dry_run"])
        self.assertEqual(r["ingest"]["counts"]["would_retain"], 1)
        self.assertEqual(r["ingest"]["counts"]["rejected"], 1)
        self.assertIn("membrane-digest", r["export"]["preview"])
        self.assertEqual(self.fake.retained, [])
        self.assertTrue((self.base / "inbox" / "bad.md").exists())
        self.assertFalse((self.base / "hermes-digest" / "latest.md").exists())
        self.assertFalse(any(m in ("PUT", "POST") for m, _ in self.fake.calls))

    def test_dry_run_and_overview_on_missing_base_dir_create_nothing(self):
        missing = self.tmp / "fresh" / "Shared-Memory"
        self.settings["base_dir"] = str(missing)
        r = self.api.dry_run()
        self.assertTrue(r["ok"] and r["dry_run"])
        self.assertIn("membrane-digest", r["export"]["preview"])
        o = self.api.overview()
        self.assertFalse(o["folders"]["exist"])
        self.assertIs(missing.exists(), False)
        self.assertIs(missing.parent.exists(), False)

    def test_dry_run_when_hindsight_down(self):
        self.fake.down = True
        r = self.api.dry_run()
        self.assertEqual(len(r["export"]["warnings"]), 1)

    def test_banner_served_from_assets(self):
        resp = self.api.banner()
        path = Path(getattr(resp, "path", ""))
        self.assertEqual(path.resolve(), (ROOT / "assets" / "banner.png").resolve())
        self.assertEqual(getattr(resp, "media_type", None), "image/png")

    def test_banner_missing_is_404(self):
        self.api.BANNER_PATH = self.tmp / "nope.png"
        with self.assertRaises(Exception) as ctx:
            self.api.banner()
        self.assertEqual(getattr(ctx.exception, "status_code", None), 404)

    def test_health(self):
        h = self.api.health()
        self.assertTrue(h["ok"])
        self.assertEqual(h["plugin"], "membrane")


@unittest.skipUnless(HAVE_FASTAPI, "FastAPI not installed (the Hermes dashboard venv has it)")
class DashboardHTTP(DashboardCase):
    def setUp(self):
        super().setUp()
        app = FastAPI()
        app.include_router(self.api.router, prefix="/api/plugins/membrane")
        self.client = TestClient(app)

    def test_http_routes(self):
        self.wire(None, ["shared-memory"])
        self.assertEqual(self.client.get("/api/plugins/membrane/overview").status_code, 200)
        self.assertEqual(self.client.post("/api/plugins/membrane/dry-run").json()["dry_run"], True)
        b = self.client.get("/api/plugins/membrane/banner")
        self.assertEqual(b.status_code, 200)
        self.assertEqual(b.headers["content-type"], "image/png")
        self.assertEqual(b.content, (ROOT / "assets" / "banner.png").read_bytes())
        self.assertEqual(self.client.get("/api/plugins/membrane/health").json()["version"], "0.1.3")

    def test_no_write_routes_exposed(self):
        methods = {(sorted(r.methods)[0], r.path) for r in self.api.router.routes}
        self.assertEqual(methods, {("GET", "/overview"), ("POST", "/dry-run"), ("GET", "/banner"), ("GET", "/health")})


class DashboardStatic(unittest.TestCase):
    def test_manifest_points_at_real_files(self):
        m = json.loads((DASH / "manifest.json").read_text())
        self.assertEqual(m["name"], "membrane")
        for key in ("entry", "css", "api"):
            self.assertTrue((DASH / m[key]).is_file(), key)
        self.assertEqual(m["version"], re.search(r"(?m)^version:\s*(\S+)", (ROOT / "plugin.yaml").read_text()).group(1))

    def test_page_registers_and_stays_inside_the_sdk(self):
        js = (DASH / "dist" / "index.js").read_text()
        self.assertIn('window.__HERMES_PLUGINS__.register("membrane"', js)
        for bad in ("eval(", "new Function", "import(", "http://", "https://", "document.body", "data-slot",
                    "innerHTML"):
            self.assertNotIn(bad, js, bad)
        used = set(re.findall(r'API \+ "(/[a-z-]+)"', js))
        self.assertEqual(used, {"/overview", "/dry-run", "/banner"})

    def test_css_is_scoped_and_local(self):
        css = (DASH / "dist" / "style.css").read_text()
        self.assertNotIn("@import", css)
        self.assertNotIn("url(", css)
        selectors = re.findall(r"(?m)^([^\s@}/][^{]*)\{", css)
        for sel in selectors:
            for part in sel.split(","):
                part = part.strip()
                if part and not part.startswith(("from", "to", "50%")):
                    self.assertIn("membrane", part, part)

    def test_assets_dimensions(self):
        import struct

        def png_size(p):
            b = p.read_bytes()[:24]
            self.assertEqual(b[:8], b"\x89PNG\r\n\x1a\n")
            return struct.unpack(">II", b[16:24])

        self.assertEqual(png_size(ROOT / "assets" / "banner.png"), (1200, 600))
        self.assertEqual(png_size(ROOT / "assets" / "screenshot-dashboard.png"), (1280, 720))
        self.assertEqual(png_size(ROOT / "assets" / "architecture.png"), (1200, 600))


class MetricsUnit(TmpCase):
    def test_reason_categories_normalised(self):
        for reason, cat in (("secrets", "secrets"), ("parse-error: bad json", "parse-error"),
                            ("too-large (>100 bytes)", "too-large"), ("invalid-sensitivity:P2", "invalid-sensitivity"),
                            ("unsafe-path:symlink", "unsafe-path:symlink"), ("", "unknown")):
            self.assertEqual(bridge._reason_category(reason), cat)

    def test_metrics_digest_and_last_sync(self):
        bridge.ingest(self.cfg, FakeHindsight()) if self.note("a.md", CLEAN) else None
        bridge.export_digest(self.cfg, FakeHindsight(memories={"shared-memory": [{"text": "Cache is 8 GB."}]}))
        m = bridge.metrics(self.cfg)
        self.assertTrue(m["digest"]["exists"] and m["digest"]["fresh"])
        self.assertEqual(m["digest"]["facts"], 1)
        self.assertIsNotNone(m["last_sync"])
        self.assertEqual(m["notes_shared_total"], 1)

    def test_metrics_on_empty_folder(self):
        m = bridge.metrics(config_empty(self.tmp))
        self.assertEqual(m["rejected_by_category"], {})
        self.assertFalse(m["digest"]["exists"])
        self.assertIsNone(m["last_sync"])


def config_empty(tmp):
    from helpers import config
    return config.load_config(overrides={"base_dir": str(tmp / "nowhere")}, environ={})


if __name__ == "__main__":
    unittest.main()
