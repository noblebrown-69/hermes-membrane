#!/usr/bin/env bash
# Fail if secrets or home-directory paths leak into tracked files.
# Generic patterns only. Add machine, profile or person names locally in
# scripts/scrub-local.txt (gitignored): one extended regex per line.
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT"
# Token prefixes are split so this file does not match itself.
PAT='(/home/[a-z]+/|/Users/[A-Za-z]+/|192\.168\.|s''k-[A-Za-z0-9_-]{20,}|gh''p_[A-Za-z0-9]{20,}|github''_pat_[A-Za-z0-9]{10,}|AK''IA[0-9A-Z]{16}|xox''[bp]-[A-Za-z0-9-]{10,}|AI''za[0-9A-Za-z_-]{20,}|h''f_[A-Za-z0-9]{20,})'
files() { git ls-files -co --exclude-standard | grep -v '^tests/' || true; }
hits=$(files | xargs -r grep -nIE "$PAT" 2>/dev/null || true)
local_file="$ROOT/scripts/scrub-local.txt"
if [[ -f "$local_file" ]]; then
  while IFS= read -r line || [[ -n "${line}" ]]; do
    [[ -z "${line}" || "${line}" =~ ^[[:space:]]*# ]] && continue
    extra=$(git ls-files -co --exclude-standard | xargs -r grep -nIiE -- "${line}" 2>/dev/null || true)
    [[ -n "${extra}" ]] && hits="${hits}"$'\n'"${extra}"
  done < "$local_file"
fi
hits=$(printf '%s\n' "$hits" | sed '/^$/d')
if [[ -n "$hits" ]]; then
  echo "SCRUB FAILED — secrets or blocked strings in tracked files:"
  echo "$hits" | head -40
  exit 1
fi
echo "scrub-check OK ($(git ls-files -co --exclude-standard | wc -l) files clean)"
