# Changelog

## 0.1.3 — never shadow Hermes modules

- **Bug (found in our own fleet):** the dashboard API put the plugin folder
  first on `sys.path`, and the folder shipped a top-level `cli.py`. In a
  long-lived Hermes process every later lazy `import cli` then bound
  Membrane's file instead of Hermes' own `cli` module, so Desktop
  `file.attach` failed with "file not found" and other lazy `cli` imports
  (saving /model, the slash worker, delegate config) broke the same way
  until restart.
- No code in the plugin touches `sys.path` any more. The plugin entry uses
  package-relative imports only; the dashboard API loads this install's
  `hermes_membrane` package by path under a private, per-install module name.
- The standalone CLI is now `membrane-cli.py` (the hyphen makes it
  unimportable) or `python3 -m hermes_membrane` from the plugin folder. The
  systemd and cron examples are updated; `hermes membrane …` is unchanged.
- Regression tests load the plugin the way the gateway and the dashboard do,
  in a fresh interpreter, and assert that `sys.path` is untouched, that
  `import cli` is Hermes core's, and that no core name (`cli`, `config`,
  `tools`, `utils`, `dashboard`, `tests`, …) resolves into the plugin. Static
  checks forbid importable top-level modules and `sys.path` edits.

## 0.1.2 — catalog review fixes

- The Hindsight client refuses cross-origin redirects. urllib's default
  handler followed a redirect to any host and kept the `Authorization:
  Bearer` header, so a redirecting server could collect the API key. The
  client now uses an opener that follows a redirect only when scheme, host and
  port match and reports anything else as an error. Tests use two real local
  HTTP servers.
- Profile plugin settings now beat `MEMBRANE_*` environment variables (order:
  defaults, env, profile settings, CLI flags), so in a gateway serving several
  profiles the launch profile's env no longer applies to every profile. The
  env layer remains a fallback for the systemd / cron examples.

## 0.1.1 — dry runs are strictly read-only

- `ingest(dry_run=True)` no longer creates folders, the `.membrane.lock` file
  or state files: it maps the layout with `create=not dry_run`, skips the run
  lock (`contextlib.nullcontext()`), and treats a missing `base_dir` or
  `inbox/` as empty. Applies to the tool, the CLI `--dry-run` and the
  dashboard Dry run button.
- Regression tests start from a nonexistent `base_dir` and assert that dry-run
  ingest, export, the dashboard dry run, status, check and metrics leave it
  absent.

## 0.1.0 — first release

- Four tools: `membrane_ingest`, `membrane_export_digest`, `membrane_status`,
  `membrane_check_hindsight`; `/membrane` slash command; `hermes membrane` and
  standalone `cli.py` with systemd/cron examples.
- Fail-closed sensitivity scanner on ingest and export (echo-loop, secrets,
  medical, financial, contact PII, job search, private drafts) with custom
  rules; core categories cannot be disabled.
- Single-bank write isolation, SHA-256 dedup, digest line-hash anti-echo,
  symlink/path-escape refusal, size cap, atomic writes and a run lock.
- Companion skill for cloud assistants.
- Dashboard page (`/membrane`): artwork, Hindsight status, shared bank fact
  count, recall wiring across profiles, folder and rejection metrics, digest
  freshness, and read-only Refresh / Dry run controls.
- Illustrated README: banner, architecture diagram, dashboard screenshot.
