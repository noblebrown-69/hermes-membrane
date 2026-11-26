"""Hermes tool schemas and handlers for Hermes Membrane.

Every handler returns a JSON string and never raises into the agent loop.
"""
from __future__ import annotations

import json
from typing import Any, Callable

try:
    from . import bridge
    from .client import HindsightClient
    from .membrane_config import ConfigError, MembraneConfig, load_config
    from .scanner import ScannerConfigError
except ImportError:  # standalone
    import bridge  # type: ignore
    from client import HindsightClient  # type: ignore
    from membrane_config import ConfigError, MembraneConfig, load_config  # type: ignore
    from scanner import ScannerConfigError  # type: ignore

API_KEY_ENV = "MEMBRANE_HINDSIGHT_API_KEY"

_DRY = {"type": "boolean", "description": "Evaluate only: report what would happen, write nothing, retain nothing."}

MEMBRANE_INGEST = {
    "name": "membrane_ingest",
    "description": (
        "Hermes Membrane: ingest curated notes from the shared inbox folder into the single shared "
        "Hindsight bank. Fail-closed sensitivity gate (secrets, medical, financial, contact details, "
        "private drafts, digest echoes), SHA-256 dedup, async retain. Rejected notes move to rejected/ "
        "with a .reason.txt sidecar. Use dry_run first when unsure."
    ),
    "parameters": {"type": "object", "properties": {"dry_run": _DRY}, "additionalProperties": False},
}
MEMBRANE_EXPORT_DIGEST = {
    "name": "membrane_export_digest",
    "description": (
        "Hermes Membrane: export a compact, re-filtered, anti-echo-tagged Markdown digest of recent "
        "memories from the shared bank (plus any configured read-only banks) to "
        "hermes-digest/latest.md for cloud assistants to read."
    ),
    "parameters": {"type": "object", "properties": {"dry_run": _DRY}, "additionalProperties": False},
}
MEMBRANE_STATUS = {
    "name": "membrane_status",
    "description": (
        "Hermes Membrane status: inbox/processed/rejected counts, last ingest/export run, shared bank "
        "existence and fact count, and digest freshness. Read-only."
    ),
    "parameters": {"type": "object", "properties": {}, "additionalProperties": False},
}
MEMBRANE_CHECK_HINDSIGHT = {
    "name": "membrane_check_hindsight",
    "description": (
        "Hermes Membrane: check the Hindsight server is reachable and that this profile's Hindsight "
        "Hermes plugin config recalls the shared bank (recall_additional_banks). Prints the exact keys "
        "to add when missing. Read-only; never returns credentials."
    ),
    "parameters": {"type": "object", "properties": {
        "all_profiles": {"type": "boolean",
                         "description": "Also report recall wiring for every profile under this Hermes root."}},
        "additionalProperties": False},
}

SCHEMAS = (MEMBRANE_INGEST, MEMBRANE_EXPORT_DIGEST, MEMBRANE_STATUS, MEMBRANE_CHECK_HINDSIGHT)

# Wiring set by register(); tests and the CLI may swap these.
_config_getter: Callable[[str], Any] | None = None
_client_factory: Callable[[MembraneConfig], HindsightClient] | None = None


def set_config_getter(getter: Callable[[str], Any] | None) -> None:
    """Called by register() with a reader for this plugin's Hermes settings."""
    global _config_getter
    _config_getter = getter


def _secret(name: str) -> str | None:
    try:
        from agent.secret_scope import get_secret  # Hermes-scoped credential route
        return get_secret(name)
    except Exception:
        import os
        return os.environ.get(name) or None


def make_client(cfg: MembraneConfig) -> HindsightClient:
    if _client_factory is not None:
        return _client_factory(cfg)
    return HindsightClient(cfg.hindsight_url, cfg.shared_bank, read_banks=cfg.export_banks,
                           timeout=cfg.http_timeout, api_key=_secret(API_KEY_ENV))


def _cfg() -> MembraneConfig:
    return load_config(getter=_config_getter)


def _err(msg: str) -> str:
    return json.dumps({"ok": False, "error": msg})


def _wrap(fn: Callable[..., dict[str, Any]]) -> Callable[..., str]:
    def _run(**kwargs: Any) -> str:
        try:
            return json.dumps(fn(**kwargs), default=str)
        except (ConfigError, ScannerConfigError) as exc:
            return _err(f"config: {exc}")
        except bridge.MembraneError as exc:
            return _err(str(exc))
        except Exception as exc:  # never crash the agent loop
            return _err(f"{type(exc).__name__}: {exc}")
    _run.__name__ = fn.__name__
    return _run


def _bool(v: Any) -> bool:
    if isinstance(v, str):
        return v.strip().lower() in {"1", "true", "yes", "on"}
    return bool(v)


@_wrap
def tool_membrane_ingest(dry_run: Any = False, **_: Any) -> dict[str, Any]:
    cfg = _cfg()
    dry = _bool(dry_run)
    return bridge.ingest(cfg, None if dry else make_client(cfg), dry_run=dry)


@_wrap
def tool_membrane_export_digest(dry_run: Any = False, **_: Any) -> dict[str, Any]:
    cfg = _cfg()
    return bridge.export_digest(cfg, make_client(cfg), dry_run=_bool(dry_run))


@_wrap
def tool_membrane_status(**_: Any) -> dict[str, Any]:
    cfg = _cfg()
    return bridge.status(cfg, make_client(cfg))


@_wrap
def tool_membrane_check_hindsight(all_profiles: Any = False, **_: Any) -> dict[str, Any]:
    cfg = _cfg()
    return bridge.check_hindsight(cfg, make_client(cfg), all_profiles=_bool(all_profiles))


HANDLERS = {
    "membrane_ingest": tool_membrane_ingest,
    "membrane_export_digest": tool_membrane_export_digest,
    "membrane_status": tool_membrane_status,
    "membrane_check_hindsight": tool_membrane_check_hindsight,
}
