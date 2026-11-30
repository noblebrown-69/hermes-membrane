"""Minimal stdlib client for the Hindsight HTTP API with strict bank isolation.

The client is bound to exactly one writable bank. It refuses to create,
retain into, or otherwise write any other bank, and it has no delete method.
Reads (list banks, list memories) are allowed for the shared bank and for the
explicit read-only allowlist only.
"""
from __future__ import annotations

import json
import urllib.error
import urllib.parse
import urllib.request
from typing import Any, Iterable

BANK_CREATE_BODY = {
    "reflect_mission": (
        "This bank holds curated, non-sensitive facts shared between cloud "
        "assistants and local Hermes agents through Hermes Membrane. Prefer "
        "durable facts over chatter. Never invent details."
    ),
    "retain_mission": (
        "Extract durable, non-sensitive operational facts from curated notes. "
        "Keep provenance (source, author, as_of, sensitivity). Do not retain "
        "secrets, medical, financial, contact or unpublished draft material."
    ),
    "retain_extraction_mode": "concise",
    "enable_observations": True,
}


class HindsightError(RuntimeError):
    pass


class BankIsolationError(HindsightError):
    """Raised when code asks the client to touch a bank it is not bound to."""


def _q(bank: str) -> str:
    return urllib.parse.quote(bank, safe="")


_DEFAULT_PORTS = {"http": 80, "https": 443}


def _origin(url: str) -> tuple[str, str, int | None]:
    parts = urllib.parse.urlsplit(url)
    scheme = parts.scheme.lower()
    return scheme, (parts.hostname or "").lower(), parts.port or _DEFAULT_PORTS.get(scheme)


class _SameOriginRedirectHandler(urllib.request.HTTPRedirectHandler):
    """Follow a redirect only when scheme, host and port all stay the same.

    urllib's default handler follows a redirect to any host and copies every
    header, ``Authorization`` included, so a redirecting server could collect
    the Hindsight API key. Returning None here makes urllib raise the 3xx as
    an HTTPError, which the client reports as a HindsightError.
    """

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        target = urllib.parse.urljoin(req.full_url, newurl)
        if _origin(target) != _origin(req.full_url):
            return None
        return super().redirect_request(req, fp, code, msg, headers, target)


class HindsightClient:
    def __init__(
        self,
        base_url: str,
        write_bank: str,
        read_banks: Iterable[str] = (),
        timeout: float = 20.0,
        api_key: str | None = None,
    ):
        if not write_bank:
            raise BankIsolationError("a single shared write bank is required")
        self.base = base_url.rstrip("/")
        self.write_bank = write_bank
        self.read_banks = tuple(dict.fromkeys([write_bank, *[b for b in read_banks if b]]))
        self.timeout = timeout
        self._api_key = api_key or None
        self._opener = urllib.request.build_opener(_SameOriginRedirectHandler)

    # -- transport -----------------------------------------------------------
    def request(self, method: str, path: str, body: Any | None = None,
                timeout: float | None = None) -> tuple[int, Any]:
        url = self.base + path
        data = None
        headers = {"Accept": "application/json", "User-Agent": "hermes-membrane"}
        if self._api_key:
            headers["Authorization"] = "Bearer " + self._api_key
        if body is not None:
            data = json.dumps(body).encode("utf-8")
            headers["Content-Type"] = "application/json"
        req = urllib.request.Request(url, data=data, headers=headers, method=method)
        try:
            with self._opener.open(req, timeout=timeout or self.timeout) as resp:  # noqa: S310
                raw = resp.read()
                code = resp.getcode()
        except urllib.error.HTTPError as exc:
            raw = exc.read() or b""
            detail = raw.decode("utf-8", "replace")[:300] or str(exc)
            raise HindsightError(f"{method} {path.split('?')[0]} HTTP {exc.code}: {detail}") from exc
        except (urllib.error.URLError, OSError) as exc:
            reason = getattr(exc, "reason", exc)
            raise HindsightError(f"{method} {path.split('?')[0]} failed: {reason}") from exc
        if not raw:
            return code, None
        try:
            return code, json.loads(raw.decode("utf-8"))
        except (json.JSONDecodeError, UnicodeDecodeError):
            return code, {"raw": raw.decode("utf-8", "replace")[:300]}

    # -- guards --------------------------------------------------------------
    def _guard_write(self, bank: str) -> None:
        if bank != self.write_bank:
            raise BankIsolationError(
                f"refusing to write bank {bank!r}; only the shared bank {self.write_bank!r} is writable"
            )

    def _guard_read(self, bank: str) -> None:
        if bank not in self.read_banks:
            raise BankIsolationError(f"refusing to read bank {bank!r}; not in the read allowlist")

    # -- reads ---------------------------------------------------------------
    def health(self) -> dict[str, Any]:
        _, payload = self.request("GET", "/health")
        return payload if isinstance(payload, dict) else {}

    def version(self) -> str | None:
        try:
            _, payload = self.request("GET", "/version")
        except HindsightError:
            return None
        if isinstance(payload, dict):
            return payload.get("api_version") or payload.get("version")
        return None

    def list_banks(self) -> list[dict[str, Any]]:
        _, payload = self.request("GET", "/v1/default/banks?limit=1000")
        if isinstance(payload, dict):
            return list(payload.get("banks") or [])
        if isinstance(payload, list):
            return payload
        return []

    def bank_info(self, bank: str) -> dict[str, Any] | None:
        self._guard_read(bank)
        for b in self.list_banks():
            if (b.get("bank_id") or b.get("id")) == bank:
                return b
        return None

    def list_memories(self, bank: str, *, limit: int = 12,
                      start_date: str | None = None) -> list[dict[str, Any]]:
        self._guard_read(bank)
        q = {"limit": str(int(limit)), "offset": "0", "time_field": "created_at"}
        if start_date:
            q["start_date"] = start_date
        path = f"/v1/default/banks/{_q(bank)}/memories/list?{urllib.parse.urlencode(q)}"
        try:
            _, payload = self.request("GET", path)
        except HindsightError as exc:
            if "HTTP 404" in str(exc):
                return []
            raise
        if isinstance(payload, dict):
            return list(payload.get("items") or [])
        return []

    # -- writes (shared bank only) ---------------------------------------------
    def ensure_bank(self, bank: str) -> str:
        self._guard_write(bank)
        if self.bank_info(bank) is not None:
            return "exists"
        code, _ = self.request("PUT", f"/v1/default/banks/{_q(bank)}", BANK_CREATE_BODY)
        if code not in (200, 201):
            raise HindsightError(f"create bank {bank} returned HTTP {code}")
        return "created"

    def retain_async(self, bank: str, item: dict[str, Any], operation_id: str) -> dict[str, Any]:
        self._guard_write(bank)
        body = {"items": [item], "async": True, "operation_id": operation_id}
        _, payload = self.request("POST", f"/v1/default/banks/{_q(bank)}/memories", body,
                                  timeout=max(self.timeout, 30.0))
        if not isinstance(payload, dict) or payload.get("success") is False:
            raise HindsightError(f"retain rejected: {str(payload)[:300]}")
        return payload
