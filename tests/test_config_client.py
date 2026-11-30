import json
import threading
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

from helpers import client_mod, config


class ConfigTests(unittest.TestCase):
    def test_generic_defaults(self):
        c = config.load_config(environ={})
        self.assertEqual(c.shared_bank, "shared-memory")
        self.assertEqual(c.base_dir, Path.home() / "Shared-Memory")
        self.assertEqual(c.hindsight_url, "http://127.0.0.1:8888")
        self.assertEqual(c.export_banks, ())

    def test_env_overrides(self):
        c = config.load_config(environ={"MEMBRANE_SHARED_BANK": "team-shared",
                                        "MEMBRANE_EXPORT_BANKS": "alpha, beta",
                                        "MEMBRANE_PER_BANK_LIMIT": "5"})
        self.assertEqual((c.shared_bank, c.export_banks, c.per_bank_limit), ("team-shared", ("alpha", "beta"), 5))

    def test_plugin_settings_then_overrides(self):
        settings = {"shared_bank": "from-settings", "export_banks": ["one"], "base_dir": "~/X"}
        c = config.load_config(getter=settings.get, overrides={"shared_bank": "from-flag"}, environ={})
        self.assertEqual(c.shared_bank, "from-flag")
        self.assertEqual(c.export_banks, ("one",))
        self.assertTrue(str(c.base_dir).endswith("/X"))

    def test_invalid_values_rejected(self):
        for bad in ({"shared_bank": "Bad Bank!"}, {"hindsight_url": "ftp://x"}, {"per_bank_limit": 0},
                    {"export_banks": ["../etc"]}):
            with self.assertRaises(config.ConfigError, msg=bad):
                config.load_config(overrides=bad, environ={})

    def test_profile_settings_beat_env(self):
        # One gateway, several profiles: the launch env must not override a profile's own settings.
        env = {"MEMBRANE_SHARED_BANK": "from-env", "MEMBRANE_PER_BANK_LIMIT": "5"}
        settings = {"shared_bank": "from-profile"}
        c = config.load_config(getter=settings.get, environ=env)
        self.assertEqual(c.shared_bank, "from-profile")
        self.assertEqual(c.per_bank_limit, 5)  # env still fills keys the profile leaves unset
        c = config.load_config(getter=settings.get, overrides={"shared_bank": "from-flag"}, environ=env)
        self.assertEqual(c.shared_bank, "from-flag")

    def test_shared_bank_dropped_from_read_only_list(self):
        c = config.load_config(overrides={"export_banks": ["shared-memory", "x"]}, environ={})
        self.assertEqual(c.export_banks, ("x",))


class _Handler(BaseHTTPRequestHandler):
    log = []

    def log_message(self, *a):
        pass

    def _send(self, code, body):
        raw = json.dumps(body).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def do_GET(self):
        _Handler.log.append(("GET", self.path, self.headers.get("Authorization")))
        if self.path.startswith("/v1/default/banks?"):
            return self._send(200, {"banks": [{"bank_id": "existing", "fact_count": 3}]})
        if self.path == "/health":
            return self._send(200, {"status": "healthy"})
        return self._send(404, {"detail": "nope"})

    def _body(self):
        n = int(self.headers.get("Content-Length") or 0)
        return json.loads(self.rfile.read(n) or b"{}")

    def do_PUT(self):
        _Handler.log.append(("PUT", self.path, self._body()))
        self._send(201, {"ok": True})

    def do_POST(self):
        body = self._body()
        _Handler.log.append(("POST", self.path, body))
        if "boom" in self.path:
            return self._send(500, {"detail": "boom"})
        self._send(200, {"success": True, "operation_id": body.get("operation_id")})


class _Redirector(BaseHTTPRequestHandler):
    """Answers every GET with a 302 to ``target`` (set per test)."""

    target = ""
    log = []

    def log_message(self, *a):
        pass

    def do_GET(self):
        _Redirector.log.append((self.path, self.headers.get("Authorization")))
        self.send_response(302)
        self.send_header("Location", _Redirector.target + self.path)
        self.send_header("Content-Length", "0")
        self.end_headers()


def _serve(handler):
    srv = HTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv


class RedirectTests(unittest.TestCase):
    """The API key must never follow a redirect to another origin."""

    def setUp(self):
        _Handler.log.clear()
        _Redirector.log.clear()
        self.api = _serve(_Handler)
        self.redirector = _serve(_Redirector)
        for srv in (self.api, self.redirector):
            self.addCleanup(srv.server_close)
            self.addCleanup(srv.shutdown)
        self.api_url = f"http://127.0.0.1:{self.api.server_port}"
        self.redir_url = f"http://127.0.0.1:{self.redirector.server_port}"

    def test_cross_origin_redirect_is_refused_and_key_not_sent(self):
        _Redirector.target = self.api_url  # same host, different port = different origin
        c = client_mod.HindsightClient(self.redir_url, "shared-memory", api_key="sekret-key")
        with self.assertRaises(client_mod.HindsightError) as ctx:
            c.health()
        self.assertIn("HTTP 302", str(ctx.exception))
        self.assertEqual(_Redirector.log, [("/health", "Bearer sekret-key")])
        self.assertEqual(_Handler.log, [])  # the other origin never saw a request, let alone the key

    def test_cross_host_redirect_is_refused(self):
        _Redirector.target = f"http://localhost:{self.redirector.server_port}"  # same port, other host
        c = client_mod.HindsightClient(self.redir_url, "shared-memory", api_key="sekret-key")
        with self.assertRaises(client_mod.HindsightError):
            c.health()
        self.assertEqual(len(_Redirector.log), 1)

    def test_scheme_change_is_refused(self):
        _Redirector.target = f"https://127.0.0.1:{self.redirector.server_port}"
        c = client_mod.HindsightClient(self.redir_url, "shared-memory", api_key="sekret-key")
        with self.assertRaises(client_mod.HindsightError):
            c.health()
        self.assertEqual(len(_Redirector.log), 1)

    def test_same_origin_redirect_is_followed(self):
        class Hop(BaseHTTPRequestHandler):
            seen = []

            def log_message(self, *a):
                pass

            def do_GET(self):
                Hop.seen.append((self.path, self.headers.get("Authorization")))
                if self.path == "/health":
                    self.send_response(307)
                    self.send_header("Location", "/health/live")
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                    return
                raw = b'{"status": "healthy"}'
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

        srv = _serve(Hop)
        self.addCleanup(srv.server_close)
        self.addCleanup(srv.shutdown)
        c = client_mod.HindsightClient(f"http://127.0.0.1:{srv.server_port}", "shared-memory", api_key="k")
        self.assertEqual(c.health(), {"status": "healthy"})
        self.assertEqual(Hop.seen, [("/health", "Bearer k"), ("/health/live", "Bearer k")])

    def test_origin_normalises_default_ports_and_case(self):
        o = client_mod._origin
        self.assertEqual(o("http://Example.com/x"), o("http://example.com:80/y"))
        self.assertEqual(o("https://h/x"), o("https://h:443/"))
        self.assertNotEqual(o("http://h/x"), o("https://h/x"))


class ClientTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.srv = HTTPServer(("127.0.0.1", 0), _Handler)
        cls.url = f"http://127.0.0.1:{cls.srv.server_port}"
        threading.Thread(target=cls.srv.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.srv.shutdown()

    def setUp(self):
        _Handler.log.clear()

    def test_refuses_writes_to_other_banks(self):
        c = client_mod.HindsightClient(self.url, "shared-memory")
        with self.assertRaises(client_mod.BankIsolationError):
            c.ensure_bank("agent-private")
        with self.assertRaises(client_mod.BankIsolationError):
            c.retain_async("agent-private", {"content": "x"}, "op")
        self.assertEqual(_Handler.log, [])

    def test_refuses_reads_outside_allowlist(self):
        c = client_mod.HindsightClient(self.url, "shared-memory", read_banks=["ok-bank"])
        with self.assertRaises(client_mod.BankIsolationError):
            c.list_memories("other")
        self.assertEqual(c.list_memories("ok-bank"), [])  # 404 -> empty

    def test_has_no_delete_surface(self):
        c = client_mod.HindsightClient(self.url, "shared-memory")
        self.assertFalse(any(n.startswith("delete") for n in dir(c)))

    def test_ensure_bank_creates_then_reports_existing(self):
        c = client_mod.HindsightClient(self.url, "shared-memory")
        self.assertEqual(c.ensure_bank("shared-memory"), "created")
        self.assertEqual(_Handler.log[-1][0], "PUT")
        c2 = client_mod.HindsightClient(self.url, "existing")
        self.assertEqual(c2.ensure_bank("existing"), "exists")

    def test_retain_is_async_with_operation_id(self):
        c = client_mod.HindsightClient(self.url, "shared-memory")
        out = c.retain_async("shared-memory", {"content": "fact"}, "op-1")
        self.assertEqual(out["operation_id"], "op-1")
        body = _Handler.log[-1][2]
        self.assertTrue(body["async"])
        self.assertEqual(body["operation_id"], "op-1")

    def test_http_error_and_unreachable(self):
        c = client_mod.HindsightClient(self.url, "boom")
        with self.assertRaises(client_mod.HindsightError):
            c.retain_async("boom", {"content": "x"}, "op")
        dead = client_mod.HindsightClient("http://127.0.0.1:9", "shared-memory", timeout=1)
        with self.assertRaises(client_mod.HindsightError):
            dead.health()

    def test_optional_bearer_header(self):
        client_mod.HindsightClient(self.url, "s", api_key="tkn").health()
        self.assertEqual(_Handler.log[-1][2], "Bearer tkn")
        client_mod.HindsightClient(self.url, "s").health()
        self.assertIsNone(_Handler.log[-1][2])


if __name__ == "__main__":
    unittest.main()
