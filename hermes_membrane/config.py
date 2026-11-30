"""Settings for Hermes Membrane.

Resolution order (later wins): built-in defaults -> environment variables
(``MEMBRANE_*``) -> Hermes plugin settings (``plugins.entries.membrane.settings``
via ``ctx.get_config``) -> explicit overrides (CLI flags / tool args).

Profile settings beat the environment on purpose: one gateway can serve
several profiles, and the launch profile's env must not leak into the others.
The env layer stays as a fallback for systemd / cron runs.
"""
from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass, field, fields, replace
from pathlib import Path
from typing import Any, Callable, Mapping

BANK_ID_RE = re.compile(r"^[a-z0-9][a-z0-9_.-]{0,63}$")


class ConfigError(ValueError):
    pass


@dataclass(frozen=True)
class MembraneConfig:
    base_dir: Path = field(default_factory=lambda: Path.home() / "Shared-Memory")
    shared_bank: str = "shared-memory"
    hindsight_url: str = "http://127.0.0.1:8888"
    export_banks: tuple[str, ...] = ()
    digest_lookback_days: int = 14
    per_bank_limit: int = 12
    digest_max_lines: int = 200
    max_file_bytes: int = 256 * 1024
    http_timeout: float = 20.0
    source_label: str = "cloud-assistant"
    extra_block_patterns: tuple[str, ...] = ()
    disabled_categories: tuple[str, ...] = ()

    # Derived folders -----------------------------------------------------
    @property
    def inbox(self) -> Path:
        return self.base_dir / "inbox"

    @property
    def processed(self) -> Path:
        return self.base_dir / "processed"

    @property
    def rejected(self) -> Path:
        return self.base_dir / "rejected"

    @property
    def digest_dir(self) -> Path:
        return self.base_dir / "hermes-digest"

    @property
    def state_dir(self) -> Path:
        return self.base_dir / "state"

    def validate(self) -> "MembraneConfig":
        if not BANK_ID_RE.match(self.shared_bank):
            raise ConfigError(f"shared_bank {self.shared_bank!r} is not a valid bank id")
        for b in self.export_banks:
            if not BANK_ID_RE.match(b):
                raise ConfigError(f"export_banks entry {b!r} is not a valid bank id")
        if not re.match(r"^https?://[^\s/]+", self.hindsight_url or ""):
            raise ConfigError(f"hindsight_url {self.hindsight_url!r} must be http(s)://host[:port]")
        if self.max_file_bytes <= 0 or self.max_file_bytes > 8 * 1024 * 1024:
            raise ConfigError("max_file_bytes must be between 1 and 8 MiB")
        if not (1 <= self.per_bank_limit <= 200):
            raise ConfigError("per_bank_limit must be 1..200")
        if not (20 <= self.digest_max_lines <= 5000):
            raise ConfigError("digest_max_lines must be 20..5000")
        if not (1 <= self.digest_lookback_days <= 365):
            raise ConfigError("digest_lookback_days must be 1..365")
        if not re.fullmatch(r"[A-Za-z0-9_.:-]{1,64}", self.source_label or ""):
            raise ConfigError("source_label must be 1-64 chars of [A-Za-z0-9_.:-]")
        return self


_KEYS = {f.name for f in fields(MembraneConfig)}
_TUPLE_KEYS = {"export_banks", "extra_block_patterns", "disabled_categories"}
_INT_KEYS = {"digest_lookback_days", "per_bank_limit", "digest_max_lines", "max_file_bytes"}
_FLOAT_KEYS = {"http_timeout"}


def _coerce(key: str, value: Any) -> Any:
    if key == "base_dir":
        return Path(os.path.expanduser(str(value))).absolute()
    if key in _TUPLE_KEYS:
        if value is None:
            return ()
        if isinstance(value, str):
            text = value.strip()
            if not text:
                return ()
            if text.startswith("["):
                try:
                    value = json.loads(text)
                except json.JSONDecodeError as exc:
                    raise ConfigError(f"{key}: invalid JSON list ({exc})") from exc
            else:
                sep = "\n" if key == "extra_block_patterns" else ","
                value = [v for v in text.split(sep)]
        if not isinstance(value, (list, tuple)):
            raise ConfigError(f"{key} must be a list")
        return tuple(str(v).strip() for v in value if str(v).strip())
    if key in _INT_KEYS:
        try:
            return int(value)
        except (TypeError, ValueError) as exc:
            raise ConfigError(f"{key} must be an integer") from exc
    if key in _FLOAT_KEYS:
        try:
            return float(value)
        except (TypeError, ValueError) as exc:
            raise ConfigError(f"{key} must be a number") from exc
    return str(value).strip()


def apply_overrides(cfg: MembraneConfig, values: Mapping[str, Any] | None) -> MembraneConfig:
    if not values:
        return cfg
    changes = {}
    for key, value in values.items():
        if key not in _KEYS or value is None or (isinstance(value, str) and value == ""):
            continue
        changes[key] = _coerce(key, value)
    return replace(cfg, **changes) if changes else cfg


def env_values(environ: Mapping[str, str] | None = None) -> dict[str, str]:
    env = os.environ if environ is None else environ
    out = {}
    for key in _KEYS:
        name = "MEMBRANE_" + key.upper()
        if env.get(name):
            out[key] = env[name]
    return out


def load_config(
    getter: Callable[[str], Any] | None = None,
    overrides: Mapping[str, Any] | None = None,
    environ: Mapping[str, str] | None = None,
) -> MembraneConfig:
    """Build a validated config. ``getter`` is ``ctx.get_config`` inside Hermes."""
    cfg = apply_overrides(MembraneConfig(), env_values(environ))
    if getter is not None:
        plugin_values = {}
        for key in _KEYS:
            try:
                val = getter(key)
            except Exception:
                val = None
            if val is not None:
                plugin_values[key] = val
        cfg = apply_overrides(cfg, plugin_values)
    cfg = apply_overrides(cfg, overrides)
    if cfg.shared_bank in cfg.export_banks:
        cfg = replace(cfg, export_banks=tuple(b for b in cfg.export_banks if b != cfg.shared_bank))
    return cfg.validate()
