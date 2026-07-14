"""Thread-safe SMTP candidate validation.

Each validation attempt owns and closes its SMTP connection.  SMTP protocol
objects are stateful and must not be shared between concurrent workers.
"""

from __future__ import annotations

import json
import secrets
import smtplib
import socket
import ssl
import threading
import time
from collections.abc import Iterable, Mapping
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from urllib.parse import urlsplit

from config import Config
from core.logger import log


VALID = "VALID"
INVALID = "INVALID"
CATCH_ALL = "CATCH_ALL"
UNKNOWN = "UNKNOWN"
TIMEOUT = "TIMEOUT"
SUPPORTED_STATUSES = frozenset({VALID, INVALID, CATCH_ALL, UNKNOWN, TIMEOUT})


def normalize_email(value: object) -> str:
    """Return a conservative normalized email address, or an empty string."""

    if value is None:
        return ""
    email = str(value).strip().lower()
    if email.count("@") != 1:
        return ""
    local, domain = email.rsplit("@", 1)
    if not local or not domain or any(char.isspace() for char in email):
        return ""
    return email


def email_domain(email: object) -> str:
    """Return the normalized domain section of an email, or an empty string."""

    normalized = normalize_email(email)
    return normalized.rsplit("@", 1)[1] if normalized else ""


def normalize_mx_host(value: object) -> str:
    """Normalize an MX host value received from DNS lookup results."""

    if value is None:
        return ""
    raw = str(value).strip().rstrip(".")
    if not raw:
        return ""
    try:
        parsed = urlsplit(raw if "://" in raw else f"//{raw}")
        host = parsed.hostname
    except ValueError:
        return ""
    return host.lower() if host else ""


def retry_delay(attempt: int, base_seconds: float = 1.0, maximum_seconds: float = 16.0) -> float:
    """Return bounded exponential backoff for zero-based retry *attempt*."""

    if attempt < 0:
        raise ValueError("attempt must be non-negative")
    if base_seconds <= 0 or maximum_seconds <= 0:
        raise ValueError("backoff durations must be positive")
    return min(base_seconds * (2**attempt), maximum_seconds)


def classify_smtp_response(code: int) -> str:
    """Map SMTP RCPT response codes to the engine's stable statuses.

    Codes 251 and 252 are intentionally ``UNKNOWN``: they do not prove that a
    domain is catch-all.  Catch-all status is established only by a successful
    randomized recipient probe.
    """

    if code == 250:
        return VALID
    if 500 <= code <= 599:
        return INVALID
    if 400 <= code <= 499:
        return UNKNOWN
    return UNKNOWN


def is_cache_entry_fresh(entry: object, ttl_seconds: int, now: float | None = None) -> bool:
    """Return whether a versioned validation cache entry is usable."""

    if not isinstance(entry, Mapping) or ttl_seconds <= 0:
        return False
    status = entry.get("status")
    checked_at = entry.get("checked_at")
    if status not in SUPPORTED_STATUSES or not isinstance(checked_at, (int, float)):
        return False
    current_time = time.time() if now is None else now
    return 0 <= current_time - checked_at <= ttl_seconds


def build_catch_all_probe(domain: str, token: str | None = None) -> str:
    """Create a non-reusable randomized address for catch-all detection."""

    clean_domain = email_domain(f"probe@{domain}")
    if not clean_domain:
        return ""
    identifier = token if token is not None else secrets.token_hex(12)
    return f"_email_engine_probe_{identifier.lower()}@{clean_domain}"


def result_for(
    email: object,
    status: str,
    smtp_code: int = 0,
    message: str = "",
    catch_all: bool = False,
) -> dict[str, object]:
    """Create a consistent, serializable validation result."""

    normalized_status = status if status in SUPPORTED_STATUSES else UNKNOWN
    return {
        "email": normalize_email(email),
        "status": normalized_status,
        "smtp_code": int(smtp_code),
        "message": str(message),
        "catch_all": bool(catch_all),
        "checked_at": int(time.time()),
    }


class SMTPValidator:
    """Validate candidate recipients with safe concurrency and bounded retries."""

    def __init__(self):
        self.cache_lock = threading.Lock()
        self.stats_lock = threading.Lock()
        self.cache: dict[str, dict[str, object]] = {}
        self.cache_file = Path(
            getattr(Config, "SMTP_CACHE_FILE", "database/smtp_cache.json")
        )
        self.max_threads = max(1, int(getattr(Config, "SMTP_THREADS", 50)))
        self.timeout = max(1, int(getattr(Config, "SMTP_TIMEOUT", 10)))
        self.retry = max(0, int(getattr(Config, "SMTP_RETRY", 2)))
        self.progress_every = max(1, int(getattr(Config, "SMTP_PROGRESS_EVERY", 500)))
        self.save_every = max(1, int(getattr(Config, "SMTP_SAVE_EVERY", 500)))
        self.cache_ttl_seconds = max(
            1, int(getattr(Config, "SMTP_CACHE_TTL_SECONDS", 7 * 24 * 60 * 60))
        )
        self.backoff_base_seconds = max(
            0.1, float(getattr(Config, "SMTP_BACKOFF_BASE_SECONDS", 1.0))
        )
        self.backoff_max_seconds = max(
            self.backoff_base_seconds,
            float(getattr(Config, "SMTP_BACKOFF_MAX_SECONDS", 16.0)),
        )
        self.total = 0
        self.checked = 0
        self.valid = 0
        self.invalid = 0
        self.catch_all = 0
        self.unknown = 0
        self.timeout_count = 0
        self.cached = 0
        self.failed = 0
        self.start_time = time.time()
        # Retained as an empty compatibility attribute. Connections are never pooled.
        self.smtp_pool: dict[str, smtplib.SMTP] = {}
        self.smtp_lock = threading.Lock()
        self._load_cache()

    def _load_cache(self) -> None:
        """Load valid JSON cache content; stale records are refreshed on use."""

        try:
            if not self.cache_file.exists():
                return
            with self.cache_file.open("r", encoding="utf-8") as handle:
                data = json.load(handle)
            if not isinstance(data, Mapping):
                raise ValueError("SMTP cache must be a JSON object")
            with self.cache_lock:
                self.cache = {str(key).lower(): value for key, value in data.items() if isinstance(value, Mapping)}
            log.info("SMTP Cache Loaded : %s", f"{len(self.cache):,}")
        except (OSError, ValueError, TypeError, json.JSONDecodeError) as exc:
            log.warning("Unable to load SMTP cache : %s", exc)
            with self.cache_lock:
                self.cache = {}

    def _save_cache(self) -> None:
        """Atomically save cache state without holding the lock during file I/O."""

        try:
            self.cache_file.parent.mkdir(parents=True, exist_ok=True)
            with self.cache_lock:
                cache_copy = dict(self.cache)
            temporary_file = self.cache_file.with_suffix(".tmp")
            with temporary_file.open("w", encoding="utf-8") as handle:
                json.dump(cache_copy, handle, indent=2, sort_keys=True)
            temporary_file.replace(self.cache_file)
            log.info("SMTP Cache Saved : %s", f"{len(cache_copy):,}")
        except (OSError, TypeError, ValueError) as exc:
            log.error("Unable to save SMTP cache : %s", exc)

    def _cache_get(self, email: object) -> dict[str, object] | None:
        """Return a fresh cache entry only; legacy unstamped entries are stale."""

        normalized = normalize_email(email)
        if not normalized:
            return None
        with self.cache_lock:
            value = self.cache.get(normalized)
        if is_cache_entry_fresh(value, self.cache_ttl_seconds):
            with self.stats_lock:
                self.cached += 1
            return dict(value)
        return None

    def _cache_set(self, email: object, result: Mapping[str, object]) -> None:
        """Store a normalized, timestamped result for cache reuse."""

        normalized = normalize_email(email)
        if not normalized:
            return
        value = dict(result)
        value["email"] = normalized
        value["checked_at"] = int(time.time())
        with self.cache_lock:
            self.cache[normalized] = value

    def _increase_status(self, status: str) -> None:
        """Record one candidate outcome atomically."""

        with self.stats_lock:
            self.checked += 1
            if status == VALID:
                self.valid += 1
            elif status == INVALID:
                self.invalid += 1
            elif status == CATCH_ALL:
                self.catch_all += 1
            elif status == TIMEOUT:
                self.timeout_count += 1
            else:
                self.unknown += 1

    def _increase_failed(self) -> None:
        with self.stats_lock:
            self.failed += 1

    def _reclassify_valid_as_catch_all(self, count: int) -> None:
        """Keep aggregate metrics aligned with catch-all probe results."""

        if count <= 0:
            return
        with self.stats_lock:
            moved = min(count, self.valid)
            self.valid -= moved
            self.catch_all += moved

    def _log_progress(self) -> None:
        with self.stats_lock:
            checked = self.checked
            total = self.total
            valid = self.valid
            invalid = self.invalid
            catch_all = self.catch_all
            unknown = self.unknown
            cached = self.cached
        if checked == 0:
            return
        elapsed = max(time.time() - self.start_time, 1.0)
        speed = checked / elapsed
        remaining = max(total - checked, 0)
        eta = remaining / speed if speed else 0.0
        log.info(
            "SMTP Progress | %s/%s | Valid=%s | Invalid=%s | Catch-All=%s | "
            "Unknown=%s | Cached=%s | %.1f emails/sec | ETA=%.0fs",
            f"{checked:,}", f"{total:,}", f"{valid:,}", f"{invalid:,}",
            f"{catch_all:,}", f"{unknown:,}", f"{cached:,}", speed, eta,
        )

    def get_statistics(self) -> dict[str, int]:
        """Return a stable snapshot of cumulative validator metrics."""

        with self.stats_lock:
            return {
                "total": self.total,
                "checked": self.checked,
                "valid": self.valid,
                "invalid": self.invalid,
                "catch_all": self.catch_all,
                "unknown": self.unknown,
                "timeout": self.timeout_count,
                "cached": self.cached,
                "failed": self.failed,
            }

    def _connect(self, mx_host: object):
        """Open one SMTP session for one worker attempt; callers must close it."""

        host = normalize_mx_host(mx_host)
        if not host:
            return None
        try:
            smtp = smtplib.SMTP(host, 25, timeout=self.timeout)
            smtp.ehlo_or_helo_if_needed()
            try:
                smtp.starttls(context=ssl.create_default_context())
                smtp.ehlo_or_helo_if_needed()
            except smtplib.SMTPException:
                # STARTTLS is optional for recipient probing; retain the session.
                log.debug("STARTTLS unavailable for MX host: %s", host)
            return smtp
        except (OSError, smtplib.SMTPException):
            return None

    def _get_connection(self, mx_host: object):
        """Backward-compatible private helper that always returns a fresh connection."""

        return self._connect(mx_host)

    @staticmethod
    def _close_smtp(smtp) -> None:
        if smtp is None:
            return
        try:
            smtp.quit()
        except (OSError, smtplib.SMTPException):
            try:
                smtp.close()
            except OSError:
                return

    def _close_connection(self, mx_host: object) -> None:
        """Compatibility method; no pooled connection exists to close."""

        del mx_host

    def _smtp_validate(self, email: object, mx_host: object) -> dict[str, object]:
        """Validate one recipient using a separate connection for every attempt."""

        normalized_email = normalize_email(email)
        host = normalize_mx_host(mx_host)
        if not normalized_email:
            return result_for(email, INVALID, message="invalid_email")
        if not host:
            return result_for(normalized_email, UNKNOWN, message="missing_mx_host")

        last_status = UNKNOWN
        last_message = "smtp_connection_failed"
        last_code = 0
        attempts = self.retry + 1
        for attempt in range(attempts):
            smtp = self._connect(host)
            if smtp is None:
                last_status = TIMEOUT
                last_message = "smtp_connection_failed"
            else:
                try:
                    smtp.mail("validator@localhost")
                    code, message = smtp.rcpt(normalized_email)
                    decoded_message = (
                        message.decode(errors="replace") if isinstance(message, bytes) else str(message)
                    )
                    status = classify_smtp_response(int(code))
                    if status in {VALID, INVALID}:
                        return result_for(normalized_email, status, int(code), decoded_message)
                    last_status = status
                    last_code = int(code)
                    last_message = decoded_message
                except (socket.timeout, TimeoutError):
                    last_status = TIMEOUT
                    last_message = "smtp_timeout"
                except (OSError, smtplib.SMTPException) as exc:
                    last_status = UNKNOWN
                    last_message = type(exc).__name__
                finally:
                    self._close_smtp(smtp)

            if attempt < attempts - 1:
                time.sleep(
                    retry_delay(attempt, self.backoff_base_seconds, self.backoff_max_seconds)
                )

        return result_for(normalized_email, last_status, last_code, last_message)

    def _probe_catch_all(self, domain: str, mx_host: object) -> bool | None:
        """Probe one randomized recipient; ``None`` means the probe was inconclusive."""

        probe = build_catch_all_probe(domain)
        if not probe:
            return None
        result = self._smtp_validate(probe, mx_host)
        if result["status"] == VALID:
            return True
        if result["status"] == INVALID:
            return False
        return None

    def process_email(self, email: object, mx_provider: object) -> dict[str, object]:
        """Validate one email with fresh-cache reuse and consistent statistics."""

        normalized_email = normalize_email(email)
        if not normalized_email:
            result = result_for(email, INVALID, message="invalid_email")
            self._increase_status(str(result["status"]))
            return result

        cached = self._cache_get(normalized_email)
        if cached is not None:
            self._increase_status(str(cached["status"]))
            return cached

        result = self._smtp_validate(normalized_email, mx_provider)
        self._increase_status(str(result["status"]))
        self._cache_set(normalized_email, result)
        return result

    def validate_candidates(
        self,
        candidates: Iterable[object],
        mx_provider: object,
        detect_catch_all: bool = True,
    ) -> list[dict[str, object]]:
        """Validate candidates concurrently without sharing SMTP connections."""

        unique_candidates: list[str] = []
        seen: set[str] = set()
        for candidate in candidates:
            normalized = normalize_email(candidate)
            if normalized and normalized not in seen:
                seen.add(normalized)
                unique_candidates.append(normalized)
        if not unique_candidates:
            return []

        with self.stats_lock:
            self.total += len(unique_candidates)

        results: list[dict[str, object]] = []
        with ThreadPoolExecutor(max_workers=min(self.max_threads, len(unique_candidates))) as executor:
            futures = {
                executor.submit(self.process_email, email, mx_provider): email
                for email in unique_candidates
            }
            for position, future in enumerate(as_completed(futures), start=1):
                try:
                    results.append(future.result())
                except Exception as exc:
                    self._increase_failed()
                    results.append(result_for(futures[future], UNKNOWN, message=type(exc).__name__))
                if position % self.progress_every == 0:
                    self._log_progress()
                if position % self.save_every == 0:
                    self._save_cache()

        if detect_catch_all:
            domain = email_domain(unique_candidates[0])
            catch_all = self._probe_catch_all(domain, mx_provider)
            if catch_all:
                reclassified = 0
                for result in results:
                    if result["status"] == VALID:
                        result["status"] = CATCH_ALL
                        result["catch_all"] = True
                        self._cache_set(result["email"], result)
                        reclassified += 1
                self._reclassify_valid_as_catch_all(reclassified)

        self._save_cache()
        self._log_progress()
        return results

    def validate_dataframe(self, df):
        """Populate the established SMTP result columns for a candidate DataFrame."""

        required = ["Email Candidates", "MX Provider"]
        missing = [column for column in required if column not in df.columns]
        if missing:
            raise ValueError(f"Missing required columns: {missing}")

        for column in ("SMTP Status", "SMTP Code", "Catch All", "Verified Email"):
            if column not in df.columns:
                df[column] = ""

        total = len(df)
        log.info("SMTP Validation Started : %s records", f"{total:,}")
        priority = {VALID: 1, CATCH_ALL: 2, UNKNOWN: 3, TIMEOUT: 4, INVALID: 5}

        for index, row in df.iterrows():
            provider = normalize_mx_host(row["MX Provider"])
            if not provider:
                continue
            candidates = str(row["Email Candidates"]).split("|")
            results = self.validate_candidates(candidates, provider)
            if not results:
                continue
            best = min(results, key=lambda item: priority.get(str(item["status"]), 99))
            df.at[index, "Verified Email"] = best["email"]
            df.at[index, "SMTP Status"] = best["status"]
            df.at[index, "SMTP Code"] = best["smtp_code"]
            df.at[index, "Catch All"] = best["catch_all"]
            # CSVReader historically creates the hyphenated spelling; populate it
            # as well when present without removing the established SMTP column.
            if "Catch-All" in df.columns:
                df.at[index, "Catch-All"] = best["catch_all"]

        self._save_cache()
        self._log_progress()
        log.info("SMTP Validation Finished")
        return df

    def close(self) -> None:
        """Flush state. No pooled network connections exist in V2."""

        self._save_cache()
        stats = self.get_statistics()
        log.info("=" * 60)
        log.info("SMTP VALIDATOR COMPLETED")
        log.info("Total Emails     : %s", f"{stats['total']:,}")
        log.info("Checked          : %s", f"{stats['checked']:,}")
        log.info("Valid            : %s", f"{stats['valid']:,}")
        log.info("Invalid          : %s", f"{stats['invalid']:,}")
        log.info("Catch All        : %s", f"{stats['catch_all']:,}")
        log.info("Unknown          : %s", f"{stats['unknown']:,}")
        log.info("Timeout          : %s", f"{stats['timeout']:,}")
        log.info("Cached           : %s", f"{stats['cached']:,}")
        log.info("Failed           : %s", f"{stats['failed']:,}")
        log.info("=" * 60)

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc_val, exc_tb):
        self.close()
