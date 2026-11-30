"""Hermes Membrane dashboard backend — mounted at /api/plugins/membrane/.

Read-only by design: an overview of the bridge, a dry run that writes and
retains nothing, the banner artwork and a health probe. FastAPI ships with
the dashboard process; this plugin does not declare it as a dependency. The
dashboard host scopes each request to the selected profile and gates it
behind dashboard auth.
"""
from __future__ import annotations

import hashlib
import importlib
import importlib.util
import sys
from pathlib import Path
from types import ModuleType
from typing import Any, Callable, Dict

from fastapi import APIRouter, HTTPException
from fastapi.responses import FileResponse

router = APIRouter()

_ROOT = Path(__file__).resolve().parents[1]


def _load_library() -> ModuleType:
    """Import this install's ``hermes_membrane`` package by path, under a private name.

    The dashboard imports this file on its own, outside the plugin package, so a
    relative import is not available. Putting the plugin folder on ``sys.path``
    would let its files shadow Hermes' own top-level modules for the rest of the
    process, so the package is loaded from its path instead, under a name unique
    to this install (two profiles' installs never share module state).
    """
    pkg_dir = _ROOT / "hermes_membrane"
    name = "_hermes_membrane_" + hashlib.sha1(str(pkg_dir).encode()).hexdigest()[:12]
    if name in sys.modules:
        return sys.modules[name]
    spec = importlib.util.spec_from_file_location(
        name, pkg_dir / "__init__.py", submodule_search_locations=[str(pkg_dir)])
    if spec is None or spec.loader is None:  # pragma: no cover - broken install
        raise ImportError(f"cannot load {pkg_dir}")
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    try:
        spec.loader.exec_module(module)
    except BaseException:
        sys.modules.pop(name, None)
        raise
    return module


_lib = _load_library()
__version__ = _lib.__version__
bridge = importlib.import_module(".bridge", _lib.__name__)
plugin_tools = importlib.import_module(".plugin_tools", _lib.__name__)
ConfigError = importlib.import_module(".config", _lib.__name__).ConfigError
load_config = importlib.import_module(".config", _lib.__name__).load_config
ScannerConfigError = importlib.import_module(".scanner", _lib.__name__).ScannerConfigError

BANNER_PATH = _ROOT / "assets" / "banner.png"
PLUGIN_ID = "membrane"
PREVIEW_LINES = 40


def _settings() -> Dict[str, Any]:
    """This plugin's settings (plugins.entries.membrane.settings) for the active profile."""
    try:
        from hermes_cli.config import load_config_readonly
        cfg = load_config_readonly() or {}
    except Exception:
        return {}
    entries = ((cfg.get("plugins") or {}).get("entries") or {})
    settings = (entries.get(PLUGIN_ID) or {}).get("settings") or {}
    return dict(settings) if isinstance(settings, dict) else {}


def _getter() -> Callable[[str], Any]:
    settings = _settings()
    return settings.get


def _cfg():
    try:
        return load_config(getter=_getter())
    except (ConfigError, ScannerConfigError) as exc:
        raise HTTPException(status_code=400, detail=f"config: {exc}") from exc


def _profile_summary(check: Dict[str, Any]) -> Dict[str, Any]:
    profiles = check.get("profiles") or {}
    wired = sorted(k for k, v in profiles.items() if v.get("wired"))
    unwired = sorted(k for k, v in profiles.items() if not v.get("wired"))
    writers = sorted(k for k, v in profiles.items() if v.get("writes_into_shared_bank"))
    return {"total": len(profiles), "wired": wired, "unwired": unwired, "writes_into_shared_bank": writers}


@router.get("/overview")
def overview() -> Dict[str, Any]:
    cfg = _cfg()
    client = plugin_tools.make_client(cfg)
    st = bridge.status(cfg, client)
    check = bridge.check_hindsight(cfg, client, all_profiles=True)
    server = check.get("server") or {}
    hc = check.get("hermes_hindsight_config") or {}
    return {
        "ok": True,
        "plugin": PLUGIN_ID,
        "version": __version__,
        "config": {
            "base_dir": str(cfg.base_dir),
            "shared_bank": cfg.shared_bank,
            "hindsight_url": cfg.hindsight_url,
            "export_banks": list(cfg.export_banks),
        },
        "hindsight": {
            "reachable": bool(server.get("reachable")),
            "api_version": server.get("api_version"),
            "error": server.get("error"),
            "shared_bank_exists": check.get("shared_bank_exists"),
            "fact_count": check.get("shared_bank_fact_count"),
        },
        "wiring": {
            "active_profile_wired": bool(hc.get("wired")),
            "profiles": _profile_summary(check),
            "problems": check.get("problems") or [],
            "fix": check.get("fix"),
        },
        "folders": {"exist": st.get("folders_exist"), "counts": st.get("counts") or {}},
        "metrics": bridge.metrics(cfg),
        "last_run": st.get("last_run") or {},
    }


@router.post("/dry-run")
def dry_run() -> Dict[str, Any]:
    """Ingest + export in dry-run mode: nothing moves, nothing is retained or written."""
    cfg = _cfg()
    out: Dict[str, Any] = {"ok": True, "dry_run": True}
    try:
        ing = bridge.ingest(cfg, None, dry_run=True)
        out["ingest"] = {"counts": ing.get("counts"), "events": ing.get("events", [])[:50]}
    except bridge.MembraneError as exc:
        out["ok"] = False
        out["ingest"] = {"error": str(exc)}
    try:
        exp = bridge.export_digest(cfg, plugin_tools.make_client(cfg), dry_run=True)
        preview = (exp.get("preview") or "").splitlines()
        out["export"] = {
            "ok": exp.get("ok"),
            "lines": exp.get("lines"),
            "banks": exp.get("banks"),
            "warnings": exp.get("warnings", []),
            "error": exp.get("error"),
            "preview": "\n".join(preview[:PREVIEW_LINES]),
        }
    except bridge.MembraneError as exc:
        out["ok"] = False
        out["export"] = {"error": str(exc)}
    return out


@router.get("/banner")
def banner():
    """Plugin artwork at assets/banner.png, served unchanged."""
    if not BANNER_PATH.is_file():
        raise HTTPException(status_code=404, detail="assets/banner.png is not in the plugin")
    return FileResponse(BANNER_PATH, media_type="image/png", content_disposition_type="inline")


@router.get("/health")
def health() -> Dict[str, Any]:
    return {"ok": True, "plugin": PLUGIN_ID, "label": "Hermes Membrane", "version": __version__}
