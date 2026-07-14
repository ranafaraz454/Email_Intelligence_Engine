"""
====================================================
Configuration
====================================================
"""

# ========= EMAIL AWESOME API KEYS =========

EMAIL_AWESOME_KEYS = [

    "4P7JcczPeyfPJ2A5nbV3mRxy7kahKEaolH7kUPf0",
    "YFvoVqbFbj2BJObg61tX7abIZigCfeXn4Avpo7t7",
    "e3t6WdIfZf7Y1gy8TdaUSaglNKfc9aR566TlWedN",
    "lhb1Pzdsc53O0XWwaHv8x32tQJaFlGiC4ebhC5px",
    "MtbE6WeGb786zHQQk58tm1o2dxXjwPuF97nDvGAS",
    "CihYG7Q36w2uVhXVaurxx2DPIBxyw8AX4BF1Bcgi",
    "i53phJJUu73pQsPwZuE3jjfwYnyaIq43UfyfL3Le"

]

# ========= THREADS =========

MAX_THREADS = 20

# ========= REQUEST =========

REQUEST_TIMEOUT = 30

MAX_RETRIES = 3

# ========= SMTP =========

SMTP_TIMEOUT = 10

# ========= CACHE =========

CACHE_FILE = "database/cache.json"

PATTERN_FILE = "database/company_patterns.json"

class Config:

    MX_THREADS = 100

    DNS_TIMEOUT = 3

    DNS_RETRY = 3

    DNS_SERVERS = [

        "1.1.1.1",

        "1.0.0.1",

        "8.8.8.8",

        "8.8.4.4"

    ]

    MX_SAVE_EVERY = 500

    MX_PROGRESS_EVERY = 500

    MX_CACHE_FILE = "database/mx_cache.json"

    SMTP_THREADS = 50

    SMTP_TIMEOUT = 10

    SMTP_RETRY = 2

    REQUEST_TIMEOUT = 30

    MAX_RETRIES = 3

    CACHE_FILE = "database/cache.json"

    PATTERN_FILE = "database/company_patterns.json"

