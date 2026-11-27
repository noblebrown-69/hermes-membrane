"""Core ingest / export / status / check logic for Hermes Membrane.

Pure functions over a :class:`MembraneConfig` and a Hindsight client so the
Hermes tools, the CLI and the tests share one code path.
"""
from __future__ import annotations

import contextlib
import json
import os
import re
import stat
import tempfile
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Iterator

from . import scanner as _scanner
from .client import HindsightClient, HindsightError, BankIsolationError
from .config import MembraneConfig

ALLOWED_SUFFIXES = {".md", ".markdown", ".txt", ".json"}
SUBDIRS = ("inbox", "processed", "rejected", "hermes-digest", "state")
DIGEST_FILENAME = "latest.md"
FRESH_HOURS = 26


class MembraneError(RuntimeError):
    pass


class PathSafetyError(MembraneError):
    pass


def _now() -> datetime:
    return datetime.now(timezone.utc).astimezone()


# ---------------------------------------------------------------------------
# Filesystem safety
# ---------------------------------------------------------------------------

def ensure_layout(cfg: MembraneConfig, create: bool = True) -> dict[str, Path]:
    """Return the folder map, refusing any subfolder that escapes ``base_dir``.

    With ``create=False`` nothing is created; subfolders that do not exist yet
    are still mapped (and simply read as empty).
    """
    base = cfg.base_dir
    if create:
        base.mkdir(parents=True, exist_ok=True)
    if not base.exists():
        raise MembraneError(f"shared folder {base} does not exist")
    root = base.resolve()
    out: dict[str, Path] = {"base": root}
    for name in SUBDIRS:
        p = base / name
        if p.is_symlink():
            raise PathSafetyError(f"{name}/ is a symlink; refusing (path escape risk)")
        if create:
            p.mkdir(exist_ok=True)
        if p.exists():
            rp = p.resolve()
            if rp.parent != root:
                raise PathSafetyError(f"{name}/ resolves outside {root}")
            if not rp.is_dir():
                raise PathSafetyError(f"{name} is not a directory")
        out[name] = root / name
    return out


def atomic_write_text(dest: Path, text: str) -> None:
    dest.parent.mkdir(parents=True, exist_ok=True)
    if dest.is_symlink():
        raise PathSafetyError(f"refusing to overwrite symlink {dest.name}")
    fd, tmp = tempfile.mkstemp(prefix="." + dest.name + ".", suffix=".tmp", dir=str(dest.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(text)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, dest)
    except BaseException:
        with contextlib.suppress(OSError):
            os.unlink(tmp)
        raise


def read_json(path: Path, default: Any) -> Any:
    try:
        if path.is_symlink() or not path.is_file():
            return default
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError, UnicodeDecodeError):
        return default


def write_json(path: Path, data: Any) -> None:
    atomic_write_text(path, json.dumps(data, indent=2, sort_keys=True) + "\n")


@contextlib.contextmanager
def run_lock(state_dir: Path) -> Iterator[None]:
    """Single-writer lock so a timer and an agent tool never race."""
    lock_path = state_dir / ".membrane.lock"
    try:
        import fcntl  # POSIX only
    except ImportError:  # pragma: no cover - non-POSIX
        yield
        return
    fh = open(lock_path, "a+")
    try:
        try:
            fcntl.flock(fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            raise MembraneError("another membrane run holds the lock; try again shortly") from exc
        yield
    finally:
        with contextlib.suppress(OSError):
            fcntl.flock(fh.fileno(), fcntl.LOCK_UN)
        fh.close()


def safe_inbox_entries(inbox: Path) -> tuple[list[Path], list[tuple[Path, str]], int]:
    """Split inbox entries into (candidates, unsafe-with-reason, ignored-count).

    Candidates are regular, non-hidden files with an allowed suffix whose real
    path sits directly in the inbox. Symlinks are always unsafe.
    """
    if inbox.is_symlink() or not inbox.is_dir():
        return [], [], 0  # nothing to read (e.g. a dry run before the folder exists)
    root = inbox.resolve()
    good: list[Path] = []
    unsafe: list[tuple[Path, str]] = []
    ignored = 0
    for entry in sorted(inbox.iterdir(), key=lambda p: p.name.lower()):
        name = entry.name
        if name.startswith(".") or name.endswith(".reason.txt"):
            ignored += 1
            continue
        try:
            st = os.lstat(entry)
        except OSError:
            ignored += 1
            continue
        if stat.S_ISLNK(st.st_mode):
            unsafe.append((entry, "unsafe-path:symlink"))
            continue
        if not stat.S_ISREG(st.st_mode):
            ignored += 1
            continue
        if entry.suffix.lower() not in ALLOWED_SUFFIXES:
            ignored += 1
            continue
        if entry.resolve().parent != root:
            unsafe.append((entry, "unsafe-path:escapes-inbox"))
            continue
        good.append(entry)
    return good, unsafe, ignored


def read_capped(path: Path, max_bytes: int) -> str:
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
    fd = os.open(path, flags)
    with os.fdopen(fd, "rb") as fh:
        data = fh.read(max_bytes + 1)
    if len(data) > max_bytes:
        raise MembraneError(f"too-large (>{max_bytes} bytes)")
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise MembraneError("not-utf8") from exc


def unique_dest(dirpath: Path, name: str) -> Path:
    name = Path(name).name  # never trust separators
    dest = dirpath / name
    if not os.path.lexists(dest):
        return dest
    stem, suffix = Path(name).stem, Path(name).suffix
    stamp = _now().strftime("%Y%m%dT%H%M%S")
    for i in range(0, 100):
        cand = dirpath / f"{stem}.{stamp}{'' if i == 0 else f'-{i}'}{suffix}"
        if not os.path.lexists(cand):
            return cand
    raise MembraneError(f"could not place a unique name for {name}")


def move_into(src: Path, dest_dir: Path) -> Path:
    dest = unique_dest(dest_dir, src.name)
    os.replace(src, dest)  # moves a symlink itself, never its target
    return dest


def reject_into(src: Path, rejected_dir: Path, reason: str) -> Path:
    dest = move_into(src, rejected_dir)
    atomic_write_text(dest.with_name(dest.name + ".reason.txt"), reason.strip() + "\n")
    return dest


# ---------------------------------------------------------------------------
# Parsing
# ---------------------------------------------------------------------------

def parse_frontmatter(raw: str) -> tuple[dict[str, str], str]:
    if not raw.startswith("---"):
        return {}, raw
    lines = raw.splitlines()
    if not lines or lines[0].strip() != "---":
        return {}, raw
    meta: dict[str, str] = {}
    end = None
    for i, line in enumerate(lines[1:], start=1):
        if line.strip() == "---":
            end = i
            break
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        if ":" not in line:
            return {}, raw
        key, _, val = line.partition(":")
        meta[key.strip().lower()] = val.strip().strip("'\"")
    if end is None:
        return {}, raw
    return meta, "\n".join(lines[end + 1:]).lstrip("\n")


def parse_note(name: str, raw: str) -> tuple[dict[str, str], str]:
    suffix = Path(name).suffix.lower()
    if suffix == ".json":
        data = json.loads(raw)
        if isinstance(data, str):
            return {}, data
        if not isinstance(data, dict):
            raise MembraneError("parse-error: JSON must be an object or a string")
        body = data.get("content") or data.get("text") or data.get("body") or ""
        if not isinstance(body, str):
            body = json.dumps(body, ensure_ascii=False, indent=2)
        meta = {k: str(data[k]) for k in ("author", "bot", "as_of", "sensitivity", "source", "title")
                if data.get(k) is not None}
        return meta, body
    return parse_frontmatter(raw)


def _norm_line(line: str) -> str:
    line = re.sub(r"^\s*[-*]\s*(\([^)]*\)\s*)?", "", line)
    return re.sub(r"\s+", " ", line).strip().lower()


def _line_hashes(text: str) -> set[str]:
    out = set()
    for line in (text or "").splitlines():
        n = _norm_line(line)
        if len(n) >= 24:
            out.add(_scanner.content_hash(n))
    return out


# ---------------------------------------------------------------------------
# Ingest
# ---------------------------------------------------------------------------

def ingest(cfg: MembraneConfig, client: HindsightClient | None, *, dry_run: bool = False,
           scanner: _scanner.Scanner | None = None) -> dict[str, Any]:
    scanner = scanner or _scanner.build_scanner(cfg.extra_block_patterns, cfg.disabled_categories)
    # A dry run is strictly read-only: it never creates folders, the lock file
    # or state files, even when base_dir does not exist yet.
    if dry_run and not cfg.base_dir.exists():
        dirs = {"base": cfg.base_dir, **{name: cfg.base_dir / name for name in SUBDIRS}}
    else:
        dirs = ensure_layout(cfg, create=not dry_run)
    counts = {"retained": 0, "duplicate": 0, "rejected": 0, "failed": 0, "would_retain": 0, "ignored": 0}
    events: list[dict[str, Any]] = []
    state_path = dirs["state"] / "ingested.json"
    with (contextlib.nullcontext() if dry_run else run_lock(dirs["state"])):
        state = read_json(state_path, {"items": {}})
        if not isinstance(state, dict) or not isinstance(state.get("items"), dict):
            state = {"items": {}}
        items: dict[str, Any] = state["items"]
        echo_lines = set(read_json(dirs["state"] / "digest-lines.json", {}).get("hashes", []))
        seen_this_run: set[str] = set()
        good, unsafe, ignored = safe_inbox_entries(dirs["inbox"])
        counts["ignored"] = ignored

        def _reject(path: Path, reason: str) -> None:
            counts["rejected"] += 1
            events.append({"file": path.name, "action": "rejected", "reason": reason})
            if not dry_run:
                reject_into(path, dirs["rejected"], reason)

        for path, reason in unsafe:
            _reject(path, reason)

        bank_ready = False
        for path in good:
            try:
                raw = read_capped(path, cfg.max_file_bytes)
                meta, body = parse_note(path.name, raw)
            except (MembraneError, OSError, ValueError) as exc:
                msg = str(exc)
                _reject(path, msg if msg.startswith(("too-large", "not-utf8", "parse-error"))
                        else f"parse-error: {msg}")
                continue
            content = (body or "").strip()
            reason = scanner.scan(content) or scanner.scan(raw)
            if not reason and echo_lines and (_line_hashes(content) & echo_lines):
                reason = "echo-loop"
            declared = (meta.get("sensitivity") or "").strip()
            sensitivity = None
            if not reason:
                try:
                    sensitivity = _scanner.classify_sensitivity(content, declared or None)
                except ValueError:
                    reason = f"invalid-sensitivity:{declared[:20]}"
            if reason:
                _reject(path, reason)
                continue
            digest = _scanner.content_hash(content)
            if digest in items or digest in seen_this_run:
                counts["duplicate"] += 1
                events.append({"file": path.name, "action": "duplicate", "sha256": digest[:12]})
                if not dry_run:
                    move_into(path, dirs["processed"])
                continue
            seen_this_run.add(digest)
            author = re.sub(r"[^A-Za-z0-9_.:-]", "-", (meta.get("author") or meta.get("bot") or cfg.source_label))[:64]
            as_of = (meta.get("as_of") or "").strip() or _now().isoformat(timespec="seconds")
            if dry_run:
                counts["would_retain"] += 1
                events.append({"file": path.name, "action": "would_retain", "sensitivity": sensitivity,
                               "sha256": digest[:12]})
                continue
            if client is None:
                raise MembraneError("a Hindsight client is required unless dry_run")
            try:
                if not bank_ready:
                    events.append({"bank": cfg.shared_bank, "action": "bank_" + client.ensure_bank(cfg.shared_bank)})
                    bank_ready = True
                op_id = str(uuid.uuid5(uuid.NAMESPACE_URL, f"membrane:{cfg.shared_bank}:{digest}"))
                doc_id = f"membrane-{digest[:16]}"
                item = {
                    "content": content,
                    "context": f"curated note shared through Hermes Membrane by {author}",
                    "timestamp": as_of,
                    "document_id": doc_id,
                    "tags": ["source:membrane", f"author:{author}", f"sensitivity:{sensitivity}"],
                    "metadata": {"source": "membrane", "author": author, "as_of": as_of,
                                 "sensitivity": sensitivity, "content_hash": digest},
                }
                payload = client.retain_async(cfg.shared_bank, item, op_id)
            except (HindsightError, BankIsolationError) as exc:
                counts["failed"] += 1
                events.append({"file": path.name, "action": "failed", "error": str(exc)[:300]})
                continue
            dest = move_into(path, dirs["processed"])
            items[digest] = {
                "file": dest.name,
                "queued_at": _now().isoformat(timespec="seconds"),
                "operation_id": payload.get("operation_id") or op_id,
                "document_id": doc_id,
                "author": author,
                "sensitivity": sensitivity,
            }
            write_json(state_path, state)
            counts["retained"] += 1
            events.append({"file": path.name, "action": "retained", "sensitivity": sensitivity,
                           "sha256": digest[:12]})
        if not dry_run:
            _record_run(dirs["state"], "ingest", counts)
    return {"ok": counts["failed"] == 0, "dry_run": dry_run, "bank": cfg.shared_bank,
            "counts": counts, "events": events}


def _record_run(state_dir: Path, kind: str, counts: dict[str, Any]) -> None:
    path = state_dir / "last_run.json"
    data = read_json(path, {})
    if not isinstance(data, dict):
        data = {}
    data[kind] = {"at": _now().isoformat(timespec="seconds"), "counts": counts}
    write_json(path, data)


# ---------------------------------------------------------------------------
# Export
# ---------------------------------------------------------------------------

def _memory_text(row: dict[str, Any]) -> str:
    text = str(row.get("text") or row.get("content") or "").strip()
    return re.sub(r"\s*\|\s*When:\s*\S+\s*$", "", text).strip()


def _memory_when(row: dict[str, Any]) -> str:
    for key in ("mentioned_at", "occurred_start", "date", "created_at", "updated_at"):
        val = row.get(key)
        if not val:
            continue
        try:
            dt = datetime.fromisoformat(str(val).replace("Z", "+00:00"))
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=timezone.utc)
            return dt.astimezone().strftime("%Y-%m-%d %H:%M %Z").strip()
        except ValueError:
            return str(val)[:16].replace("T", " ")
    return ""


def _clip(text: str, n: int = 240) -> str:
    text = re.sub(r"\s+", " ", text).strip()
    text = text.replace("<", "‹").replace(">", "›")  # no raw HTML in the digest
    return text if len(text) <= n else text[: n - 1].rstrip() + "…"


def build_digest(cfg: MembraneConfig, sections: dict[str, list[dict[str, Any]]],
                 scanner: _scanner.Scanner, now: datetime | None = None) -> tuple[str, set[str]]:
    now = now or _now()
    lines = [
        "# Hermes Membrane digest",
        "",
        _scanner.DIGEST_SOURCE_LINE,
        f"tag: {_scanner.DIGEST_TAG}",
        f"generated: {now.isoformat(timespec='seconds')}",
        f"shared_bank: {cfg.shared_bank}",
        "",
        "> Read-only export. Do not copy this file, or lines from it, back into the inbox.",
        "",
    ]
    line_hashes: set[str] = set()
    cap = cfg.digest_max_lines
    truncated = False
    for bank in (cfg.shared_bank, *cfg.export_banks):
        rows = sections.get(bank) or []
        shown: list[str] = []
        redacted = 0
        for row in rows:
            text = _memory_text(row)
            if not text:
                continue
            if scanner.scan(text):
                redacted += 1
                continue
            clipped = _clip(text)
            when = _memory_when(row)
            shown.append(f"- ({when}) {clipped}" if when else f"- {clipped}")
            line_hashes |= _line_hashes(clipped)
            if len(shown) >= cfg.per_bank_limit:
                break
        role = "shared" if bank == cfg.shared_bank else "read-only"
        header = f"## {bank} [{role}] ({len(shown)} shown" + (f", {redacted} redacted" if redacted else "") + ")"
        block = [header, *(shown or ["- (no recent non-sensitive memories)"]), ""]
        if len(lines) + len(block) > cap - 1:
            truncated = True
            break
        lines.extend(block)
    if truncated:
        lines.append(f"- …truncated to {cap} lines")
    return "\n".join(lines).rstrip() + "\n", line_hashes


def export_digest(cfg: MembraneConfig, client: HindsightClient, *, dry_run: bool = False,
                  scanner: _scanner.Scanner | None = None) -> dict[str, Any]:
    scanner = scanner or _scanner.build_scanner(cfg.extra_block_patterns, cfg.disabled_categories)
    # Dry run: no folders, no lock, no files. The digest is only previewed.
    dirs = ensure_layout(cfg, create=True) if not dry_run else None
    start = (datetime.now(timezone.utc) - timedelta(days=cfg.digest_lookback_days)).strftime("%Y-%m-%dT%H:%M:%SZ")
    sections: dict[str, list[dict[str, Any]]] = {}
    warnings: list[str] = []
    for bank in (cfg.shared_bank, *cfg.export_banks):
        try:
            sections[bank] = client.list_memories(bank, limit=cfg.per_bank_limit * 2, start_date=start)
        except (HindsightError, BankIsolationError) as exc:
            warnings.append(f"{bank}: {exc}")
            sections[bank] = []
    text, hashes = build_digest(cfg, sections, scanner)
    # Belt and braces: the whole digest must pass every non-echo rule.
    residual = scanner.scan(text.replace(_scanner.DIGEST_SOURCE_LINE, "").replace(_scanner.DIGEST_TAG, ""))
    if residual and residual != "empty":
        return {"ok": False, "error": f"digest failed final sensitivity pass ({residual}); not written",
                "warnings": warnings}
    dest = (dirs["hermes-digest"] if dirs else cfg.digest_dir) / DIGEST_FILENAME
    result = {"ok": True, "dry_run": dry_run, "path": str(dest), "lines": len(text.splitlines()),
              "banks": {b: len(r) for b, r in sections.items()}, "warnings": warnings}
    if dry_run:
        result["preview"] = text
        return result
    assert dirs is not None
    with run_lock(dirs["state"]):
        atomic_write_text(dest, text)
        write_json(dirs["state"] / "digest-lines.json",
                   {"generated": _now().isoformat(timespec="seconds"), "hashes": sorted(hashes)})
        _record_run(dirs["state"], "export", {"lines": result["lines"], "banks": result["banks"]})
    return result


# ---------------------------------------------------------------------------
# Status / Hindsight check
# ---------------------------------------------------------------------------

def _count_files(d: Path) -> int:
    if not d.is_dir():
        return 0
    return sum(1 for p in d.iterdir() if not p.name.startswith(".") and not p.name.endswith(".reason.txt")
               and not p.is_dir())


def status(cfg: MembraneConfig, client: HindsightClient | None) -> dict[str, Any]:
    base = cfg.base_dir
    out: dict[str, Any] = {
        "ok": True,
        "base_dir": str(base),
        "shared_bank": cfg.shared_bank,
        "export_banks": list(cfg.export_banks),
        "folders_exist": base.is_dir(),
        "counts": {name: _count_files(base / name) for name in ("inbox", "processed", "rejected")},
    }
    last = read_json(base / "state" / "last_run.json", {})
    out["last_run"] = last if isinstance(last, dict) else {}
    digest = base / "hermes-digest" / DIGEST_FILENAME
    if digest.is_file() and not digest.is_symlink():
        age_h = (datetime.now().timestamp() - digest.stat().st_mtime) / 3600
        out["digest"] = {"path": str(digest), "age_hours": round(age_h, 2), "fresh": age_h <= FRESH_HOURS}
    else:
        out["digest"] = {"path": str(digest), "exists": False, "fresh": False}
    if client is not None:
        try:
            info = client.bank_info(cfg.shared_bank)
            out["bank"] = {"reachable": True, "exists": info is not None,
                           "fact_count": (info or {}).get("fact_count"),
                           "last_write_at": (info or {}).get("last_write_at")}
        except HindsightError as exc:
            out["bank"] = {"reachable": False, "error": str(exc)[:200]}
    return out


def _hermes_home() -> Path:
    try:
        from hermes_constants import get_hermes_home  # public helper used by plugins
        return Path(get_hermes_home())
    except Exception:
        return Path(os.environ.get("HERMES_HOME") or (Path.home() / ".hermes"))


def _as_list(val: Any) -> list[str]:
    if val is None:
        return []
    if isinstance(val, str):
        text = val.strip()
        if text.startswith("["):
            with contextlib.suppress(json.JSONDecodeError):
                val = json.loads(text)
        if isinstance(val, str):
            return [v.strip() for v in val.split(",") if v.strip()]
    if isinstance(val, (list, tuple)):
        return [str(v).strip() for v in val if str(v).strip()]
    return []


def recall_snippet(shared_bank: str) -> str:
    return json.dumps({"recall_additional_banks": [shared_bank], "recall_max_tokens_mode": "split"}, indent=2)


def inspect_hindsight_config(path: Path, shared_bank: str) -> dict[str, Any]:
    """Read only the recall wiring keys from a Hindsight Hermes plugin config.

    Never returns credentials: only bank ids, recall mode and api_url host.
    """
    res: dict[str, Any] = {"path": str(path), "exists": False}
    if path.is_symlink() or not path.is_file():
        return res
    res["exists"] = True
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError, UnicodeDecodeError) as exc:
        res.update({"readable": False, "error": f"unreadable: {type(exc).__name__}"})
        return res
    if not isinstance(data, dict):
        res.update({"readable": False, "error": "not a JSON object"})
        return res
    extra = _as_list(data.get("recall_additional_banks", data.get("recallAdditionalBanks")))
    own = str(data.get("bank_id") or data.get("bankId") or "")
    res.update({
        "readable": True,
        "bank_id": own or None,
        "recall_additional_banks": extra,
        "recall_max_tokens_mode": data.get("recall_max_tokens_mode") or data.get("recallMaxTokensMode"),
        "wired": shared_bank in extra,
        "writes_into_shared_bank": own == shared_bank,
    })
    api_url = data.get("api_url") or data.get("apiUrl")
    if isinstance(api_url, str) and api_url:
        res["api_url"] = re.sub(r"//[^@/]*@", "//", api_url)  # drop userinfo if any
    return res


def check_hindsight(cfg: MembraneConfig, client: HindsightClient, *, hermes_home: Path | None = None,
                    all_profiles: bool = False) -> dict[str, Any]:
    out: dict[str, Any] = {"hindsight_url": cfg.hindsight_url, "shared_bank": cfg.shared_bank}
    problems: list[str] = []
    try:
        health = client.health()
        out["server"] = {"reachable": True, "status": health.get("status"), "api_version": client.version()}
    except HindsightError as exc:
        out["server"] = {"reachable": False, "error": str(exc)[:200]}
        problems.append("Hindsight server is not reachable at hindsight_url")
    if out["server"].get("reachable"):
        try:
            info = client.bank_info(cfg.shared_bank)
            out["shared_bank_exists"] = info is not None
            out["shared_bank_fact_count"] = (info or {}).get("fact_count")
            if info is None:
                out["note"] = "shared bank is created on the first successful ingest"
        except HindsightError as exc:
            problems.append(f"could not list banks: {str(exc)[:120]}")
    home = hermes_home or _hermes_home()
    candidates = [home / "hindsight" / "config.json", Path.home() / ".hindsight" / "config.json"]
    active = next((p for p in candidates if p.is_file()), candidates[0])
    cfg_report = inspect_hindsight_config(active, cfg.shared_bank)
    out["hermes_hindsight_config"] = cfg_report
    if not cfg_report.get("exists"):
        problems.append("no Hindsight Hermes plugin config found for this profile")
    elif not cfg_report.get("wired"):
        problems.append("recall_additional_banks does not include the shared bank")
    if cfg_report.get("writes_into_shared_bank"):
        problems.append("this profile's own bank_id is the shared bank; give the agent its own bank")
    if all_profiles:
        root = home.parent.parent if home.parent.name == "profiles" else home
        profiles = {}
        for p in sorted((root / "profiles").glob("*/hindsight/config.json")):
            r = inspect_hindsight_config(p, cfg.shared_bank)
            profiles[p.parent.parent.name] = {"wired": r.get("wired", False),
                                              "writes_into_shared_bank": r.get("writes_into_shared_bank", False)}
        default_cfg = root / "hindsight" / "config.json"
        if default_cfg.is_file():
            r = inspect_hindsight_config(default_cfg, cfg.shared_bank)
            profiles["default"] = {"wired": r.get("wired", False),
                                   "writes_into_shared_bank": r.get("writes_into_shared_bank", False)}
        out["profiles"] = profiles
        unwired = sorted(k for k, v in profiles.items() if not v["wired"])
        if unwired:
            problems.append(f"profiles not wired: {', '.join(unwired)}")
    if problems and any("recall_additional_banks" in p or "not wired" in p or "no Hindsight" in p for p in problems):
        out["fix"] = {
            "file": str(active),
            "merge_json": recall_snippet(cfg.shared_bank),
            "hint": "Merge these keys into the Hindsight plugin's config.json (Hindsight Hermes plugin "
                    ">= 2.0.0), then start a new session.",
        }
    out["problems"] = problems
    out["ok"] = not problems
    return out


# ---------------------------------------------------------------------------
# Dashboard metrics
# ---------------------------------------------------------------------------

def _reason_category(reason: str) -> str:
    text = (reason or "").strip()
    if not text:
        return "unknown"
    first = text.splitlines()[0]
    m = re.match(r"(parse-error|too-large|not-utf8|invalid-sensitivity)", first)
    return m.group(1) if m else first[:40]


def metrics(cfg: MembraneConfig) -> dict[str, Any]:
    """Read-only folder metrics for the dashboard: rejected breakdown, digest facts, last sync."""
    base = cfg.base_dir
    breakdown: dict[str, int] = {}
    rejected_dir = base / "rejected"
    if rejected_dir.is_dir() and not rejected_dir.is_symlink():
        for p in rejected_dir.glob("*.reason.txt"):
            if p.is_symlink():
                continue
            try:
                cat = _reason_category(p.read_text(encoding="utf-8", errors="replace")[:200])
            except OSError:
                cat = "unknown"
            breakdown[cat] = breakdown.get(cat, 0) + 1
    digest = base / "hermes-digest" / DIGEST_FILENAME
    digest_info: dict[str, Any] = {"exists": False}
    if digest.is_file() and not digest.is_symlink():
        try:
            text = digest.read_text(encoding="utf-8", errors="replace")[:512 * 1024]
        except OSError:
            text = ""
        gen = re.search(r"(?m)^generated:\s*(\S+)", text)
        age_h = (datetime.now().timestamp() - digest.stat().st_mtime) / 3600
        digest_info = {
            "exists": True,
            "lines": len(text.splitlines()),
            "facts": sum(1 for line in text.splitlines() if line.startswith("- ") and "(no recent" not in line),
            "generated": gen.group(1) if gen else None,
            "age_hours": round(age_h, 2),
            "fresh": age_h <= FRESH_HOURS,
        }
    last = read_json(base / "state" / "last_run.json", {})
    stamps = [v.get("at") for v in (last.values() if isinstance(last, dict) else []) if isinstance(v, dict)]
    state = read_json(base / "state" / "ingested.json", {"items": {}})
    shared = len(state.get("items", {})) if isinstance(state, dict) and isinstance(state.get("items"), dict) else 0
    return {
        "rejected_by_category": dict(sorted(breakdown.items(), key=lambda kv: (-kv[1], kv[0]))),
        "digest": digest_info,
        "last_sync": max((s for s in stamps if s), default=None),
        "notes_shared_total": shared,
    }
