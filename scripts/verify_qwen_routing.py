"""Exercise the real dashboard preview API without authorizing execution."""

import argparse
import csv
import json
import tempfile
import threading
from pathlib import Path
from urllib.request import Request, urlopen

from dna.core.config import Settings
from dna.dashboard.server import DashboardHTTPServer


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("csv", type=Path, nargs="?")
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as folder:
        root = Path(folder)
        path = args.csv or root / "review.csv"
        if not args.csv:
            with path.open("w", newline="", encoding="utf8") as stream:
                writer = csv.writer(stream)
                writer.writerow(["requirement_id", "description"])
                for index, description in enumerate(
                    [
                        "Show the status when Refresh is clicked.",
                        "The application should work properly.",
                        "Display the active profile.",
                        "Enter a name and save the form.",
                        "Check the connected printer.",
                        "Show the date after selecting a day.",
                        "Clear the search field.",
                        "Verify the current mode.",
                        "Select a file and open its preview.",
                    ],
                    1,
                ):
                    writer.writerow([f"R{index}", description])
        settings = Settings(workspace_dir=root / "workspaces", report_dir=root / "reports")
        with DashboardHTTPServer(("127.0.0.1", 0), settings) as server:
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                request = Request(
                    f"http://127.0.0.1:{server.server_port}/api/requirements/preview",
                    data=json.dumps({"path": str(path.resolve(strict=True))}).encode(),
                    headers={"Content-Type": "application/json"},
                )
                with urlopen(request, timeout=settings.llm_timeout_seconds + 30) as response:
                    preview = json.load(response)
            finally:
                server.shutdown()
                thread.join(timeout=2)
        print(settings.llm_model)
        print("Reviewed identity", preview["normalized_hash"])
        for row in preview["requirements"]:
            print(json.dumps(row))
        print(
            "Analyzed",
            preview["analyzed"],
            "of",
            preview["count"],
            "requests",
            preview["model_calls"],
            "ms",
            preview["inference_ms"],
        )
        if preview["analyzed"] != preview["count"]:
            raise SystemExit(1)


if __name__ == "__main__":
    main()
