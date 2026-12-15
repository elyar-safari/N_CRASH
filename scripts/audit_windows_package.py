"""Compare code extracted from an existing PyInstaller executable to local source."""

import argparse
from hashlib import file_digest, sha256
import json
from marshal import loads
from pathlib import Path
from types import CodeType

from PyInstaller.archive.readers import CArchiveReader


def equal_code(left, right):
    # Code objects compare their bytecode, names, constants and line table.
    # PyInstaller rewrites filenames in nested code objects.
    def normalize(code):
        return code.replace(co_filename="", co_consts=tuple(
            normalize(value) if isinstance(value, CodeType) else value for value in code.co_consts
        ))

    return normalize(left) == normalize(right)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("executable", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    root = Path(__file__).resolve().parents[1]
    archive = CArchiveReader(str(args.executable))
    pyz = archive.open_embedded_archive("PYZ.pyz")
    sources = [root / "main.py", *sorted((root / "n_crash").rglob("*.py"))]
    modules = {}
    for source in sources:
        name = source.relative_to(root).with_suffix("").as_posix().replace("/", ".")
        name = name.removesuffix(".__init__")
        data = source.read_bytes()
        packaged = loads(archive.extract("main")) if name == "main" else (
            pyz.extract(name) if name in pyz.toc else None
        )
        if packaged is None:
            status = "absent"
        else:
            compiled = compile(data, packaged.co_filename, "exec", dont_inherit=True, optimize=0)
            status = "match" if equal_code(packaged, compiled) else "different"
        modules[name] = {"source": source.relative_to(root).as_posix(), "sha256": sha256(data).hexdigest(),
                         "status": status}
    with args.executable.open("rb") as stream:
        executable_sha256 = file_digest(stream, "sha256").hexdigest()
    result = {"executable": args.executable.as_posix(), "executable_sha256": executable_sha256,
              "python_source_manifest_sha256": sha256(json.dumps(modules, sort_keys=True).encode()).hexdigest(),
              "bundle_only_modules": sorted(name for name in pyz.toc
                                            if name.startswith("n_crash.") and name not in modules),
              "modules": modules,
              "external_extension": {
                  path.name: sha256(path.read_bytes()).hexdigest()
                  for path in sorted((root / "chrome_extension").iterdir()) if path.is_file()
              }}
    args.output.write_text(json.dumps(result, indent=2), encoding="utf-8")
    print(executable_sha256)
    print({status: sum(entry["status"] == status for entry in modules.values())
           for status in ("match", "absent", "different")})
    for name, entry in modules.items():
        if entry["status"] != "match":
            print(name, entry["status"])


if __name__ == "__main__":
    main()
