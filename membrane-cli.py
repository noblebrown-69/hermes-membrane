#!/usr/bin/env python3
"""Standalone entry point for OS timers and manual runs.

  python3 membrane-cli.py ingest|export|sync|status|check [--dry-run] [--json] ...

The hyphen is deliberate: this file can never be imported as a module, so it
cannot shadow Hermes' own ``cli`` module. Python already puts this script's
folder first on ``sys.path`` for a script run, so the package imports
without any path edits. ``python3 -m hermes_membrane`` from the plugin folder
does the same thing.
"""
import sys

from hermes_membrane.cli import main

if __name__ == "__main__":
    sys.exit(main())
