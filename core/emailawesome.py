"""
====================================================
Email Awesome API
Version 3.0
Part 1
====================================================
"""

import time
import requests

from core.logger import log
from core.api_manager import APIManager
from config import EMAIL_AWESOME_KEYS


class EmailAwesome:

    BASE_URL = "https://api.emailawesome.com"

    def __init__(self):

        self.api = APIManager(EMAIL_AWESOME_KEYS)

    # ---------------------------------------------------------
    # Headers
    # ---------------------------------------------------------

    def headers(self, api_key):

        return {

            "Accept": "application/json",

            "Content-Type": "application/json",

            "x-api-key": api_key

        }

    # ---------------------------------------------------------
    # Create Validation
    # ---------------------------------------------------------

    def create_validation(self, email):

        api_key = self.api.get_key()

        url = (

            self.BASE_URL +

            "/api/validations/email_validation"

        )

        payload = {

            "email": email

        }

        try:

            response = requests.post(

                url,

                headers=self.headers(api_key),

                json=payload,

                timeout=30

            )

            print("\nPOST STATUS :", response.status_code)

            print(response.text)

            if response.status_code not in [200, 201]:

                log.error(

                    f"POST Failed : {response.status_code}"

                )

                return None

            data = response.json()

            data["_api_key"] = api_key

            return data

        except Exception as e:

            log.error(str(e))

            return None

    # ---------------------------------------------------------
    # Get Validation
    # ---------------------------------------------------------

    def get_validation(

        self,

        validation_id,

        api_key

    ):

        url = (

            self.BASE_URL +

            f"/api/validations/email_validation/{validation_id}"

        )

        try:

            response = requests.get(

                url,

                headers=self.headers(api_key),

                timeout=30

            )

            print(

                "GET STATUS :",

                response.status_code

            )

            if response.status_code != 200:

                print(response.text)

                return None

            data = response.json()

            print(data)

            return data

        except Exception as e:

            log.error(str(e))

            return None
        
            # ---------------------------------------------------------
    # Wait Until Complete
    # ---------------------------------------------------------

    def wait_until_complete(
        self,
        validation_id,
        api_key,
        timeout=120,
        interval=2
    ):

        start = time.time()

        while True:

            result = self.get_validation(
                validation_id,
                api_key
            )

            if result is None:

                return {

                    "status": "ERROR",

                    "email_address": "",

                    "email_address_status": "UNKNOWN"

                }

            status = result.get("status", "").upper()

            print(f"Current Status : {status}")

            if status == "COMPLETE":

                return result

            if status == "FAILED":

                return result

            if time.time() - start >= timeout:

                return {

                    "status": "TIMEOUT",

                    "email_address": "",

                    "email_address_status": "UNKNOWN"

                }

            time.sleep(interval)

    # ---------------------------------------------------------
    # Verify Email
    # ---------------------------------------------------------

    def verify(self, email):

        log.info(f"Verifying : {email}")

        created = self.create_validation(email)

        if created is None:

            return {

                "status": "ERROR",

                "email_address": email,

                "email_address_status": "UNKNOWN"

            }

        validation_id = created.get("id")

        api_key = created.get("_api_key")

        if validation_id is None:

            return {

                "status": "ERROR",

                "email_address": email,

                "email_address_status": "UNKNOWN"

            }

        result = self.wait_until_complete(

            validation_id,

            api_key

        )

        return {

            "id": validation_id,

            "status": result.get(

                "status",

                "UNKNOWN"

            ),

            "email_address": result.get(

                "email_address",

                email

            ),

            "email_address_status": result.get(

                "email_address_status",

                "UNKNOWN"

            )

        }

    # ---------------------------------------------------------
    # Batch Verify
    # ---------------------------------------------------------

    def verify_batch(self, emails):

        results = []

        total = len(emails)

        for index, email in enumerate(emails, start=1):

            log.info(

                f"[{index}/{total}] {email}"

            )

            result = self.verify(email)

            results.append(result)

        return results