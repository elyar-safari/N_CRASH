"""Bundle and verify the private Windows companion and its separate acceptance evidence."""

import argparse
from hashlib import file_digest, sha256
import json
from pathlib import Path
import subprocess
from xml.etree import ElementTree
from zipfile import ZIP_DEFLATED, ZipFile


ROOT = Path.cwd()
RUN = ROOT / "build/v4-1-math-ai-closeout-20261207"
APP = ROOT / "N_CRASH_V4_1_REMOTE_IPHONE_COMPANION.zip"
AUDIT = ROOT / "N_CRASH_V4_1_REMOTE_IPHONE_COMPANION_AUDIT.zip"


def write_archive(target, contents):
    manifest = {name: sha256(data).hexdigest() for name, data in sorted(contents.items())}
    checked = dict(contents, **{"FILE_SHA256.json": (json.dumps(manifest, indent=2)+"\n").encode()})
    temporary = target.with_suffix(".zip.tmp")
    with ZipFile(temporary, "w", ZIP_DEFLATED, compresslevel=7) as archive:
        for name, data in sorted(checked.items()):
            archive.writestr(name, data)
    with ZipFile(temporary) as archive:
        assert archive.testzip() is None
        assert set(archive.namelist()) == manifest.keys() | {"FILE_SHA256.json"}
        assert all(sha256(archive.read(name)).hexdigest() == digest for name, digest in manifest.items())
        assert all(not name.startswith(("data/", "backups/", ".git/", "mobile/node_modules/"))
                   and Path(name).suffix.casefold() not in {".key", ".cer", ".db", ".sqlite3", ".exe", ".zip"}
                   for name in archive.namelist())
    temporary.replace(target)
    with target.open("rb") as stream:
        return file_digest(stream, "sha256").hexdigest(), len(manifest)


def assemble(*, tested_bundle=False):
    tests = ElementTree.fromstring((RUN / "mobile.xml").read_bytes())
    assert len(list(tests.iter("testcase"))) == 16
    assert all(not int(suite.get(key, "0")) for suite in tests.iter("testsuite") for key in ("failures", "errors", "skipped"))
    for name in ("mobile-build", "mobile-final"):
        assert (RUN / f"{name}-exit.txt").read_text().strip() == "0"
    git = subprocess.check_output(["git", "ls-files", "-z"], cwd=ROOT)
    tracked = [path.decode() for path in git.split(b"\0") if path]
    included = [name for name in tracked if name.startswith(("n_crash/", "mobile/", "chrome_extension/", "docs/MOBILE_", "tests/"))
                or name.startswith("requirements") and name.endswith(".txt")
                or name in {"main.py", "README.md", "pyproject.toml"} or name.endswith("_N_CRASH_Mobile.ps1")]
    files = {name: (ROOT/name).read_bytes() for name in included}
    # Keep the bundled client ready to serve from a Windows source checkout.
    for path in (ROOT / "mobile/dist").rglob("*"):
        if path.is_file():
            files[path.relative_to(ROOT).as_posix()] = path.read_bytes()
    assert b"__SHELL_CACHE__" not in files["mobile/dist/sw.js"]
    assert {"mobile/dist/index.html", "mobile/dist/manifest.webmanifest", "Setup_N_CRASH_Mobile.ps1"} <= files.keys()
    if tested_bundle:
        assert (RUN/"mobile-delivery-tests-exit.txt").read_text().strip()=="0"
        bundled_suite=ElementTree.fromstring((RUN/"mobile-delivery-tests.xml").read_bytes())
        assert len(list(bundled_suite.iter("testcase")))==16
        assert all(not int(suite.get(key,"0")) for suite in bundled_suite.iter("testsuite")
                   for key in ("errors","failures","skipped"))
        with APP.open("rb") as stream:
            binary_hash=file_digest(stream,"sha256").hexdigest()
        assert (RUN/"mobile-delivery-tested-sha256.txt").read_text().strip()==binary_hash
        with ZipFile(APP) as packaged:
            manifest=json.loads(packaged.read("FILE_SHA256.json"))
            assert packaged.testzip() is None and manifest.keys()==files.keys()
            assert all(sha256(packaged.read(name)).hexdigest()==expected==sha256(files[name]).hexdigest()
                       for name,expected in manifest.items())
        binary_members=len(manifest)
    else:
        binary_hash, binary_members = write_archive(APP, files)
    status = (ROOT/"docs/verification/v4-1-20261207/MOBILE_WORKSTREAM_STATUS.md").read_bytes()
    audit = {"MOBILE_WORKSTREAM_STATUS.md": status,
             "MOBILE_INSTALL.md": (ROOT/"docs/MOBILE_INSTALL.md").read_bytes(),
             "MOBILE_SECURITY.md": (ROOT/"docs/MOBILE_SECURITY.md").read_bytes(),
             "MOBILE_PWA_SHA256.json": (json.dumps({"file": APP.name, "sha256": binary_hash, "members": binary_members}, indent=2)+"\n").encode(),
             "evidence/mobile.xml": (RUN/"mobile.xml").read_bytes(),
             "evidence/mobile-test-results.txt": (RUN/"mobile-final.log").read_bytes(),
             "evidence/frontend-build.txt": (RUN/"mobile-build.log").read_bytes()}
    if tested_bundle:
        for name in ("mobile-delivery-tests.xml","mobile-delivery-tests.log","mobile-delivery-tested-sha256.txt"):
            audit[f"evidence/{name}"]=(RUN/name).read_bytes()
    for path in sorted((RUN/"mobile-screenshots-final").glob("*.png")):
        image = path.read_bytes()
        assert image.startswith(b"\x89PNG\r\n\x1a\n")
        audit[f"screenshots/{path.name}"] = image
    assert len([name for name in audit if name.startswith("screenshots/")]) == 11
    audit_hash, count = write_archive(AUDIT, audit)
    print(json.dumps({"companion": str(APP), "companion_sha256": binary_hash, "companion_hashes": binary_members,
                      "audit": str(AUDIT), "audit_sha256": audit_hash, "audit_hashes": count}, indent=2))


if __name__ == "__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--tested-bundle",action="store_true")
    assemble(tested_bundle=parser.parse_args().tested_bundle)
