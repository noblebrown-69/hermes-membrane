#!/usr/bin/env python3
"""Standalone entry point for OS timers and manual runs.

  python3 cli.py ingest|export|sync|status|check [--dry-run] [--json] ...

See ``python3 cli.py --help``.
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from hermes_membrane.cli import main  # noqa: E402

if __name__ == "__main__":
    sys.exit(main())
