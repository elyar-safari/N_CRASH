from ast import literal_eval
from collections import defaultdict
from hashlib import file_digest, sha256
import json
from pathlib import Path, PurePosixPath
import tarfile


build = Path('build/v4-closure-candidate-20261203')
asset = json.loads((build / 'cpython-publisher-asset.json').read_bytes())
archive = Path('build/windows-closeout/python-ranges/verified-runtime.tar.gz')
collection = json.loads((build / 'native-collection-provenance.json').read_bytes())
pending = {Path(row['path']).name: row for row in collection['files']
           if row['strongest_evidence'] == 'other_collected_binary'}
assert len(pending) == 22
with archive.open('rb') as stream:
    checksum = file_digest(stream, 'sha256').hexdigest()
assert 'sha256:' + checksum == asset['digest'] and asset['size'] == archive.stat().st_size
runtime = Path('build/v4-candidate-final-20261202/verified-cpython-3510').resolve()
analysis_file = build / 'package-build/N_CRASH_STUDIO_V3/Analysis-00.toc'
analysis = literal_eval(analysis_file.read_text(encoding='utf-8'))
inputs = {Path(path).resolve() for index in (11, 13, 14, 15, 18, 19) for _, path, _ in analysis[index]
          if path and Path(path).is_file() and Path(path).resolve().is_relative_to(runtime)}
overrides = {'DLLs/libcrypto-3-x64.dll', 'DLLs/libssl-3-x64.dll'}
expected = {}
for source in inputs:
    relative = source.relative_to(runtime).as_posix()
    if relative not in overrides:
        with source.open('rb') as stream:
            expected['python/' + relative] = file_digest(stream, 'sha256').hexdigest()
members = defaultdict(list)
input_matches = {}
with tarfile.open(archive, 'r:gz') as tar:
    for header in tar:
        name = PurePosixPath(header.name).name
        if header.isfile() and (name in pending or header.name in expected):
            with tar.extractfile(header) as stream:
                artifact_digest = file_digest(stream, 'sha256').hexdigest()
            if header.name in expected and artifact_digest == expected[header.name]:
                input_matches[header.name] = artifact_digest
            if name in pending and artifact_digest == pending[name]['sha256']:
                members[name].append({'publisher_member': header.name, 'sha256': artifact_digest,
                                      'package_path': pending[name]['path']})
assert all(len(members[name]) == 1 for name in pending)
receipt = {'scope': 'Validate the exact 22 remaining CPython binary files against the immutable distributor archive',
           'candidate_sha256': collection['candidate_sha256'], 'distributor': 'Astral python-build-standalone',
           'release': 'https://github.com/astral-sh/python-build-standalone/releases/tag/20261124',
           'publisher_asset': asset, 'publisher_archive_sha256': checksum,
           'matching_package_files': len(members), 'files': [rows[0] for _, rows in sorted(members.items())]}
(build / 'cpython-publisher-runtime.json').write_text(json.dumps(receipt, indent=2) + '\n', encoding='utf-8')
print(json.dumps({key: receipt[key] for key in ('distributor', 'publisher_archive_sha256', 'matching_package_files')}))
actual_overrides = sorted(path.relative_to(runtime).as_posix() for path in inputs
                          if path.relative_to(runtime).as_posix() in overrides)
complete = {'candidate_sha256': collection['candidate_sha256'], 'runtime_inputs': len(inputs),
            'exact_distributor_archive_matches': len(input_matches),
            'publisher_archive': asset['browser_download_url'], 'publisher_archive_sha256': checksum,
            'collection_overrides_from_verified_openssl_build': actual_overrides,
            'unmatched_publisher_inputs': sorted(expected.keys() - input_matches.keys()),
            'matched_content_aggregate_sha256': sha256(json.dumps(input_matches, sort_keys=True).encode()).hexdigest()}
(build / 'cpython-collection-inputs.json').write_text(json.dumps(complete, indent=2) + '\n', encoding='utf-8')
print(json.dumps({name: complete[name] for name in ('runtime_inputs', 'exact_distributor_archive_matches',
                                                   'unmatched_publisher_inputs')}))
