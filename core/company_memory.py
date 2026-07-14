"""
====================================================
Company Memory
====================================================
Learns email patterns per company/domain and reuses them
to save API credits.
====================================================
"""

import json
from pathlib import Path

from core.logger import log


class CompanyMemory:

    def __init__(self):

        self.db_path = Path("database/company_patterns.json")

        self.db_path.parent.mkdir(exist_ok=True)

        if not self.db_path.exists():
            self.db_path.write_text("{}", encoding="utf-8")

        self._load()

    def _load(self):

        try:

            with open(self.db_path, "r", encoding="utf-8") as f:

                self.data = json.load(f)

        except Exception:

            self.data = {}

    def save(self):

        with open(self.db_path, "w", encoding="utf-8") as f:

            json.dump(
                self.data,
                f,
                indent=4
            )

    def normalize(self, domain):

        if not domain:

            return ""

        return domain.strip().lower()

    def has_pattern(self, domain):

        domain = self.normalize(domain)

        return domain in self.data

    def get_pattern(self, domain):

        domain = self.normalize(domain)

        if domain in self.data:

            return self.data[domain]["pattern"]

        return None

    def save_pattern(

        self,

        domain,

        pattern,

        source="EmailAwesome"

    ):

        domain = self.normalize(domain)

        self.data[domain] = {

            "pattern": pattern,

            "source": source

        }

        self.save()

        log.info(f"Pattern Saved : {domain} -> {pattern}")

    def remove(self, domain):

        domain = self.normalize(domain)

        if domain in self.data:

            del self.data[domain]

            self.save()

    def total_patterns(self):

        return len(self.data)

    def stats(self):

        return {

            "companies": len(self.data)

        }