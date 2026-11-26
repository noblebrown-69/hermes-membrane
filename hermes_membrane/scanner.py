"""Fail-closed sensitivity scanner for Hermes Membrane.

Every note crossing the membrane (inbox -> shared bank, and shared bank ->
digest) is checked here. First matching rule wins. A rule that cannot be
evaluated (bad custom regex, unknown category) fails the whole scan closed.

The core categories ``echo-loop`` and ``secrets`` can never be disabled.
"""
from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass, field
from typing import Iterable

# Markers stamped on every exported digest. A file carrying them is a digest
# copy and must never be ingested again (anti-echo).
DIGEST_TAG = "membrane-digest"
DIGEST_SOURCE_LINE = "source: hindsight"

CORE_CATEGORIES = ("echo-loop", "secrets")

_BUILTIN_RULES: list[tuple[str, str]] = [
    (
        "echo-loop",
        r"(?im)(?:^\s*source\s*[:=]\s*hindsight\b|\b" + re.escape(DIGEST_TAG) + r"\b)",
    ),
    (
        "secrets",
        r"(?is)("
        r"\b(?:api[_-]?key|client[_-]?secret|secret[_-]?key|private[_-]?key|access[_-]?key"
        r"|auth[_-]?token|access[_-]?token|id[_-]?token|refresh[_-]?token|bearer)\b\s*[:=]"
        r"|\bpass(?:word|wd|phrase)\s*[:=]"
        r"|\b(?:authorization|x-api-key)\s*:"
        r"|\bbearer\s+[A-Za-z0-9._~+/-]{20,}"
        r"|-----BEGIN (?:[A-Z]+ )?PRIVATE KEY-----"
        r"|\b(?:sk-[A-Za-z0-9_-]{16,}|ghp_[A-Za-z0-9]{20,}|gho_[A-Za-z0-9]{20,}"
        r"|github_pat_[A-Za-z0-9_]{20,}|xox[baprs]-[A-Za-z0-9-]{10,}"
        r"|AKIA[0-9A-Z]{16}|AIza[0-9A-Za-z_-]{30,}|hf_[A-Za-z0-9]{30,}"
        r"|glpat-[A-Za-z0-9_-]{20,})\b"
        r"|\beyJ[A-Za-z0-9_-]{10,}\.eyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}"
        r")",
    ),
    (
        "medical",
        r"(?is)("
        r"\b(?:prescriptions?|medications?|dosage|mg/day|diagnosed with"
        r"|therap(?:y|ist) session|lab results?|biopsy|blood[- ]?work)\b"
        r"|\b(?:inbody|dexa|dxa)\b"
        r"|\b(?:body[- ]?fat|bone[- ]?density|a1c|hba1c|cholesterol|bmi)\b"
        r"|\b(?:blood[- ]?pressure|bp)\b\s*[:=]?\s*\d{2,3}\s*/\s*\d{2,3}"
        r"|\b(?:weighs?|weight)\b(?:\s*[:=]|\s+is)?\s*\d{2,3}(?:\.\d+)?\s*"
        r"(?:lb|lbs|pounds|kg|kgs|kilos)\b"
        r")",
    ),
    (
        "financial",
        r"(?is)("
        r"\b(?:salary|compensation|paycheck|wages?|bonus|net worth)\b[^.\n]{0,40}\$"
        r"|\b(?:bank|checking|savings|brokerage|routing)\s+account\b"
        r"|\b(?:routing|iban|swift|account)\s*(?:number|no\.?|#)"
        r"|\b(?:credit|debit|visa|mastercard|amex)\s+card\b"
        r"|\bssn\b|\bsocial security (?:number|no)\b|\b\d{3}-\d{2}-\d{4}\b"
        r"|(?<![\d.])(?:\d[ -]?){13,19}(?![\d.])"
        r")",
    ),
    (
        "pii-contact",
        r"(?is)("
        r"\b[A-Z0-9._%+-]+@[A-Z0-9.-]+\.[A-Z]{2,}\b"
        r"|(?<![\w.])(?:\+?1[-.\s]?)?\(?\d{3}\)?[-.\s]\d{3}[-.\s]\d{4}\b"
        r"|(?-i:\b\d{1,5}\s+(?:[A-Z][A-Za-z0-9.'-]*\s+){1,3}(?:Street|St|Avenue|Ave|Road|Rd|"
        r"Boulevard|Blvd|Lane|Ln|Drive|Dr|Court|Ct|Way|Place|Pl|Circle|Cir)\b)"
        r"|\b(?:date of birth|dob)\b\s*[:=]"
        r")",
    ),
    (
        "job-search",
        r"(?is)("
        r"\b(?:recruiters?|hiring\s+managers?|job[- ]search(?:ing)?)\b"
        r"|\b(?:applied|applying)\s+(?:to|at|for)\s+(?:an?\s+|the\s+)?(?:jobs?|roles?|positions?|openings?)\b"
        r"|\bjob\s+applications?\b"
        r"|\b(?:phone\s+screen|onsite\s+loop|offer\s+letter|salary\s+negotiation"
        r"|interview(?:ed|s|ing)?\s+with)\b"
        r"|\bresume\s+(?:sent|submitted|attached)\b"
        r")",
    ),
    (
        "private-draft",
        r"(?im)("
        r"\b(?:unpublished|embargoed?|under embargo|confidential|do not share"
        r"|not for (?:sharing|distribution)|private draft)\b"
        r"|^\s*(?:private|draft|embargo)\s*:\s*(?:true|yes|1)\s*$"
        r")",
    ),
]

BUILTIN_CATEGORIES = tuple(name for name, _ in _BUILTIN_RULES)

# Internal-but-allowed hints: these do not block, they label a note P1.
_P1_HINT = re.compile(
    r"(?is)("
    r"~/[A-Za-z0-9._-]+/"
    r"|/home/\w+|/Users/\w+|[A-Z]:\\\\Users\\\\"
    r"|\b(?:127\.0\.0\.1|localhost)\b"
    r"|\b(?:10|192\.168|172\.(?:1[6-9]|2\d|3[01]))\.\d{1,3}\.\d{1,3}"
    r"|\b(?:internal only|not for publication|do not publish)\b"
    r")"
)

SENSITIVITY_LABELS = ("P0", "P1")


class ScannerConfigError(ValueError):
    """A custom rule or category could not be compiled; scanning fails closed."""


@dataclass
class Scanner:
    """Compiled rule set. Build with :func:`build_scanner`."""

    rules: list[tuple[str, re.Pattern[str]]] = field(default_factory=list)

    def scan(self, text: str | None) -> str | None:
        """Return the first blocking category, or ``None`` when the text may pass."""
        if text is None or not str(text).strip():
            return "empty"
        blob = str(text)
        for name, pat in self.rules:
            try:
                if pat.search(blob):
                    return name
            except Exception:  # pragma: no cover - re errors at match time are rare
                return f"scanner-error:{name}"
        return None

    @property
    def categories(self) -> list[str]:
        return [name for name, _ in self.rules]


def build_scanner(
    extra_patterns: Iterable[str] | None = None,
    disabled_categories: Iterable[str] | None = None,
) -> Scanner:
    """Compile the built-in rules plus user extras.

    ``extra_patterns`` entries look like ``"name=regex"`` (or a bare regex,
    filed under ``custom``). ``disabled_categories`` may switch off optional
    built-ins, never ``echo-loop`` or ``secrets``.
    """
    disabled = {str(c).strip().lower() for c in (disabled_categories or []) if str(c).strip()}
    unknown = disabled - set(BUILTIN_CATEGORIES)
    if unknown:
        raise ScannerConfigError(f"unknown disabled_categories: {sorted(unknown)}")
    core_hit = disabled & set(CORE_CATEGORIES)
    if core_hit:
        raise ScannerConfigError(f"core categories cannot be disabled: {sorted(core_hit)}")
    rules: list[tuple[str, re.Pattern[str]]] = []
    for name, src in _BUILTIN_RULES:
        if name in disabled:
            continue
        rules.append((name, re.compile(src)))
    for raw in extra_patterns or []:
        raw = str(raw)
        if not raw.strip():
            continue
        name, sep, src = raw.partition("=")
        if not sep or not re.fullmatch(r"[a-z0-9][a-z0-9_-]{0,40}", name.strip()):
            name, src = "custom", raw
        try:
            rules.append((name.strip(), re.compile(src, re.IGNORECASE)))
        except re.error as exc:
            raise ScannerConfigError(f"bad extra pattern {raw!r}: {exc}") from exc
    return Scanner(rules)


DEFAULT_SCANNER = build_scanner()


def scan_sensitivity(text: str | None, scanner: Scanner | None = None) -> str | None:
    return (scanner or DEFAULT_SCANNER).scan(text)


def classify_sensitivity(text: str, declared: str | None = None) -> str:
    """Return ``P0`` (shareable) or ``P1`` (internal but allowed).

    A declared label other than P0/P1 raises ``ValueError`` (caller rejects).
    """
    if declared is not None and str(declared).strip():
        label = str(declared).strip().upper()
        if label in SENSITIVITY_LABELS:
            # Never downgrade: a P0 claim on text with internal hints is P1.
            if label == "P0" and _P1_HINT.search(text or ""):
                return "P1"
            return label
        raise ValueError(f"invalid sensitivity {declared!r} (want P0 or P1)")
    return "P1" if _P1_HINT.search(text or "") else "P0"


def content_hash(text: str) -> str:
    """SHA-256 of whitespace-normalized content (line endings, trailing space)."""
    norm = (text or "").replace("\r\n", "\n").replace("\r", "\n")
    norm = "\n".join(line.rstrip() for line in norm.strip().split("\n")) + "\n"
    return hashlib.sha256(norm.encode("utf-8")).hexdigest()
