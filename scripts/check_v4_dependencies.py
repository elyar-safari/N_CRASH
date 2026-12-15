"""Record dependencies and vendor advisory IDs for the isolated build runtime."""

import argparse
from datetime import datetime, timezone
from importlib.metadata import distribution, distributions
import json
from pathlib import Path
import ssl
import sqlite3
import subprocess
import sys
from urllib.error import URLError
from urllib.request import Request, urlopen


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    if not sys.flags.no_user_site:
        parser.error("Disable the user package site for the release dependency check.")
    names = {item.metadata["Name"] for item in distributions() if item.metadata.get("Name")}
    packages = sorted({(name, distribution(name).version) for name in names}, key=lambda entry: entry[0].casefold())
    shadowed = sorted({(item.metadata["Name"], item.version) for item in distributions()
                       if item.metadata.get("Name") and (item.metadata["Name"], item.version) not in packages})
    pip = subprocess.run([sys.executable, "-m", "pip", "check"], capture_output=True, text=True, timeout=30)
    output = {"checked_utc": datetime.now(timezone.utc).isoformat(), "python": sys.version.split()[0],
              "sqlite": sqlite3.sqlite_version, "openssl": ssl.OPENSSL_VERSION,
              "pip_check": {"exit_code": pip.returncode, "outcome": pip.stdout.strip()},
              "distributions": [{"name": name, "version": version} for name, version in packages],
              "shadowed_distributions": [{"name": name, "version": version} for name, version in shadowed]}
    queries = [{"package": {"name": name, "ecosystem": "PyPI"}, "version": version} for name, version in packages]
    uri = "https://api.osv.dev/v1/querybatch"
    request = Request(uri, data=json.dumps({"queries": queries}).encode(),
                      headers={"Content-Type": "application/json"})
    try:
        with urlopen(request, timeout=25) as response:
            results = json.load(response)["results"]
        if len(results) != len(queries):
            raise ValueError("Unexpected advisory result count.")
        output["osv"] = {"status": "verified response", "queries": len(queries), "matches": [
            {"package": query["package"]["name"], "version": query["version"],
             "advisories": [issue["id"] for issue in result["vulns"]]}
            for query, result in zip(queries, results) if result.get("vulns")]}
    except (KeyError, OSError, TypeError, URLError, ValueError) as error:
        output["osv"] = {"status": "unavailable", "reason": type(error).__name__, "queries": len(queries)}
    with args.output.open("x", encoding="utf-8") as stream:
        json.dump(output, stream, indent=2)
    if pip.returncode:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
