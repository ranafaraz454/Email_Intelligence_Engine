"""Evidence-based email confidence scoring.

The scorer accepts the historical result dictionaries and DataFrame columns used
by the engine.  ``Confidence Score`` is the canonical V2 output; the legacy
``Email Score`` field is mirrored for callers that already consume it.
"""

from __future__ import annotations

import math
import threading
from collections.abc import Mapping
from typing import Any

from core.logger import log


CANONICAL_SCORE_FIELD = "Confidence Score"
LEGACY_SCORE_FIELD = "Email Score"
SMTP_STATUSES = frozenset({"VALID", "INVALID", "CATCH_ALL", "UNKNOWN", "TIMEOUT"})


def normalize_status(value: object, default: str = "UNKNOWN") -> str:
    """Normalize a status string to a stable uppercase scoring status.

    Common third-party deliverability labels are translated to the engine's
    five SMTP statuses. Unknown values resolve to *default* instead of raising.
    """

    if value is None:
        return default
    status = str(value).strip().upper().replace("-", "_").replace(" ", "_")
    aliases = {
        "DELIVERABLE": "VALID",
        "VERIFIED": "VALID",
        "VALIDATED": "VALID",
        "UNDELIVERABLE": "INVALID",
        "BOUNCED": "INVALID",
        "RISKY": "CATCH_ALL",
        "ACCEPT_ALL": "CATCH_ALL",
        "CATCHALL": "CATCH_ALL",
        "ERROR": "UNKNOWN",
        "FAILED": "UNKNOWN",
    }
    status = aliases.get(status, status)
    return status if status in SMTP_STATUSES else default


def coerce_bool(value: object) -> bool:
    """Convert common DataFrame/API boolean representations without truthiness bugs."""

    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return value != 0 and not (isinstance(value, float) and math.isnan(value))
    if value is None:
        return False
    return str(value).strip().lower() in {"1", "true", "yes", "y", "on"}


def clamp_score(value: float) -> int:
    """Round and constrain a numeric confidence value to the inclusive 0–100 range."""

    if not math.isfinite(value):
        return 0
    return max(0, min(100, int(round(value))))


def normalize_confidence(value: object) -> float | None:
    """Return an explicit 0–100 confidence value, accepting 0–1 fractions too."""

    if value is None or isinstance(value, bool):
        return None
    try:
        numeric = float(value)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(numeric) or numeric < 0:
        return None
    return min(100.0, numeric * 100.0 if numeric <= 1.0 else numeric)


def smtp_evidence_score(status: object) -> int:
    """Return the V2 SMTP evidence contribution, weighted out of 55 points."""

    return {
        "VALID": 55,
        "CATCH_ALL": 28,
        "UNKNOWN": 12,
        "TIMEOUT": 5,
        "INVALID": 0,
    }[normalize_status(status)]


def mx_evidence_score(status: object) -> int:
    """Return the MX evidence contribution, weighted out of 15 points."""

    normalized = normalize_status(status)
    if normalized == "VALID":
        return 15
    if normalized in {"UNKNOWN", "TIMEOUT"}:
        return 4
    return 0


def pattern_evidence_score(pattern: object, pattern_scores: Mapping[str, int]) -> int:
    """Return pattern evidence scaled to a maximum of 15 points."""

    if not isinstance(pattern, str) or not pattern.strip():
        return 0
    priority = pattern_scores.get(pattern.strip(), 0)
    highest = max(pattern_scores.values(), default=1)
    return clamp_score((priority / highest) * 15)


def emailawesome_evidence_score(status: object, confidence: object = None) -> int:
    """Return Email Awesome evidence, weighted out of 15 points when supplied.

    Explicit numeric confidence takes priority over status text. A missing status
    and missing confidence contributes zero rather than inventing evidence.
    """

    explicit_confidence = normalize_confidence(confidence)
    if explicit_confidence is not None:
        return clamp_score((explicit_confidence / 100.0) * 15)

    normalized = normalize_status(status)
    if normalized == "VALID":
        return 15
    if normalized == "CATCH_ALL":
        return 7
    if normalized in {"UNKNOWN", "TIMEOUT"}:
        return 3 if status not in (None, "") else 0
    return 0


def extract_emailawesome_evidence(value: object) -> tuple[object, object]:
    """Extract status/confidence from a raw status, number, or API result mapping."""

    if isinstance(value, Mapping):
        status = value.get("email_address_status", value.get("status", ""))
        confidence = value.get(
            "confidence",
            value.get("score", value.get("email_confidence")),
        )
        return status, confidence
    if normalize_confidence(value) is not None:
        return "", value
    return value, None


def calculate_score_components(
    smtp_status: object,
    mx_status: object = None,
    pattern: object = "",
    emailawesome_status: object = None,
    emailawesome_confidence: object = None,
    catch_all: object = False,
    pattern_scores: Mapping[str, int] | None = None,
) -> dict[str, int]:
    """Calculate independently testable evidence components for a final score.

    A catch-all signal applies a 15-point penalty even if a prior stage supplied
    an inconsistent SMTP status. The component values sum to at most 100.
    """

    scores = pattern_scores or EmailScore.DEFAULT_PATTERN_SCORES
    smtp = smtp_evidence_score(smtp_status)
    mx = mx_evidence_score(mx_status)
    pattern_score = pattern_evidence_score(pattern, scores)
    api = emailawesome_evidence_score(emailawesome_status, emailawesome_confidence)
    penalty = 15 if coerce_bool(catch_all) or normalize_status(smtp_status) == "CATCH_ALL" else 0
    return {
        "smtp": smtp,
        "mx": mx,
        "pattern": pattern_score,
        "emailawesome": api,
        "catch_all_penalty": penalty,
        "total": clamp_score(smtp + mx + pattern_score + api - penalty),
    }


class EmailScore:
    """Select and score email candidates using all available verification evidence.

    Public methods from the previous implementation are retained. The V2
    ``calculate`` method adds optional MX and Email Awesome inputs after the
    original positional arguments, preserving existing calls unchanged.
    """

    DEFAULT_SMTP_SCORES = {
        "VALID": 55,
        "CATCH_ALL": 28,
        "UNKNOWN": 12,
        "TIMEOUT": 5,
        "INVALID": 0,
    }
    DEFAULT_PATTERN_SCORES = {
        "{first}.{last}": 35,
        "{first}{last}": 34,
        "{f}{last}": 33,
        "{first}{l}": 32,
        "{first}": 30,
        "{last}": 28,
        "{f}.{last}": 27,
        "{first}_{last}": 26,
        "{first}-{last}": 25,
        "{last}.{first}": 24,
        "{last}{first}": 23,
        "{f}{l}": 20,
    }

    def __init__(self):
        """Initialize thread-safe counters and backward-compatible score mappings."""

        self.lock = threading.Lock()
        self.total = 0
        self.scored = 0
        self.best_selected = 0
        self.failed = 0
        self.smtp_scores = dict(self.DEFAULT_SMTP_SCORES)
        self.pattern_scores = dict(self.DEFAULT_PATTERN_SCORES)
        log.info("Email Score Engine Ready")

    def get_pattern_score(self, pattern: object) -> int:
        """Return the legacy raw pattern priority score for one pattern."""

        return self.pattern_scores.get(str(pattern), 10)

    def get_smtp_score(self, status: object) -> int:
        """Return the V2 SMTP evidence contribution for a status."""

        return smtp_evidence_score(status)

    def calculate(
        self,
        smtp_status: object,
        pattern: object,
        catch_all: object = False,
        mx_status: object = None,
        emailawesome_status: object = None,
        emailawesome_confidence: object = None,
    ) -> int:
        """Return a canonical 0–100 score while retaining the original signature.

        Existing callers using only ``smtp_status``, ``pattern``, and
        ``catch_all`` continue to work. Additional evidence is optional.
        """

        components = calculate_score_components(
            smtp_status=smtp_status,
            mx_status=mx_status,
            pattern=pattern,
            emailawesome_status=emailawesome_status,
            emailawesome_confidence=emailawesome_confidence,
            catch_all=catch_all,
            pattern_scores=self.pattern_scores,
        )
        with self.lock:
            self.scored += 1
        return components["total"]

    @staticmethod
    def _value(row: Mapping[str, Any], *keys: str, default: object = "") -> object:
        """Return the first present non-null value among compatible schema keys."""

        for key in keys:
            value = row.get(key, None)
            if value is not None:
                return value
        return default

    def score_result(self, result: dict[str, Any]) -> dict[str, Any]:
        """Enrich one mutable candidate result with canonical and legacy score keys."""

        api_value = self._value(
            result,
            "emailawesome",
            "email_awesome",
            "Email Awesome Result",
            default=None,
        )
        api_status, api_confidence = extract_emailawesome_evidence(api_value)
        explicit_status = self._value(
            result,
            "emailawesome_status",
            "email_awesome_status",
            "Email Awesome Status",
            default=api_status,
        )
        explicit_confidence = self._value(
            result,
            "emailawesome_confidence",
            "email_awesome_confidence",
            "Email Awesome Confidence",
            default=api_confidence,
        )
        score = self.calculate(
            smtp_status=self._value(result, "status", "SMTP Status"),
            pattern=self._value(result, "pattern", "Email Pattern"),
            catch_all=self._value(result, "catch_all", "Catch All", "Catch-All"),
            mx_status=self._value(result, "mx_status", "MX Status"),
            emailawesome_status=explicit_status,
            emailawesome_confidence=explicit_confidence,
        )
        result["score"] = score
        result["confidence_score"] = score
        return result

    def select_best(self, results: list[dict[str, Any]]) -> dict[str, Any] | None:
        """Score all candidates and return the highest confidence candidate deterministically."""

        if not results:
            return None
        scored = [self.score_result(result) for result in results]
        best = min(
            scored,
            key=lambda item: (-int(item.get("score", 0)), str(item.get("email", ""))),
        )
        with self.lock:
            self.best_selected += 1
            self.total += len(results)
        return best

    def score_dataframe(self, df):
        """Write V2 scores while preserving all historical DataFrame column names.

        ``Confidence Score`` is the canonical score field. ``Email Score`` is
        always updated with the same number for compatibility with V1 consumers.
        The method accepts either ``Catch All`` or ``Catch-All`` and optional MX
        and Email Awesome evidence fields.
        """

        if "SMTP Status" not in df.columns:
            raise ValueError("SMTP Status column missing.")
        if "Verified Email" not in df.columns and "Final Email" not in df.columns:
            raise ValueError("Verified Email or Final Email column missing.")

        if CANONICAL_SCORE_FIELD not in df.columns:
            df[CANONICAL_SCORE_FIELD] = 0
        if LEGACY_SCORE_FIELD not in df.columns:
            df[LEGACY_SCORE_FIELD] = 0

        total = len(df)
        log.info("Scoring Emails : %s records", f"{total:,}")
        for index, row in df.iterrows():
            result = {
                "email": self._value(row, "Verified Email", "Final Email"),
                "status": self._value(row, "SMTP Status"),
                "pattern": self._value(row, "Email Pattern"),
                "catch_all": self._value(row, "Catch All", "Catch-All"),
                "mx_status": self._value(row, "MX Status"),
                "emailawesome_status": self._value(row, "Email Awesome Status"),
                "emailawesome_confidence": self._value(row, "Email Awesome Confidence"),
            }
            score = self.score_result(result)["score"]
            df.at[index, CANONICAL_SCORE_FIELD] = score
            df.at[index, LEGACY_SCORE_FIELD] = score

        log.info("Email Scoring Finished")
        return df

    def get_statistics(self) -> dict[str, int]:
        """Return a thread-safe score-engine statistics snapshot."""

        with self.lock:
            return {
                "total_candidates": self.total,
                "emails_scored": self.scored,
                "best_selected": self.best_selected,
                "failed": self.failed,
            }

    def close(self) -> None:
        """Log final score-engine statistics without mutating candidate data."""

        stats = self.get_statistics()
        log.info("=" * 60)
        log.info("EMAIL SCORE COMPLETED")
        log.info("Candidates      : %s", f"{stats['total_candidates']:,}")
        log.info("Scored          : %s", f"{stats['emails_scored']:,}")
        log.info("Best Selected   : %s", f"{stats['best_selected']:,}")
        log.info("Failed          : %s", f"{stats['failed']:,}")
        log.info("=" * 60)

    def __enter__(self):
        """Return this scorer for context-manager use."""

        return self

    def __exit__(self, exc_type, exc_val, exc_tb):
        """Close the scorer when leaving a context manager."""

        self.close()
