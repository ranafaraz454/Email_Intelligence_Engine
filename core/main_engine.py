"""
====================================================
Main Engine
====================================================
"""

from core.logger import log
from core.csv_reader import CSVReader
from core.domain_finder import DomainFinder
from core.mx_checker import MXChecker


class MainEngine:

    def __init__(self, csv_file):

        self.csv_file = csv_file
        self.df = None

    def load(self):

        reader = CSVReader(self.csv_file)

        self.df = reader.read()

        log.info("CSV Loaded Successfully")

    def extract_domains(self):

        finder = DomainFinder(self.df)

        self.df = finder.extract_from_website()

        log.info("Domain Extraction Finished")

    def check_mx(self):

        checker = MXChecker()

        domains = self.df["Company Domain"].tolist()

        results = checker.check_domains(domains)

        self.df["MX Status"] = ""

        self.df["MX Provider"] = ""

        for index, domain in enumerate(domains):

            domain = checker.normalize_domain(domain)

            result = results.get(domain)

            if result:

                self.df.at[index, "MX Status"] = (

                    "VALID"

                    if result["valid"]

                    else "INVALID"

                )

                self.df.at[index, "MX Provider"] = (

                    result["provider"]

                    if result["provider"]

                    else ""

                )

        checker.close()

        log.info("MX Checking Finished")

    def run(self):

        log.info("=" * 60)

        log.info("EMAIL INTELLIGENCE ENGINE STARTED")

        log.info("=" * 60)

        self.load()

        self.extract_domains()

        self.check_mx()

        log.info("=" * 60)

        log.info("PHASE 1 COMPLETED")

        log.info("=" * 60)

        return self.df