from datetime import UTC, datetime, timedelta
from email.utils import format_datetime
from time import sleep

import httpx

from .schemas import RAILWAY, TRAIN


def simulation():
    counts = {}

    def respond(request):
        endpoint = request.url.path.split(":")[-1]
        n = counts.get(endpoint, 0)
        counts[endpoint] = n + 1
        sleep(0.025 + n % 4 * 0.015)
        now = datetime.now(UTC)
        generated = now - timedelta(seconds=30 + n % 3 * 5)
        base = {
            "odpt:railway": RAILWAY,
            "dc:date": generated.isoformat(),
            "dct:valid": (generated + timedelta(minutes=5)).isoformat(),
        }
        delay = (0, 60, 60, 180, 0)[n % 5]
        if endpoint == TRAIN:
            rows = [
                dict(
                    base,
                    **{
                        "owl:sameAs": f"demo-{i}",
                        "odpt:fromStation": "demo.A",
                        "odpt:toStation": None,
                        "odpt:delay": delay if i else 0,
                    },
                )
                for i in range(2)
            ]
        else:
            rows = [
                dict(
                    base,
                    **{
                        "odpt:trainInformationStatus": {
                            "ja": "遅延" if delay >= 180 else "平常運転"
                        },
                        "odpt:trainInformationText": {"ja": "架空の運行情報です"},
                    },
                )
            ]
        return httpx.Response(200, json=rows, headers={"Date": format_datetime(now, usegmt=True)})

    return httpx.MockTransport(respond)
