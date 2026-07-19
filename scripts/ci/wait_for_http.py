from __future__ import annotations

import argparse
import socket
import sys
import time
from http.client import HTTPException, RemoteDisconnected
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen


def request_url(url: str, timeout: float) -> tuple[int | None, str]:
    request = Request(url, headers={"User-Agent": "internship-ci-healthcheck"})
    try:
        with urlopen(request, timeout=timeout) as response:
            body = response.read(500).decode("utf-8", errors="replace")
            return response.status, body
    except HTTPError as exc:
        body = exc.read(500).decode("utf-8", errors="replace")
        return exc.code, body
    except URLError as exc:
        return None, str(exc.reason)
    except (
        ConnectionError,
        HTTPException,
        OSError,
        RemoteDisconnected,
        socket.timeout,
        TimeoutError,
    ) as exc:
        return None, f"{type(exc).__name__}: {exc}"


def wait_for_url(
    url: str, deadline: float, interval: float, request_timeout: float
) -> bool:
    attempt = 0
    while time.monotonic() < deadline:
        attempt += 1
        status, body = request_url(url, request_timeout)
        if status is not None and 200 <= status < 300:
            print(f"{url} is healthy with HTTP {status}")
            return True
        status_text = "no HTTP response" if status is None else f"HTTP {status}"
        print(
            f"{url} not ready on attempt {attempt}: {status_text}; body: {body[:300]}"
        )
        time.sleep(interval)
    return False


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Wait for HTTP endpoints to return 2xx."
    )
    parser.add_argument("urls", nargs="+")
    parser.add_argument("--timeout", type=float, default=120.0)
    parser.add_argument("--interval", type=float, default=5.0)
    parser.add_argument("--request-timeout", type=float, default=5.0)
    args = parser.parse_args()

    deadline = time.monotonic() + args.timeout
    failures = [
        url
        for url in args.urls
        if not wait_for_url(url, deadline, args.interval, args.request_timeout)
    ]

    if failures:
        print("Health checks failed:")
        for url in failures:
            print(f"  - {url}")
        return 1

    print("All health checks passed.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
