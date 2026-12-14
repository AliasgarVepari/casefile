"""AWS Lambda that keeps the public demo awake.

Render's free tier puts the site to sleep after 15 minutes without visitors, and waking it takes
about a minute. An EventBridge schedule runs this every 10 minutes so a visitor never waits.

Deployed 14 Dec 2026 in the owner's AWS account, region ap-south-1, as the function
`casefile-keep-awake`: Python 3.13, this file as `lambda_function.py` (handler
`lambda_function.lambda_handler`), timeout 2 minutes (a wake can take a minute), 128 MB.
Trigger: the EventBridge rule `casefile-keep-awake-every-10-min`, `rate(10 minutes)`.
Uses only the standard library; needs no permissions beyond the default execution role.
"""

import time
import urllib.request

URL = "https://casefile-jxrp.onrender.com/api/health"


def lambda_handler(event, context):
    started = time.monotonic()
    with urllib.request.urlopen(URL, timeout=110) as response:
        status = response.status
    seconds = round(time.monotonic() - started, 1)
    print(f"HTTP {status} in {seconds}s")
    return {"status": status, "seconds": seconds}
