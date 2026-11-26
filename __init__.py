"""Hermes Membrane — a fail-closed shared-memory bridge between cloud
assistants and local Hermes agents, backed by one shared Hindsight bank.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

_PLUGIN_DIR = Path(__file__).resolve().parent

if __package__:
    from .hermes_membrane import plugin_tools as _tools
    from .hermes_membrane import cli as _cli
    from .hermes_membrane import __version__
else:  # pragma: no cover - loaded as a bare module
    if str(_PLUGIN_DIR) not in sys.path:
        sys.path.insert(0, str(_PLUGIN_DIR))
    from hermes_membrane import plugin_tools as _tools  # type: ignore
    from hermes_membrane import cli as _cli  # type: ignore
    from hermes_membrane import __version__  # type: ignore

TOOLSET = "membrane"
EMOJI = "🫧"
USAGE = "Usage: /membrane [status|check|ingest [--dry-run]|export [--dry-run]|sync [--dry-run]]"


def _hermes_handler(fn):
    """Hermes calls ``handler(args_dict, **kwargs)``; our tools take keyword args."""
    def _call(args=None, **kwargs):
        merged = dict(args) if isinstance(args, dict) else {}
        merged.update({k: v for k, v in kwargs.items() if k in ("dry_run", "all_profiles")})
        return fn(**merged)
    _call.__name__ = getattr(fn, "__name__", "membrane_tool")
    return _call


def handle_slash(args: str = "") -> str:
    parts = (args or "").split()
    sub = parts[0] if parts else "status"
    dry = "--dry-run" in parts or "dry" in parts[1:]
    if sub == "status":
        out = _tools.tool_membrane_status()
    elif sub == "check":
        out = _tools.tool_membrane_check_hindsight(all_profiles="--all-profiles" in parts)
    elif sub == "ingest":
        out = _tools.tool_membrane_ingest(dry_run=dry)
    elif sub == "export":
        out = _tools.tool_membrane_export_digest(dry_run=dry)
    elif sub == "sync":
        a = json.loads(_tools.tool_membrane_ingest(dry_run=dry))
        b = json.loads(_tools.tool_membrane_export_digest(dry_run=dry))
        b.pop("preview", None)
        out = json.dumps({"ingest": a, "export": b})
    else:
        return f"Unknown subcommand {sub!r}. {USAGE}"
    try:
        data = json.loads(out)
        if isinstance(data, dict):
            data.pop("preview", None)
        return "```json\n" + json.dumps(data, indent=2) + "\n```"
    except ValueError:
        return out


def _setup_cli(parser) -> None:
    _cli.add_arguments(parser)


def _cli_handler(args) -> None:
    raise SystemExit(_cli.run(args))


def register(ctx) -> None:
    getter = getattr(ctx, "get_config", None)
    if callable(getter):
        def _get(key, _g=getter):
            return _g(key, default=None)
        _tools.set_config_getter(_get)
    for schema in _tools.SCHEMAS:
        ctx.register_tool(name=schema["name"], toolset=TOOLSET, schema=schema,
                          handler=_hermes_handler(_tools.HANDLERS[schema["name"]]), emoji=EMOJI,
                          description=schema["description"])
    try:
        ctx.register_command("membrane", handler=handle_slash,
                             description="Hermes Membrane: status | check | ingest | export | sync",
                             args_hint="[status|check|ingest|export|sync] [--dry-run]")
    except Exception:  # pragma: no cover - older Hermes
        pass
    try:
        ctx.register_cli_command(name="membrane", help="Hermes Membrane shared-memory bridge",
                                 setup_fn=_setup_cli, handler_fn=_cli_handler,
                                 description="Ingest the shared inbox and export the read-only digest.")
    except Exception:  # pragma: no cover - older Hermes without CLI plugins
        pass
