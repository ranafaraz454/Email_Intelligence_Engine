"""
====================================================
DNS Checker
====================================================
"""

import dns.resolver

from core.logger import log


class DNSChecker:

    def __init__(self):
        pass

    def check_mx(self, domain):

        try:

            dns.resolver.resolve(domain, "MX")

            return True

        except Exception:

            return False

    def check_spf(self, domain):

        try:

            records = dns.resolver.resolve(domain, "TXT")

            for record in records:

                value = str(record)

                if "v=spf1" in value.lower():

                    return True

            return False

        except Exception:

            return False

    def check_dmarc(self, domain):

        try:

            dns.resolver.resolve(

                "_dmarc." + domain,

                "TXT"

            )

            return True

        except Exception:

            return False

    def check(self, domain):

        return {

            "mx": self.check_mx(domain),

            "spf": self.check_spf(domain),

            "dmarc": self.check_dmarc(domain)

        }