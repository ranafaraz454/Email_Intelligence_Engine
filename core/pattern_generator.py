"""Email candidate generation and company-pattern learning.

The module keeps the original :class:`PatternGenerator` API while separating
name and domain normalization.  Domain normalization is deliberately strict:
it preserves dots and a valid top-level domain instead of applying the name
cleaner to a host name.
"""

from __future__ import annotations

import json
import re
import threading
from collections.abc import Mapping, Sequence
from pathlib import Path
from urllib.parse import urlsplit

from config import Config
from core.logger import log


_NAME_RE = re.compile(r"[^a-z]")
_LABEL_RE = re.compile(r"^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?$")
_ALLOWED_PATTERN_FIELDS = frozenset(
    {"first", "last", "f", "l", "m", "first1", "last1"}
)


def clean_name(value: object) -> str:
    """Return an ASCII lowercase name token suitable for an email local part."""

    if value is None:
        return ""
    return _NAME_RE.sub("", str(value).strip().lower())


def is_valid_domain(value: object) -> bool:
    """Return whether *value* is a normalized, registrable DNS-style domain."""

    if not isinstance(value, str) or len(value) > 253 or "." not in value:
        return False

    labels = value.split(".")
    if len(labels) < 2 or any(not _LABEL_RE.fullmatch(label) for label in labels):
        return False

    tld = labels[-1]
    return len(tld) >= 2 and not tld.isdigit()


def normalize_domain(value: object) -> str:
    """Normalize a website/domain value without removing dots or its TLD.

    URLs, host names, ports, paths, and Unicode domain names are accepted.  The
    return value is lower-case IDNA ASCII without a leading ``www.``.  Invalid
    inputs return an empty string so callers can skip unsafe candidate output.
    """

    if value is None:
        return ""

    raw = str(value).strip()
    if not raw:
        return ""

    candidate = raw if "://" in raw else f"//{raw}"
    try:
        host = urlsplit(candidate).hostname
    except ValueError:
        return ""

    if not host:
        return ""

    host = host.rstrip(".").lower()
    if host.startswith("www."):
        host = host[4:]

    try:
        normalized = host.encode("idna").decode("ascii")
    except UnicodeError:
        return ""

    return normalized if is_valid_domain(normalized) else ""


def is_valid_pattern(pattern: object) -> bool:
    """Return whether a pattern uses only supported named replacement fields."""

    if not isinstance(pattern, str) or not pattern.strip():
        return False

    try:
        fields = [
            field_name
            for _, field_name, _, _ in __import__("string").Formatter().parse(pattern)
            if field_name is not None
        ]
    except ValueError:
        return False

    return bool(fields) and all(field in _ALLOWED_PATTERN_FIELDS for field in fields)


def format_email_local_part(
    pattern: str,
    first_name: object,
    middle_name: object,
    last_name: object,
) -> str:
    """Format one approved pattern into a normalized email local part."""

    if not is_valid_pattern(pattern):
        return ""

    first = clean_name(first_name)
    middle = clean_name(middle_name)
    last = clean_name(last_name)
    values = {
        "first": first,
        "last": last,
        "f": first[:1],
        "l": last[:1],
        "m": middle[:1],
        "first1": first[:1],
        "last1": last[:1],
    }

    try:
        local = pattern.format(**values).strip("._-")
    except (KeyError, ValueError):
        return ""

    return local if local and "@" not in local else ""


class PatternGenerator:
    """Generate candidate emails and learn patterns per company domain."""

    def __init__(self):
        self.lock = threading.RLock()
        self.stats_lock = threading.Lock()
        self.pattern_file = Path(
            getattr(Config, "PATTERN_FILE", "database/company_patterns.json")
        )
        self.company_memory: dict[str, str] = {}
        self.legacy_company_memory: dict[str, str] = {}
        self.total_generated = 0
        self.total_companies = 0
        self.total_cached = 0
        self.default_patterns = [
            "{first}.{last}",
            "{first}{last}",
            "{f}{last}",
            "{first}{l}",
            "{first}",
            "{last}",
            "{f}.{last}",
            "{first}_{last}",
            "{first}-{last}",
            "{last}.{first}",
            "{last}{first}",
            "{last}_{first}",
            "{last}-{first}",
            "{f}{l}",
            "{first}{last1}",
            "{first1}{last}",
            "{first}.{l}",
            "{f}.{l}",
            "{first}_{l}",
            "{f}_{last}",
            "{first}-{l}",
            "{f}-{last}",
            "{last}.{f}",
            "{last}_{f}",
            "{last}-{f}",
            "{f}{m}{last}",
            "{first}{m}",
            "{f}{last}{m}",
            "{m}{last}",
            "{first}{m}{last}",
            "{first}1",
            "{first}.{last}1",
            "{f}{last}1",
            "{first}_{last}1",
            "{first}-{last}1",
        ]
        self._load_memory()

    @staticmethod
    def clean(value: object) -> str:
        """Backward-compatible alias for the original name cleaner."""

        return clean_name(value)

    @staticmethod
    def normalize_domain(value: object) -> str:
        """Expose the domain helper through the historical class API."""

        return normalize_domain(value)

    @staticmethod
    def _extract_pattern(value: object) -> str | None:
        """Read either supported persisted pattern-memory representation."""

        if isinstance(value, str) and is_valid_pattern(value):
            return value
        if isinstance(value, Mapping):
            pattern = value.get("pattern")
            if isinstance(pattern, str) and is_valid_pattern(pattern):
                return pattern
        return None

    def _load_memory(self) -> None:
        """Load canonical and legacy pattern-memory entries without data loss."""

        try:
            if not self.pattern_file.exists():
                return

            with self.pattern_file.open("r", encoding="utf-8") as handle:
                raw_memory = json.load(handle)

            if not isinstance(raw_memory, Mapping):
                raise ValueError("pattern memory must be a JSON object")

            with self.lock:
                for raw_domain, raw_value in raw_memory.items():
                    pattern = self._extract_pattern(raw_value)
                    if pattern is None:
                        continue

                    domain = normalize_domain(raw_domain)
                    if domain:
                        self.company_memory[domain] = pattern
                    else:
                        legacy_key = clean_name(raw_domain)
                        if legacy_key:
                            self.legacy_company_memory[legacy_key] = pattern

            log.info("Pattern Memory Loaded : %s", len(self.company_memory))
        except (OSError, ValueError, TypeError, json.JSONDecodeError) as exc:
            log.warning("Unable to load pattern memory : %s", exc)
            with self.lock:
                self.company_memory = {}
                self.legacy_company_memory = {}

    def _save_memory(self) -> None:
        """Atomically persist compatible string-valued pattern-memory records."""

        try:
            self.pattern_file.parent.mkdir(parents=True, exist_ok=True)
            with self.lock:
                memory = dict(self.legacy_company_memory)
                memory.update(self.company_memory)

            temporary_file = self.pattern_file.with_suffix(".tmp")
            with temporary_file.open("w", encoding="utf-8") as handle:
                json.dump(memory, handle, indent=2, sort_keys=True)
            temporary_file.replace(self.pattern_file)
            log.info("Pattern Memory Saved : %s", len(memory))
        except (OSError, TypeError, ValueError) as exc:
            log.error("Unable to save pattern memory : %s", exc)

    def remember_pattern(self, company_domain: object, pattern: object) -> None:
        """Store a valid pattern under its normalized, dotted domain."""

        domain = normalize_domain(company_domain)
        if not domain or not is_valid_pattern(pattern):
            return

        with self.lock:
            self.company_memory[domain] = str(pattern)
            self.legacy_company_memory.pop(clean_name(domain), None)

    def get_company_pattern(self, company_domain: object) -> str | None:
        """Get a pattern, including legacy entries written by prior versions."""

        domain = normalize_domain(company_domain)
        if not domain:
            return None

        with self.lock:
            pattern = self.company_memory.get(domain)
            if pattern is None:
                legacy_key = clean_name(domain)
                pattern = self.legacy_company_memory.get(legacy_key)
                if pattern:
                    self.company_memory[domain] = pattern
                    self.legacy_company_memory.pop(legacy_key, None)

        if pattern:
            with self.stats_lock:
                self.total_cached += 1
        return pattern

    def format_pattern(
        self,
        pattern: str,
        first: object,
        middle: object,
        last: object,
    ) -> str:
        """Backward-compatible wrapper around the pure local-part formatter."""

        return format_email_local_part(pattern, first, middle, last)

    @staticmethod
    def remove_duplicates(emails: Sequence[object]) -> list[str]:
        """Return non-empty candidate emails in first-seen, case-insensitive order."""

        seen: set[str] = set()
        result: list[str] = []
        for email in emails:
            if email is None:
                continue
            normalized = str(email).strip().lower()
            if normalized and normalized not in seen:
                seen.add(normalized)
                result.append(normalized)
        return result

    def generate(
        self,
        first_name: object,
        last_name: object,
        domain: object,
        middle_name: object = "",
    ) -> list[str]:
        """Generate unique candidates for a valid, normalized company domain."""

        normalized_domain = normalize_domain(domain)
        if not normalized_domain:
            return []

        company_pattern = self.get_company_pattern(normalized_domain)
        patterns = [company_pattern] if company_pattern else []
        patterns.extend(pattern for pattern in self.default_patterns if pattern not in patterns)

        candidates = []
        for pattern in patterns:
            local = self.format_pattern(pattern, first_name, middle_name, last_name)
            if local:
                candidates.append(f"{local}@{normalized_domain}")

        emails = self.remove_duplicates(candidates)
        with self.stats_lock:
            self.total_generated += len(emails)
        return emails

    def learn(
        self,
        company_domain: object,
        verified_email: object,
        first_name: object,
        last_name: object,
        middle_name: object = "",
    ) -> None:
        """Learn a supported pattern only when it exactly recreates an email."""

        domain = normalize_domain(company_domain)
        if not domain or verified_email is None:
            return

        email = str(verified_email).strip().lower()
        if email.count("@") != 1:
            return

        local, email_domain = email.rsplit("@", 1)
        if normalize_domain(email_domain) != domain:
            return

        for pattern in self.default_patterns:
            if self.format_pattern(pattern, first_name, middle_name, last_name) == local:
                self.remember_pattern(domain, pattern)
                log.info("Learned Pattern : %s -> %s", domain, pattern)
                return

    def generate_dataframe(self, df):
        """Generate pipe-delimited ``Email Candidates`` without changing column names."""

        required = ["First Name", "Last Name", "Company Domain"]
        missing = [column for column in required if column not in df.columns]
        if missing:
            raise ValueError(f"Missing required columns: {missing}")

        if "Email Candidates" not in df.columns:
            df["Email Candidates"] = ""

        total = len(df)
        log.info("Generating Patterns : %s records", f"{total:,}")
        has_middle_name = "Middle Name" in df.columns

        for position, (index, row) in enumerate(df.iterrows(), start=1):
            emails = self.generate(
                first_name=row["First Name"],
                last_name=row["Last Name"],
                middle_name=row["Middle Name"] if has_middle_name else "",
                domain=row["Company Domain"],
            )
            df.at[index, "Email Candidates"] = "|".join(emails)
            if position % 1000 == 0:
                log.info("Pattern Progress : %s/%s", f"{position:,}", f"{total:,}")

        domains = {normalize_domain(value) for value in df["Company Domain"]}
        with self.stats_lock:
            self.total_companies = len(domains - {""})
        return df

    def learn_dataframe(self, df):
        """Learn patterns from the existing ``Verified Email`` result column."""

        required = ["Company Domain", "First Name", "Last Name", "Verified Email"]
        if any(column not in df.columns for column in required):
            return 0

        learned = 0
        has_middle_name = "Middle Name" in df.columns
        for _, row in df.iterrows():
            before = self.get_company_pattern(row["Company Domain"])
            self.learn(
                company_domain=row["Company Domain"],
                verified_email=row["Verified Email"],
                first_name=row["First Name"],
                last_name=row["Last Name"],
                middle_name=row["Middle Name"] if has_middle_name else "",
            )
            after = self.get_company_pattern(row["Company Domain"])
            if after and after != before:
                learned += 1

        self._save_memory()
        log.info("Company Patterns Learned : %s", f"{learned:,}")
        return learned

    def get_statistics(self) -> dict[str, int]:
        """Return thread-safe generation and memory statistics."""

        with self.lock, self.stats_lock:
            return {
                "companies": self.total_companies,
                "generated_emails": self.total_generated,
                "cached_patterns": self.total_cached,
                "learned_patterns": len(self.company_memory),
            }

    def save(self) -> None:
        """Persist in-memory pattern data."""

        self._save_memory()

    def close(self) -> None:
        """Persist pattern data and emit final statistics."""

        self._save_memory()
        stats = self.get_statistics()
        log.info("=" * 60)
        log.info("PATTERN GENERATOR COMPLETED")
        log.info("Companies           : %s", f"{stats['companies']:,}")
        log.info("Generated Emails    : %s", f"{stats['generated_emails']:,}")
        log.info("Cached Patterns     : %s", f"{stats['cached_patterns']:,}")
        log.info("Learned Patterns    : %s", f"{stats['learned_patterns']:,}")
        log.info("=" * 60)

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc_value, traceback):
        self.close()
