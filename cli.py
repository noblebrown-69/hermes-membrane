#!/usr/bin/env python3
"""Hermes Membrane command line.

Runs the same code as the Hermes tools, for OS timers (systemd, cron,
launchd) or by hand:

  python3 cli.py ingest|export|sync|status|check [--dry-run] [--json]
          [--base-dir DIR] [--bank ID] [--hindsight-url URL]
          [--export-bank ID ...] [--all-profiles]

Exit codes: 0 ok, 1 something failed or needs attention, 2 config error.
"""
from __future__ import annotations

import argparse
import json
import sys
from typing import Any

try:
    from . import bridge
    from . import plugin_tools as tools
    from .membrane_config import ConfigError, load_config
    from .scanner import ScannerConfigError
except ImportError:  # run as a script
    import bridge  # type: ignore
    import plugin_tools as tools  # type: ignore
    from membrane_config import ConfigError, load_config  # type: ignore
    from scanner import ScannerConfigError  # type: ignore

COMMANDS = ("ingest", "export", "sync", "status", "check")


def add_arguments(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("command", choices=COMMANDS, help="what to run (sync = ingest then export)")
    parser.add_argument("--dry-run", action="store_true", help="evaluate only; write and retain nothing")
    parser.add_argument("--json", action="store_true", help="print machine-readable JSON")
    parser.add_argument("--base-dir", help="shared folder (default ~/Shared-Memory)")
    parser.add_argument("--bank", dest="shared_bank", help="shared Hindsight bank (default shared-memory)")
    parser.add_argument("--hindsight-url", help="Hindsight API base URL (default http://127.0.0.1:8888)")
    parser.add_argument("--export-bank", action="append", dest="export_banks",
                        help="read-only bank to include in the digest (repeatable)")
    parser.add_argument("--all-profiles", action="store_true", help="check: report every profile's wiring")


def _summary(command: str, res: dict[str, Any]) -> str:
    if command == "ingest":
        c = res.get("counts", {})
        lines = [f"ingest {'(dry run) ' if res.get('dry_run') else ''}-> {res.get('bank')}: "
                 + ", ".join(f"{k}={v}" for k, v in c.items())]
        for e in res.get("events", []):
            if "file" in e:
                extra = e.get("reason") or e.get("error") or e.get("sensitivity") or ""
                lines.append(f"  {e['action']:<13} {e['file']} {extra}".rstrip())
        return "\n".join(lines)
    if command == "export":
        if not res.get("ok"):
            return f"export FAILED: {res.get('error')}"
        head = f"export {'(dry run) ' if res.get('dry_run') else ''}-> {res.get('path')} ({res.get('lines')} lines)"
        warn = "".join(f"\n  warn: {w}" for w in res.get("warnings", []))
        return head + warn + ("\n\n" + res["preview"] if res.get("preview") else "")
    if command == "check":
        lines = [f"Hindsight {res.get('hindsight_url')}: "
                 + ("reachable" if res.get("server", {}).get("reachable") else "NOT reachable")]
        hc = res.get("hermes_hindsight_config", {})
        lines.append(f"Hermes Hindsight config {hc.get('path')}: "
                     + ("wired" if hc.get("wired") else "NOT wired" if hc.get("exists") else "missing"))
        for p in res.get("problems", []):
            lines.append(f"  problem: {p}")
        if res.get("fix"):
            lines.append(f"\nAdd to {res['fix']['file']}:\n{res['fix']['merge_json']}")
        return "\n".join(lines)
    return json.dumps(res, indent=2, default=str)


def run(args: argparse.Namespace) -> int:
    overrides = {k: getattr(args, k, None) for k in ("base_dir", "shared_bank", "hindsight_url", "export_banks")}
    try:
        cfg = load_config(getter=tools._config_getter, overrides=overrides)
    except (ConfigError, ScannerConfigError) as exc:
        print(f"config error: {exc}", file=sys.stderr)
        return 2
    results: list[tuple[str, dict[str, Any]]] = []
    try:
        if args.command in ("ingest", "sync"):
            client = None if args.dry_run else tools.make_client(cfg)
            results.append(("ingest", bridge.ingest(cfg, client, dry_run=args.dry_run)))
        if args.command in ("export", "sync"):
            results.append(("export", bridge.export_digest(cfg, tools.make_client(cfg), dry_run=args.dry_run)))
        if args.command == "status":
            results.append(("status", bridge.status(cfg, tools.make_client(cfg))))
        if args.command == "check":
            results.append(("check", bridge.check_hindsight(cfg, tools.make_client(cfg),
                                                            all_profiles=args.all_profiles)))
    except ScannerConfigError as exc:
        print(f"config error: {exc}", file=sys.stderr)
        return 2
    except bridge.MembraneError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    if args.json:
        print(json.dumps({k: v for k, v in results} if len(results) > 1 else results[0][1], indent=2, default=str))
    else:
        print("\n".join(_summary(k, v) for k, v in results))
    return 0 if all(r.get("ok", True) for _, r in results) else 1


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="membrane", description="Hermes Membrane shared-memory bridge")
    add_arguments(parser)
    return run(parser.parse_args(argv))


if __name__ == "__main__":
    sys.exit(main())
