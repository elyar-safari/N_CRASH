from collections import defaultdict
from hashlib import file_digest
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
members = defaultdict(list)
with tarfile.open(archive, 'r:gz') as tar:
    for header in tar:
        name = PurePosixPath(header.name).name
        if header.isfile() and name in pending:
            with tar.extractfile(header) as stream:
                artifact_digest = file_digest(stream, 'sha256').hexdigest()
            if artifact_digest == pending[name]['sha256']:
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
