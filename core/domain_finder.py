"""
====================================================
Email Intelligence Engine
Domain Finder
====================================================
"""

from core.utils import extract_domain
from core.logger import log


class DomainFinder:

    def __init__(self, dataframe):

        self.df = dataframe

    def extract_from_website(self):

        log.info("Extracting domains from Website column...")

        total = len(self.df)

        extracted = 0

        for index, row in self.df.iterrows():

            website = row["Website"]

            domain = extract_domain(website)

            if domain:

                self.df.at[index, "Company Domain"] = domain

                extracted += 1

        log.info(f"Domains Extracted : {extracted}/{total}")

        return self.df