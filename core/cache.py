"""
====================================================
Cache
====================================================
"""

import json
from pathlib import Path


class Cache:

    def __init__(self):

        self.file = Path("database/cache.json")

        self.file.parent.mkdir(exist_ok=True)

        if not self.file.exists():

            self.file.write_text("{}")

        self.load()

    def load(self):

        self.data = json.loads(self.file.read_text())

    def save(self):

        self.file.write_text(
            json.dumps(
                self.data,
                indent=4
            )
        )

    def get(self, key):

        return self.data.get(key)

    def set(self, key, value):

        self.data[key] = value

        self.save()