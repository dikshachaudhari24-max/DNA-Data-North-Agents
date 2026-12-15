"""Read a persisted dashboard execution report; never dispatch or replay actions."""

import argparse
import json
from urllib.parse import urlsplit
from urllib.request import ProxyHandler, build_opener


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dashboard", required=True, help="Existing loopback dashboard URL")
    parser.add_argument("--session", required=True, help="Existing approved execution session")
    args = parser.parse_args()
    url = urlsplit(args.dashboard)
    if url.scheme != "http" or url.hostname != "127.0.0.1" or url.username or url.password:
        parser.error("Only the existing local HTTP dashboard is supported")
    if not args.session.startswith("dashboard_") or not args.session[10:].isalnum():
        parser.error("Invalid dashboard session")
    opener = build_opener(ProxyHandler({}))
    with opener.open(
        args.dashboard.rstrip("/") + "/api/runs/" + args.session, timeout=10
    ) as response:
        report = json.loads(response.read(5_000_000))
    print(
        json.dumps(
            {
                "read_only": True,
                "status": report.get("status"),
                "requirements": report.get("requirement_results", []),
                "integrity": report.get("functional_report", {}),
            },
            indent=2,
        )
    )


if __name__ == "__main__":
    main()
