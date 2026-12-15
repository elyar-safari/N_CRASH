from ast import literal_eval
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
from hashlib import file_digest, sha256
from importlib.metadata import distributions
import json
import os
from pathlib import Path, PurePosixPath
import re
import shutil
import subprocess
from urllib.parse import quote, urlsplit
from urllib.request import urlopen
from zipfile import ZipFile


root = Path.cwd()
build = root / 'build/v4-closure-candidate-20261203'
paths = ['build/v4-ingress-closeout/official-qt-site', 'build/stabilization/venv-isolated/Lib/site-packages',
         'build/v4-followup/pdf-dependencies']
sites = [root / value for value in paths]
python_runtime = root / 'build/v4-candidate-final-20261202/verified-cpython-3510'
analysis_path = build / 'package-build/N_CRASH_STUDIO_V3/Analysis-00.toc'
analysis = literal_eval(analysis_path.read_text(encoding='utf-8'))
collected_files = {Path(p).resolve() for index in (11, 13, 14, 15, 18, 19) for _, p, _ in analysis[index]
                   if p and Path(p).is_file()}
package_files = {value for value in collected_files if any(value.is_relative_to(site) for site in sites)}
installed = defaultdict(dict)
claimed = set()
generated = set()
for dist in distributions(path=[str(site) for site in sites]):
    for filename in dist.files or ():
        path = dist.locate_file(filename).resolve()
        if path not in package_files:
            continue
        claimed.add(path)
        if path.suffix == '.pyc' or (path.parent.name.endswith('.dist-info') and path.name in {
                'RECORD', 'INSTALLER', 'REQUESTED', 'direct_url.json'}):
            generated.add(path)
            continue
        installed[(dist.metadata['Name'], dist.version)][PurePosixPath(filename).as_posix()] = path

wheels = [Path(line) for line in subprocess.check_output(
    ['rg', '--files', '--no-ignore', 'build', '-g', '*.whl'], text=True).splitlines()]
recovered = build / 'provenance-recovered-wheels'
recovered.mkdir(exist_ok=True)
cache_files = defaultdict(list)
cache_root = Path(os.environ['LOCALAPPDATA']) / 'pip/Cache'
for cached_body in cache_root.rglob('*.body'):
    if cached_body.is_file():
        cache_files[cached_body.stat().st_size].append(cached_body)


def sha(path):
    with path.open('rb') as source:
        return file_digest(source, 'sha256').hexdigest()


def canonical(value):
    return re.sub('[-_.]+', '_', value).casefold()


def wheel_rank(filename):
    return (0 if 'cp311-cp311' in filename else 1 if 'abi3' in filename else 2,
            0 if filename.endswith('-win_amd64.whl') else 1, filename)


def archive_files(wheel, expected):
    matched = {}
    with ZipFile(wheel) as archive:
        files = set(archive.namelist())
        relocated = {}
        for name in files:
            for marker in ('.data/purelib/', '.data/platlib/'):
                if marker in name:
                    relocated[name.split(marker, 1)[1]] = name
        for name, fingerprint in expected.items():
            candidate = name if name in files else relocated.get(name)
            if candidate:
                with archive.open(candidate) as source:
                    if file_digest(source, 'sha256').hexdigest() == fingerprint:
                        matched[name] = fingerprint
    return matched


def review(key, files):
    name, version = key
    metadata_url = f'https://pypi.org/pypi/{quote(name)}/{quote(version)}/json'
    with urlopen(metadata_url, timeout=20) as response:
        all_entries = json.load(response)['urls']
    published = {item['filename'].casefold(): item for item in all_entries
                 if item['packagetype'] == 'bdist_wheel' and (item['filename'].endswith('-win_amd64.whl')
                                                            or item['filename'].endswith('-none-any.whl'))}
    prefix = canonical(name) + '-' + version + '-'
    cached = sorted((path for path in wheels if path.name.casefold().startswith(prefix)
                     and path.name.casefold() in published), key=lambda path: wheel_rank(path.name))
    if not cached:
        compatible = [item for item in published.values() if any(tag in item['filename'] for tag in
                      ('cp311-', 'py3-none-', 'py2.py3-none-', 'cp310-abi3-', 'cp39-abi3-', 'cp37-abi3-'))]
        if not compatible:
            return {'distribution': name, 'version': version, 'status': 'no_compatible_publisher_archive',
                    'collection_inputs': len(files), 'matched_inputs': 0, 'publisher_metadata': metadata_url}
        entry = min(compatible, key=lambda item: wheel_rank(item['filename']))
        address = urlsplit(entry['url'])
        assert (address.scheme, address.hostname) == ('https', 'files.pythonhosted.org')
        wheel = recovered / entry['filename']
        cached_body = next((path for path in cache_files.get(entry['size'], ())
                            if sha(path) == entry['digests']['sha256']), None)
        if cached_body and not wheel.is_file():
            with cached_body.open('rb') as source, wheel.open('xb') as destination:
                shutil.copyfileobj(source, destination)
        elif not wheel.is_file():
            with urlopen(entry['url'], timeout=60) as response, wheel.open('xb') as stream:
                shutil.copyfileobj(response, stream)
        cached = [wheel]

    expected = {key: sha(path) for key, path in files.items()}
    best = {'distribution': name, 'version': version, 'status': 'publisher_archive_unverified',
            'collection_inputs': len(expected), 'matched_inputs': 0, 'publisher_metadata': metadata_url}
    for wheel in cached:
        entry = published[wheel.name.casefold()]
        if wheel.stat().st_size != entry['size'] or sha(wheel) != entry['digests']['sha256']:
            continue
        found = archive_files(wheel, expected)
        if len(found) >= best['matched_inputs']:
            best.update(status='verified' if len(found) == len(expected) else 'partial_resource_match',
                        publisher_archive=entry['url'], wheel_sha256=entry['digests']['sha256'],
                        matched_inputs=len(found), unmatched_inputs=sorted(expected.keys() - found.keys()),
                        matched_contents_sha256=sha256(json.dumps(found, sort_keys=True).encode()).hexdigest())
        if best['status'] == 'verified':
            break
    return best


with ThreadPoolExecutor(max_workers=6) as pool:
    scans = {key: pool.submit(review, key, files) for key, files in sorted(installed.items())}
    reviews = []
    for key, future in scans.items():
        try:
            reviews.append(future.result())
        except (OSError, ValueError, KeyError) as error:
            reviews.append({'distribution': key[0], 'version': key[1], 'status': type(error).__name__,
                            'collection_inputs': len(installed[key]), 'matched_inputs': 0})
missing = sorted(path.relative_to(next(site for site in sites if path.is_relative_to(site))).as_posix()
                 for path in package_files - claimed)
receipt = {'candidate_sha256': '92c1ab557c050eaf4b56fac226dbb6200467e467cc9fb96e8440dbac809140be',
           'scope': 'Publisher archive and exact PyInstaller collection input proof for bundled Python distributions',
           'analysis_toc_sha256': sha(analysis_path), 'distributions': reviews,
           'statuses': Counter(row['status'] for row in reviews), 'package_input_count': len(package_files),
           'installation_generated_metadata_count': len(generated), 'without_distribution_metadata': missing,
           'checked_distribution_files': sum(row['collection_inputs'] for row in reviews),
           'exact_distribution_file_matches': sum(row['matched_inputs'] for row in reviews),
           'cpython_runtime_inputs': sum(path.is_relative_to(python_runtime) for path in collected_files)}
(build / 'publisher-runtime-distributions-retry.json').write_text(json.dumps(receipt, indent=2) + '\n', encoding='utf-8')
print(json.dumps({key: receipt[key] for key in ('statuses', 'checked_distribution_files', 'exact_distribution_file_matches',
                                                'without_distribution_metadata')}, ensure_ascii=False)[:1600])
