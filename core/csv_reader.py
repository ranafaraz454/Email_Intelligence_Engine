"""
====================================================
Email Intelligence Engine
CSV Reader
====================================================
"""

from pathlib import Path
import pandas as pd

from core.logger import log


class CSVReader:

    REQUIRED_COLUMNS = [
        "Full Name",
        "First Name",
        "Last Name",
        "Title",
        "Company Name",
        "Person Linkedin",
        "Location",
        "Employee count",
        "Industry",
        "Company Location",
        "Website",
        "Company Linkedin"
    ]

    def __init__(self, file_path):

        self.file_path = Path(file_path)
        self.df = None

    def file_exists(self):

        if not self.file_path.exists():
            raise FileNotFoundError(
                f"CSV not found : {self.file_path}"
            )

        log.info(f"CSV Found : {self.file_path}")

    def load_csv(self):

        log.info("Loading CSV...")

        self.df = pd.read_csv(
            self.file_path,
            dtype=str,
            keep_default_na=False
        )

        log.info(f"Rows : {len(self.df)}")
        log.info(f"Columns : {len(self.df.columns)}")

    def validate_columns(self):

        missing = []

        for col in self.REQUIRED_COLUMNS:

            if col not in self.df.columns:
                missing.append(col)

        if missing:

            raise Exception(
                f"Missing Columns : {missing}"
            )

        log.info("All Required Columns Found")

    def clean_whitespace(self):

        log.info("Cleaning whitespace...")

        self.df = self.df.apply(
            lambda col: col.str.strip()
            if col.dtype == "object"
            else col
        )

    def replace_empty(self):

        self.df.replace(
            {
                "nan": "",
                "None": "",
                "NULL": ""
            },
            inplace=True
        )

    def add_output_columns(self):

        new_columns = [

            "Company Domain",

            "Generated Email",

            "Email Pattern",

            "MX Status",

            "SPF Status",

            "DMARC Status",

            "SMTP Status",

            "Catch-All",

            "Confidence Score",

            "Email Awesome Status",

            "Final Email",

            "Verification Source"

        ]

        for col in new_columns:

            if col not in self.df.columns:

                self.df[col] = ""

        log.info("Output Columns Added")

    def read(self):

        self.file_exists()

        self.load_csv()

        self.validate_columns()

        self.clean_whitespace()

        self.replace_empty()

        self.add_output_columns()

        return self.df