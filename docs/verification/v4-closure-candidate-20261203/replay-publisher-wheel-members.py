from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from hashlib import file_digest
import json
from pathlib import Path
import re
import shutil
import subprocess
from urllib.parse import urlsplit
from urllib.request import urlopen
from zipfile import ZipFile


build = Path('build/v4-closure-candidate-20261203')
collection = json.loads((build / 'native-collection-provenance.json').read_bytes())
rows_by_distribution = defaultdict(list)
for row in collection['files']:
    if row['strongest_evidence'] == 'wheel_member_digest':
        member = row['record']
        rows_by_distribution[(member['distribution'], member['version'])].append(row)
wheels = [Path(line) for line in subprocess.check_output(
    ['rg', '--files', '--no-ignore', 'build', '-g', '*.whl'], text=True).splitlines()]
download = build / 'provenance-wheels'
download.mkdir(exist_ok=True)


def sha(path):
    with path.open('rb') as stream:
        return file_digest(stream, 'sha256').hexdigest()


def canonical(name):
    return re.sub(r'[-_.]+', '_', name).casefold()


def verify(key, expected):
    distribution, version = key
    metadata_url = f'https://pypi.org/pypi/{distribution}/{version}/json'
    with urlopen(metadata_url, timeout=15) as response:
        found = json.load(response)['urls']
    published = {item['filename'].casefold(): item for item in found
                 if item['packagetype'] == 'bdist_wheel' and item['filename'].endswith('-win_amd64.whl')}
    prefix = canonical(distribution) + '-' + version + '-'
    cached = sorted((path for path in wheels if path.name.casefold().startswith(prefix)
                     and path.name.casefold() in published), key=lambda path: str(path))
    if not cached:
        if canonical(distribution) != 'charset_normalizer':
            raise RuntimeError(f'No cached exact wheel for {distribution} {version}.')
        entry = next(item for item in published.values() if '-cp311-cp311-' in item['filename'])
        web = urlsplit(entry['url'])
        assert (web.scheme, web.hostname) == ('https', 'files.pythonhosted.org')
        wheel = download / entry['filename']
        if not wheel.is_file():
            with urlopen(entry['url'], timeout=35) as response, wheel.open('xb') as stream:
                shutil.copyfileobj(response, stream)
        cached = [wheel]

    expected_members = {row['record']['member']: row['sha256'] for row in expected}
    for wheel in cached:
        entry = published[wheel.name.casefold()]
        if wheel.stat().st_size != entry['size'] or sha(wheel) != entry['digests']['sha256']:
            continue
        with ZipFile(wheel) as archive:
            if not expected_members.keys() <= set(archive.namelist()):
                continue
            with_integrity = 0
            for name, value in expected_members.items():
                with archive.open(name) as stream:
                    with_integrity += file_digest(stream, 'sha256').hexdigest() == value
            if with_integrity == len(expected_members):
                return {'name': distribution, 'version': version, 'wheel': wheel.name, 'wheel_bytes': entry['size'],
                        'published_sha256': entry['digests']['sha256'], 'publisher_metadata': metadata_url,
                        'publisher_download': entry['url'], 'member_count': len(expected_members),
                        'package_file_count': len(expected),
                        'package_files': {row['path']: row['sha256'] for row in expected}}
    raise ValueError(f'Publisher wheel content did not match {distribution} {version}.')


with ThreadPoolExecutor(max_workers=4) as pool:
    audits = {key: pool.submit(verify, key, rows) for key, rows in sorted(rows_by_distribution.items())}
    results = [future.result() for future in audits.values()]
assert len(results) == 22 and sum(row['package_file_count'] for row in results) == 338
receipt = {'scope': 'Authenticate wheel archive bytes against published digests and independently verify every unsigned native wheel member',
           'candidate_sha256': collection['candidate_sha256'], 'publisher_archives': len(results),
           'matched_packaged_native_files': sum(row['package_file_count'] for row in results), 'wheels': results}
(build / 'publisher-wheel-native-members.json').write_text(json.dumps(receipt, indent=2) + '\n', encoding='utf-8')
print(json.dumps({name: receipt[name] for name in ('publisher_archives', 'matched_packaged_native_files')}))
