from ast import literal_eval
from base64 import urlsafe_b64decode
from collections import Counter, defaultdict
import csv
from hashlib import file_digest
from importlib.metadata import distributions
import json
from pathlib import Path, PureWindowsPath


root = Path.cwd()
build = root / 'build/v4-closure-candidate-20261203'
bundle = root / 'dist-research-v4-closure-candidate-20261203/N_CRASH_RESEARCH_STUDIO_V4'
inventory_file = build / 'native-signature-inventory.json'
abi = json.loads((build / 'openssl-abi-final.json').read_bytes())
inventory = json.loads(inventory_file.read_bytes())
bins = ('.dll', '.exe', '.pyd')


def sha(path):
    with path.open('rb') as stream:
        return file_digest(stream, 'sha256').hexdigest()


def write(path, result):
    path.write_text(json.dumps(result, indent=2) + '\n', encoding='utf-8')


def toc_path(value):
    return PureWindowsPath(value).as_posix().casefold()


raw, = literal_eval((build / 'package-build/N_CRASH_STUDIO_V3/COLLECT-00.toc').read_text(encoding='utf-8'))
collected = {toc_path(destination): (Path(source), access) for destination, source, access in raw
             if PureWindowsPath(destination).suffix.casefold() in bins}
assert len(collected) == inventory['available_files'] == 715
metadata = defaultdict(list)
sites = ('build/v4-ingress-closeout/official-qt-site', 'build/stabilization/venv-isolated/Lib/site-packages',
         'build/v4-followup/pdf-dependencies')
for distribution in distributions(path=[str(root / parent) for parent in sites]):
    records = distribution.read_text('RECORD')
    if not records:
        continue
    for path, hash_field, size in csv.reader(records.splitlines()):
        if PureWindowsPath(path).suffix.casefold() not in bins or not hash_field.startswith('sha256='):
            continue
        encoded = hash_field.removeprefix('sha256=')
        digest = urlsafe_b64decode(encoded + '=' * (-len(encoded) % 4)).hex()
        origin = distribution.locate_file(path).resolve()
        metadata[origin].append({'distribution': distribution.metadata['Name'], 'version': distribution.version,
                                 'member': PureWindowsPath(path).as_posix(), 'sha256': digest})

groups = Counter()
distributions_seen = Counter()
evidence = []
for checked in inventory['files']:
    relative = checked['path']
    assert len(checked['sha256']) == 64 and sha(bundle / relative) == checked['sha256']
    source, access = collected[toc_path(relative.removeprefix('_internal/'))]
    input_sha = sha(source)
    candidates = metadata[source.resolve()]
    matches = [item for item in candidates if item['sha256'] == checked['sha256']]
    assert len(matches) <= 1
    item = {'path': relative, 'sha256': checked['sha256'], 'source_type': access, 'source_hash_matches': input_sha == checked['sha256'],
            'signature': checked['signature']}
    if matches:
        item['record'] = matches[0]
        distributions_seen[f"{matches[0]['distribution']} {matches[0]['version']}"] += 1
    elif candidates:
        item['installed_record_differs'] = [candidate['distribution'] for candidate in candidates]
    name = Path(relative).name.casefold()
    if name in abi['dlls']:
        assert abi['dlls'][name]['sha256'] == checked['sha256']
        item['openssl_publisher_source_build'] = True
    if not item['source_hash_matches']:
        item['collected_source_sha256'] = input_sha
    status = ('valid_authenticode' if checked['signature'] == 'Valid' else
              'verified_openssl_source_build' if item.get('openssl_publisher_source_build') else
              'frozen_project_executable' if relative == 'N_CRASH_RESEARCH_STUDIO_V4.exe' else
              'wheel_member_digest' if matches else 'other_collected_binary')
    item['strongest_evidence'] = status
    groups[status] += 1
    evidence.append(item)

assert len(evidence) == len({item['path'] for item in evidence}) == inventory['available_files']
inventory['signature_counts'] = [{'status': name, 'count': count}
                                 for name, count in sorted(Counter(row['signature'] for row in inventory['files']).items())]
write(inventory_file, inventory)
receipt = {'candidate_sha256': inventory['candidate_sha256'], 'native_files': len(evidence),
           'publisher_signature_counts': inventory['signature_counts'],
           'collection_input_bytes_match': sum(item['source_hash_matches'] for item in evidence),
           'matched_installed_wheel_members': sum(distributions_seen.values()),
           'by_distribution': dict(sorted(distributions_seen.items())),
           'strongest_evidence': groups, 'files': evidence,
           'scope': 'Native Windows executable files only. Wheel member evidence is distinct from publisher signing.'}
write(build / 'native-collection-provenance.json', receipt)
print(json.dumps({key: receipt[key] for key in ('native_files', 'publisher_signature_counts', 'collection_input_bytes_match',
                                                'matched_installed_wheel_members', 'strongest_evidence')}))
