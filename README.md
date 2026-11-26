# 🫧 Hermes Membrane

<p align="center">
  <img src="assets/banner.png" alt="Hermes Membrane — one shared memory, a membrane in between." width="100%">
</p>

> **One shared memory. A membrane in between.**
>
> Your cloud assistants and your local Hermes agents learn from each other, and nothing sensitive gets through.
>
> CURATED IN · FILTERED BOTH WAYS · ONE SHARED BANK · NOTHING ECHOES

Your cloud assistant (Grok, Claude, Cursor, ChatGPT, anything that can write
a file) knows what you decided this morning. Your local Hermes agents don't.
Membrane fixes that without giving either side the keys to the other.

- **In:** a cloud assistant drops a short Markdown note into a synced folder.
  Membrane runs a fail-closed sensitivity gate, dedups it by SHA-256 and
  retains it into **one** shared [Hindsight](https://github.com/vectorize-io/hindsight)
  bank.
- **Recall:** every Hermes agent reads that bank natively at recall time
  through the Hindsight Hermes plugin's `recall_additional_banks`. Agents keep
  writing only to their own banks.
- **Out:** Membrane exports a compact, re-filtered, anti-echo-tagged digest
  (`hermes-digest/latest.md`) that cloud assistants can read even when the
  local machine is asleep.

No model calls. No dependencies (pure Python stdlib). It can only ever write
one bank.

```text
  cloud assistants                 synced folder (~/Shared-Memory)                 local Hermes
 ┌───────────────┐   write note   ┌──────────────────────────────┐   ingest    ┌──────────────────┐
 │ Grok · Claude │ ─────────────▶ │ inbox/                       │ ──gate────▶ │ Hindsight bank    │
 │ Cursor · …    │                │ processed/  rejected/ (+why) │  dedup      │ "shared-memory"   │
 └───────────────┘                │ state/                       │             └────────┬─────────┘
        ▲                         │ hermes-digest/latest.md ◀────┼── export ◀── re-filter │ recall_additional_banks
        └──────── read digest ────┴──────────────────────────────┘                       ▼
                                                                          every Hermes agent (own bank + shared)
```

## Install

```bash
hermes plugins install https://github.com/noblebrown-69/hermes-membrane --enable
hermes plugins config membrane        # or edit config.yaml (below)
hermes membrane check                 # server reachable? recall wired?
```

You need a running Hindsight server and the Hindsight Hermes memory plugin
(2.0.0 or newer for `recall_additional_banks`).

## Quickstart

### 1. Hermes side (once)

Settings live under `plugins.entries.membrane.settings` in your profile's
`config.yaml` (or the Desktop **Settings → Plugins → Membrane** form):

```yaml
plugins:
  entries:
    membrane:
      settings:
        base_dir: ~/Shared-Memory          # any synced folder
        shared_bank: shared-memory         # the ONLY bank Membrane writes
        hindsight_url: http://127.0.0.1:8888
        export_banks: []                   # optional read-only banks for the digest
```

Then let every agent **recall** the shared bank. Merge these two keys into each
profile's Hindsight plugin config (`$HERMES_HOME/hindsight/config.json`):

```json
{
  "recall_additional_banks": ["shared-memory"],
  "recall_max_tokens_mode": "split"
}
```

Keep each agent's own `bank_id` as it is: agents write their own bank and only
*read* the shared one. `membrane_check_hindsight` (or `hermes membrane check
--all-profiles`) tells you which profiles still need the two lines.

Schedule a sync (pick one):

```bash
# systemd user timer (see examples/systemd/)
cp examples/systemd/membrane-sync.* ~/.config/systemd/user/
systemctl --user daemon-reload && systemctl --user enable --now membrane-sync.timer

# or cron (see examples/cron/crontab.example)
*/15 * * * * python3 /path/to/hermes-membrane/cli.py sync >> ~/.membrane-sync.log 2>&1
```

Or just ask an agent: *"run membrane_ingest, then membrane_export_digest"*.

### 2. Cloud assistant side (once per assistant)

Give the assistant access to the synced folder, then paste
[`companion-skill/SKILL.md`](companion-skill/SKILL.md) into it as a skill,
custom instruction or project rule. It tells the assistant three things:

1. **Where:** write notes to `~/Shared-Memory/inbox/`, read
   `~/Shared-Memory/hermes-digest/latest.md`.
2. **When to write:** after a durable decision, system change or research
   finding. Short Markdown, optional frontmatter, never secrets or private data.
3. **Never echo:** never copy the digest (or lines from it) back into the inbox.

A note looks like this:

```markdown
---
author: cloud-assistant
as_of: 2030-01-02T09:00:00Z
sensitivity: P0
---

Switched the nightly backup to 02:00 local and kept 14 daily snapshots.
```

## Tools

| Tool | What it does | Writes |
|---|---|---|
| `membrane_ingest` | Scan `inbox/`, fail-closed gate, SHA-256 dedup, async retain into the shared bank. `dry_run` supported. | shared bank, `processed/`, `rejected/`, `state/` |
| `membrane_export_digest` | Re-filter recent memories from the shared bank (+ read-only `export_banks`) into an anti-echo-tagged `hermes-digest/latest.md`. `dry_run` supported. | `hermes-digest/`, `state/` |
| `membrane_status` | Inbox/processed/rejected counts, last runs, shared bank fact count, digest freshness. | nothing |
| `membrane_check_hindsight` | Server reachability + whether this profile (or `all_profiles`) recalls the shared bank; prints the exact keys to add. | nothing |

Also: `/membrane [status|check|ingest|export|sync] [--dry-run]` in chat, and
`hermes membrane …` / `python3 cli.py …` on the command line (exit 0 ok,
1 needs attention, 2 config error).

## Safety

Membrane is built to fail closed. A note that cannot be proven safe does not
cross.

- **Sensitivity gate on both directions.** Ingest and export both run the
  scanner: `echo-loop`, `secrets` (key/token assignments, provider token
  shapes, private keys, JWTs), `medical`, `financial`, `pii-contact`,
  `job-search`, `private-draft`. Add your own rules with
  `extra_block_patterns: ["codename=project\\s+bluebird"]`. Optional
  categories can be disabled; `echo-loop` and `secrets` never can. A bad
  custom regex is a config error, not a silent pass.
- **Rejections explain themselves.** A rejected note moves to `rejected/`
  with a `<name>.reason.txt` sidecar naming the rule. Nothing rejected is ever
  retained.
- **Strict bank isolation.** The Hindsight client is bound to the single
  configured shared bank. It refuses to create or write any other bank, reads
  only the shared bank plus your explicit `export_banks`, and has no delete
  surface at all.
- **Anti-echo.** Every digest carries `source: hindsight` and
  `tag: membrane-digest`. A digest dropped back into the inbox is rejected, and
  so is a note that copies a single digest line (line hashes are remembered).
- **Path safety.** Symlinks in the inbox are rejected (the link is moved, its
  target is never read). Sub-folders that are symlinks or resolve outside the
  shared folder stop the run. Files are opened with `O_NOFOLLOW`, capped at
  `max_file_bytes` (256 KiB default) and must be UTF-8.
- **Atomic, locked writes.** Digest and state files are written to a temp file
  and renamed. A per-folder lock stops a timer and an agent racing each other.
- **P0 / P1 labels.** Notes are labelled `P0` (shareable) or `P1` (internal:
  local paths, private IPs, "internal only"). A `P0` claim on text with
  internal hints is raised to `P1`; anything other than P0/P1 is rejected.

**Disclosure.** Membrane reads and writes only inside `base_dir`. It makes
HTTP calls only to your configured `hindsight_url` (list banks, create the one
shared bank, async retain into it, list memories of the shared and
allowlisted banks, `/health`, `/version`). `membrane_check_hindsight` reads the
Hindsight Hermes plugin's `config.json` for the active profile (and, with
`all_profiles`, each profile under the same Hermes root) and returns only bank
ids and recall settings, never credentials. The optional Hindsight API key is
read through Hermes's secret scope (`MEMBRANE_HINDSIGHT_API_KEY`). No model
calls, no shell, no telemetry, no background process of its own.

## Configuration

| Key | Default | Meaning |
|---|---|---|
| `base_dir` | `~/Shared-Memory` | Synced folder with `inbox/ processed/ rejected/ hermes-digest/ state/` |
| `shared_bank` | `shared-memory` | The only writable bank |
| `hindsight_url` | `http://127.0.0.1:8888` | Hindsight API |
| `hindsight_api_key` | unset | Optional bearer token (secret) |
| `export_banks` | `[]` | Read-only banks added to the digest |
| `digest_lookback_days` | `14` | How far back the digest looks |
| `per_bank_limit` | `12` | Digest lines per bank |
| `digest_max_lines` | `200` | Hard cap on digest length |
| `max_file_bytes` | `262144` | Largest inbox note accepted |
| `source_label` | `cloud-assistant` | Author tag when a note has none |
| `extra_block_patterns` | `[]` | Extra fail-closed rules, `name=regex` |
| `disabled_categories` | `[]` | Optional categories to switch off |

Every key can also be set with an environment variable (`MEMBRANE_BASE_DIR`,
`MEMBRANE_SHARED_BANK`, …), which is handy for the systemd/cron examples. CLI
flags win over both.

## Develop

```bash
python3 -m unittest discover -s tests -v     # or: python3 -m pytest
./scripts/scrub-check.sh                     # no secrets / home paths in tracked files
hermes plugins validate .
```

## License

MIT. See [LICENSE](LICENSE).
