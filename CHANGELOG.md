# Changelog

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
