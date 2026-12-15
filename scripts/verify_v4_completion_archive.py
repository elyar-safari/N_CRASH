"""Check the published completion archive against its files and pinned predecessors."""

from collections import Counter
import csv
from hashlib import file_digest, sha256
from io import StringIO
import json
from pathlib import Path
import sys
from zipfile import ZipFile


def digest(path):
    with path.open("rb") as stream:
        return file_digest(stream, "sha256").hexdigest()


def rows(blob):
    return {row["id"]: row for row in csv.DictReader(StringIO(blob.decode("utf-8-sig")))}


def verify(target):
    folder = target.with_suffix("")
    with ZipFile(target) as bundle:
        assert bundle.testzip() is None
        manifest = json.loads(bundle.read("FILE_SHA256.json"))
        members = set(bundle.namelist())
        assert members == {*manifest, "FILE_SHA256.json"}
        for name, expected in manifest.items():
            payload = bundle.read(name)
            assert sha256(payload).hexdigest() == expected and payload == (folder / name).read_bytes()
        assert all(Path(name).suffix in {".csv", ".json", ".log", ".md", ".xml", ".png"} for name in members)
        anchors = json.loads(bundle.read("PREVIOUS_AUDITS.json"))
        older_members = {}
        for name, expected in anchors.items():
            previous = target.parent / name
            assert digest(previous) == expected
            with ZipFile(previous) as old:
                older_members[name] = set(old.namelist())
        matrix = rows(bundle.read("REQUIREMENT_TRACEABILITY_MATRIX.csv"))
        ledger = rows(bundle.read("REQUIREMENT_CLOSURE_LEDGER.csv"))
        before_after = rows(bundle.read("BEFORE_AFTER_REQUIREMENTS.csv"))
        outstanding = rows(bundle.read("REMAINING_REQUIREMENTS.csv"))
        status = json.loads(bundle.read("AUDIT_STATUS.json"))
        counts = Counter(item["status"] for item in matrix.values())
        recorded_changes = {key for key, row in before_after.items()
                            if row["before"] == "Partially implemented" and row["after"] == "Verified"}
        assert len(matrix) == len(before_after) == 973 and counts == status["totals"]
        assert status["applicable"] == sum(counts[k] for k in ("Verified", "Partially implemented", "Blocked")) == 918
        assert status["verified"] == counts["Verified"] == 813 + len(recorded_changes)
        assert set(status["newly_verified"]) == recorded_changes
        assert outstanding.keys() == {key for key, row in matrix.items()
                                       if row["status"] in ("Partially implemented", "Blocked")}
        assert all(row["remaining_evidence"] and row["technical_work"] for row in outstanding.values())
        assert all(matrix[key]["status"] == row["status"] for key, row in ledger.items())
        evidence_count = 0
        for row in matrix.values():
            for pointer in filter(None, row["verification_evidence"].split("; ")):
                archive, separator, member = pointer.partition("!/")
                assert member in older_members[archive] if separator else archive in members, pointer
                evidence_count += 1
        smoke = json.loads(bundle.read("evidence/packaged-smokes.json"))
        native = json.loads(bundle.read("evidence/desktop.json"))
        performance = json.loads(bundle.read("FRESH_30_MINUTE_BENCHMARK.json"))
        assert performance["executable_sha256"] == smoke["executable_sha256"]
        assert performance["build"] == native["build"]
        for screenshot in native["screenshots"]:
            assert manifest["screenshots/" + screenshot["file"]] == screenshot["sha256"]
        assert len(native["screenshots"]) == 15
        print(json.dumps({"sha256": digest(target), "entries": len(members), "matrix_evidence_pointers": evidence_count,
                          "verified": status["verified"], "newly_verified": sorted(recorded_changes),
                          "remaining": len(outstanding), "native_screenshots": len(native["screenshots"])}, indent=2))


if __name__ == "__main__":
    verify(Path(sys.argv[1]).resolve(strict=True))
