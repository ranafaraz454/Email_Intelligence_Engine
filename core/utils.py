"""
====================================================
Email Intelligence Engine
Utility Functions
====================================================
"""

import re
from urllib.parse import urlparse


def clean_text(value):

    if value is None:
        return ""

    return str(value).strip()


def clean_name(name):

    name = clean_text(name)

    name = name.lower()

    name = re.sub(r"[^a-z]", "", name)

    return name


def clean_company(company):

    company = clean_text(company)

    company = re.sub(r"\s+", " ", company)

    return company


def extract_domain(url):

    url = clean_text(url)

    if url == "":
        return ""

    if not url.startswith(("http://", "https://")):
        url = "https://" + url

    try:

        domain = urlparse(url).netloc.lower()

        if domain.startswith("www."):
            domain = domain[4:]

        return domain

    except Exception:

        return ""


def is_valid_domain(domain):

    pattern = r"^[a-zA-Z0-9.-]+\.[a-zA-Z]{2,}$"

    return bool(re.match(pattern, domain))


def remove_www(domain):

    domain = clean_text(domain)

    if domain.startswith("www."):
        return domain[4:]

    return domain