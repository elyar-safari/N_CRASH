"""Export a locally approved result from a typed, offline research tool."""

import argparse
import json
from pathlib import Path

from n_crash.research_tools import approved_export, preview


MAX_REQUEST_BYTES = 65536


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("request", type=Path, help="Local JSON request containing a registered tool and arguments")
    parser.add_argument("--approve", help="Exact preview SHA-256 for local export")
    parser.add_argument("--output", type=Path, help="A fresh local export destination")
    args = parser.parse_args()
    try:
        with args.request.open("rb") as stream:
            data = stream.read(MAX_REQUEST_BYTES+1)
        if len(data) > MAX_REQUEST_BYTES:
            raise ValueError("The offline research request exceeds the size limit.")
        request = json.loads(data)
        if args.output:
            output = approved_export(request, args.approve)
            with args.output.open("x", encoding="utf-8") as stream:
                json.dump(output, stream, ensure_ascii=False, indent=2)
                stream.write("\n")
        elif args.approve:
            raise ValueError("An approved export requires a new local output path.")
        else:
            print(json.dumps(preview(request), ensure_ascii=False, indent=2))
    except (ValueError, OSError) as error:
        parser.exit(2, f"{error}\n")


if __name__ == "__main__":
    main()
