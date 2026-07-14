"""
=========================================================
MX CHECKER
Enterprise Grade MX Record Validator

Features:
- Thread Safe
- JSON Cache
- Retry Logic
- Multi DNS Resolver
- Resume Support
- Progress Logging
- Statistics
=========================================================
"""

from __future__ import annotations

import os
import json
import time
import socket
import threading
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor, as_completed

import dns.resolver
import dns.exception

from config import Config
from core.logger import log


class MXChecker:
    """
    Enterprise MX Checker

    Responsibilities:
        • Resolve MX Records
        • Cache Results
        • Retry Failed Lookups
        • Support Multi DNS Providers
    """

    def __init__(self):

        self.cache_lock = threading.Lock()
        self.stats_lock = threading.Lock()

        self.cache = {}

        self.total = 0
        self.checked = 0
        self.success = 0
        self.failed = 0
        self.cached = 0

        self.start_time = time.time()

        self.cache_file = Path(
            getattr(
                Config,
                "MX_CACHE_FILE",
                "database/mx_cache.json"
            )
        )

        self.max_workers = getattr(
            Config,
            "MX_THREADS",
            100
        )

        self.timeout = getattr(
            Config,
            "DNS_TIMEOUT",
            4
        )

        self.retry = getattr(
            Config,
            "DNS_RETRY",
            3
        )

        self.nameservers = getattr(
            Config,
            "DNS_SERVERS",
            [
                "1.1.1.1",
                "1.0.0.1",
                "8.8.8.8",
                "8.8.4.4"
            ]
        )

        self._load_cache()

    # -------------------------------------------------- #
    # Cache
    # -------------------------------------------------- #

    def _load_cache(self):

        try:

            if not self.cache_file.exists():

                self.cache = {}
                return

            with open(
                self.cache_file,
                "r",
                encoding="utf-8"
            ) as f:

                self.cache = json.load(f)

            log.info(
                f"MX Cache Loaded : {len(self.cache):,}"
            )

        except Exception as e:

            log.warning(
                f"Unable to load MX cache : {e}"
            )

            self.cache = {}

    def _save_cache(self):
        """Save cache to file with atomic write."""
        
        try:

            with self.cache_lock:
                cache_copy = dict(self.cache)

            self.cache_file.parent.mkdir(
                parents=True,
                exist_ok=True
            )

            temp = self.cache_file.with_suffix(".tmp")

            with open(
                temp,
                "w",
                encoding="utf-8"
            ) as f:

                json.dump(
                    cache_copy,
                    f,
                    indent=2
                )

            os.replace(temp, self.cache_file)

            log.info(
                f"MX Cache Saved : {len(cache_copy):,}"
            )

        except Exception as e:

            log.error(
                f"Unable to save MX cache : {e}"
            )

    # -------------------------------------------------- #
    # Resolver
    # -------------------------------------------------- #

    def _create_resolver(self):

        resolver = dns.resolver.Resolver(configure=False)

        resolver.timeout = self.timeout
        resolver.lifetime = self.timeout

        resolver.nameservers = self.nameservers

        return resolver

    # -------------------------------------------------- #
    # Cache Helpers
    # -------------------------------------------------- #

    def _cache_get(self, domain):

        with self.cache_lock:

            return self.cache.get(domain)

    def _cache_set(self, domain, value):

        with self.cache_lock:

            self.cache[domain] = value

    # -------------------------------------------------- #
    # Statistics
    # -------------------------------------------------- #

    def _increase_checked(self):

        with self.stats_lock:
            self.checked += 1

    def _increase_success(self):

        with self.stats_lock:
            self.success += 1

    def _increase_failed(self):

        with self.stats_lock:
            self.failed += 1

    def _increase_cached(self):

        with self.stats_lock:
            self.cached += 1

    # -------------------------------------------------- #
    # Utility
    # -------------------------------------------------- #

    @staticmethod
    def normalize_domain(domain):

        if not domain:
            return ""

        domain = str(domain).strip().lower()

        if domain.startswith("http://"):
            domain = domain[7:]

        if domain.startswith("https://"):
            domain = domain[8:]

        if domain.startswith("www."):
            domain = domain[4:]

        domain = domain.split("/")[0]

        return domain

    # -------------------------------------------------- #
    # DNS Lookup
    # -------------------------------------------------- #

    def _lookup_mx(self, domain: str) -> dict:
        """
        Resolve MX records with retry support.

        Returns:
        {
            "valid": bool,
            "mx": [...],
            "provider": "...",
            "error": "...",
            "checked_at": timestamp
        }
        """

        domain = self.normalize_domain(domain)

        if not domain:
            return {
                "valid": False,
                "mx": [],
                "provider": None,
                "error": "empty_domain",
                "checked_at": int(time.time())
            }

        # -------------------------------
        # Cache
        # -------------------------------

        cached = self._cache_get(domain)

        if cached is not None:
            self._increase_cached()
            return cached

        last_error = None

        # -------------------------------
        # Retry Loop
        # -------------------------------

        for attempt in range(1, self.retry + 1):

            try:

                resolver = self._create_resolver()

                answers = resolver.resolve(domain, "MX")

                mx_records = []

                for record in answers:
                    try:
                        host = str(record.exchange).rstrip(".").lower()
                        preference = int(record.preference)

                        mx_records.append({
                            "host": host,
                            "priority": preference
                        })

                    except Exception:
                        continue

                mx_records.sort(
                    key=lambda x: x["priority"]
                )

                result = {
                    "valid": len(mx_records) > 0,
                    "mx": mx_records,
                    "provider": (
                        mx_records[0]["host"]
                        if mx_records
                        else None
                    ),
                    "error": None,
                    "checked_at": int(time.time())
                }

                self._cache_set(domain, result)

                return result

            except dns.resolver.NoAnswer:

                result = {
                    "valid": False,
                    "mx": [],
                    "provider": None,
                    "error": "no_mx",
                    "checked_at": int(time.time())
                }

                self._cache_set(domain, result)

                return result

            except dns.resolver.NXDOMAIN:

                result = {
                    "valid": False,
                    "mx": [],
                    "provider": None,
                    "error": "nxdomain",
                    "checked_at": int(time.time())
                }

                self._cache_set(domain, result)

                return result

            except dns.resolver.NoNameservers:

                last_error = "no_nameservers"

            except dns.resolver.Timeout:

                last_error = "timeout"

            except socket.timeout:

                last_error = "socket_timeout"

            except dns.exception.DNSException as e:

                last_error = str(e)

            except Exception as e:

                last_error = str(e)

            # -------------------------------
            # Exponential Backoff
            # -------------------------------

            if attempt < self.retry:
                time.sleep(min(2 ** attempt, 5))

        # -------------------------------
        # Final Failure
        # -------------------------------

        result = {
            "valid": False,
            "mx": [],
            "provider": None,
            "error": last_error,
            "checked_at": int(time.time())
        }

        self._cache_set(domain, result)

        return result

    # -------------------------------------------------- #
    # Public Wrapper
    # -------------------------------------------------- #

    def check_domain(self, domain: str) -> dict:
        """
        Thread-safe public method used by workers.
        Updates statistics automatically.
        """

        self._increase_checked()

        result = self._lookup_mx(domain)

        if result["valid"]:
            self._increase_success()
        else:
            self._increase_failed()

        return result

    # -------------------------------------------------- #
    # Worker
    # -------------------------------------------------- #

    def _process_single(self, domain: str):
        """
        Worker executed by ThreadPoolExecutor.

        Returns:
            (domain, result)
        """

        domain = self.normalize_domain(domain)

        result = self.check_domain(domain)

        return domain, result

    # -------------------------------------------------- #
    # Progress
    # -------------------------------------------------- #

    def _log_progress(self):

        if self.checked == 0:
            return

        elapsed = max(time.time() - self.start_time, 1)

        speed = self.checked / elapsed

        remaining = max(self.total - self.checked, 0)

        eta = remaining / speed if speed else 0

        log.info(
            f"MX Progress | "
            f"{self.checked:,}/{self.total:,} | "
            f"Success={self.success:,} | "
            f"Failed={self.failed:,} | "
            f"Cached={self.cached:,} | "
            f"{speed:.1f} domains/sec | "
            f"ETA={eta:.0f}s"
        )

    # -------------------------------------------------- #
    # Bulk Checker
    # -------------------------------------------------- #

    def check_domains(self, domains):
        """
        Bulk MX checking.

        Parameters
        ----------
        domains : iterable

        Returns
        -------
        dict
            {
                domain: result
            }
        """

        start = time.time()

        unique_domains = []

        seen = set()

        for domain in domains:

            domain = self.normalize_domain(domain)

            if not domain:
                continue

            if domain in seen:
                continue

            seen.add(domain)
            unique_domains.append(domain)

        self.total = len(unique_domains)

        log.info(
            f"MX Checking Started ({self.total:,} unique domains)"
        )

        results = {}

        save_every = getattr(
            Config,
            "MX_SAVE_EVERY",
            500
        )

        progress_every = getattr(
            Config,
            "MX_PROGRESS_EVERY",
            500
        )

        with ThreadPoolExecutor(
            max_workers=self.max_workers
        ) as executor:

            futures = {
                executor.submit(
                    self._process_single,
                    domain
                ): domain
                for domain in unique_domains
            }

            for index, future in enumerate(
                as_completed(futures),
                start=1
            ):

                domain = futures[future]

                try:

                    _, result = future.result()

                    results[domain] = result

                except Exception as e:

                    log.exception(
                        f"Worker failed ({domain}) : {e}"
                    )

                    results[domain] = {
                        "valid": False,
                        "mx": [],
                        "provider": None,
                        "error": str(e),
                        "checked_at": int(time.time())
                    }

                if index % progress_every == 0:
                    self._log_progress()

                if index % save_every == 0:
                    self._save_cache()

        # Save cache at the end
        self._save_cache()

        log.info("MX Checking Finished")

        self._log_progress()

        return results

    # -------------------------------------------------- #
    # Statistics
    # -------------------------------------------------- #

    def get_statistics(self):

        elapsed = time.time() - self.start_time

        if elapsed <= 0:
            elapsed = 1

        return {

            "total": self.total,

            "checked": self.checked,

            "success": self.success,

            "failed": self.failed,

            "cached": self.cached,

            "elapsed_seconds": round(elapsed, 2),

            "speed_per_second": round(
                self.checked / elapsed,
                2
            ),

            "cache_size": len(self.cache)

        }

    # -------------------------------------------------- #
    # Cleanup
    # -------------------------------------------------- #

    def close(self):
        """
        Flush cache before shutdown.
        """

        self._save_cache()

        log.info(
            "MX Checker shutdown complete."
        )

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc_val, exc_tb):
        self.close()