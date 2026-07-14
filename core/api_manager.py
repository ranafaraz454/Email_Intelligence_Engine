"""
====================================================
API KEY MANAGER
====================================================
"""

from itertools import cycle
from core.logger import log


class APIManager:

    def __init__(self, api_keys):

        self.api_keys = [k.strip() for k in api_keys if k.strip()]

        if not self.api_keys:
            raise Exception("No API Keys Found")

        self.pool = cycle(self.api_keys)

        log.info(f"Loaded {len(self.api_keys)} API Keys")

    def get_key(self):

        return next(self.pool)