from ast import literal_eval
from collections import Counter
from hashlib import sha256
import json
from pathlib import Path


root = Path.cwd()
base = root / 'build/v4-closure-candidate-20261203'
native = json.loads((base / 'native-signature-inventory.json').read_bytes())
runtime = json.loads((base / 'cpython-collection-inputs.json').read_bytes())
publisher = json.loads((base / 'publisher-runtime-distributions-retry.json').read_bytes())
source = json.loads((base / 'package-source.json').read_bytes())
assert native['candidate_sha256'] == runtime['candidate_sha256'] == publisher['candidate_sha256'] == source['executable_sha256']

sites = [root / name for name in ('build/v4-ingress-closeout/official-qt-site',
                                'build/stabilization/venv-isolated/Lib/site-packages',
                                'build/v4-followup/pdf-dependencies')]
python = root / 'build/v4-candidate-final-20261202/verified-cpython-3510'
analysis_file = base / 'package-build/N_CRASH_STUDIO_V3/Analysis-00.toc'
assert sha256(analysis_file.read_bytes()).hexdigest() == publisher['analysis_toc_sha256']
analysis = literal_eval(analysis_file.read_text(encoding='utf-8'))
paths = {Path(path).resolve() for index in (11, 13, 14, 15, 18, 19) for _, path, _ in analysis[index]
         if path and Path(path).is_file()}
compiled = {path for path in paths if path.is_relative_to(root / 'n_crash') or path == root / 'main.py'}
from_wheels = {path for path in paths if any(path.is_relative_to(site) for site in sites)}
from_python = {path for path in paths if path.is_relative_to(python)}
generated = {base / 'package-build/N_CRASH_STUDIO_V3' / name
             for name in ('base_library.zip', 'build-identity.json', 'qt.conf')}
from_windows = paths - compiled - from_wheels - from_python - generated
assert len(compiled) == Counter(row['status'] for row in source['modules'].values())['match'] == 126
assert len(paths) == sum(map(len, (compiled, from_wheels, from_python, generated, from_windows))) == 12624
assert len(from_wheels) == publisher['package_input_count'] == 11962
assert publisher['statuses'] == {'verified': 67} and not publisher['without_distribution_metadata']
assert publisher['checked_distribution_files'] == publisher['exact_distribution_file_matches'] == 11883
assert len(from_python) == runtime['runtime_inputs'] == 489 and not runtime['unmatched_publisher_inputs']
assert runtime['runtime_inputs'] == runtime['exact_distributor_archive_matches'] + len(runtime['collection_overrides_from_verified_openssl_build'])
assert generated <= paths

signatures = {Path(row['path']).name.casefold(): row for row in native['files']}
for path in from_windows:
    record = signatures[path.name.casefold()]
    assert record['signature'] == 'Valid' and record['signer'].startswith('CN=Microsoft')
    assert sha256(path.read_bytes()).hexdigest() == record['sha256']
assert len(from_windows) == 44

receipt = {'windows_executable_sha256': source['executable_sha256'], 'analysis_toc_sha256': publisher['analysis_toc_sha256'],
           'total_collection_inputs': len(paths), 'matching_project_source_modules': len(compiled),
           'distribution_inputs': len(from_wheels), 'verified_publisher_wheel_archives': len(publisher['distributions']),
           'installation_generated_metadata': publisher['installation_generated_metadata_count'],
           'unique_publisher_payload_inputs': len(from_wheels) - publisher['installation_generated_metadata_count'],
           'verified_wheel_memberships': publisher['exact_distribution_file_matches'],
           'cpython_distributor_inputs': runtime['exact_distributor_archive_matches'],
           'publisher_source_built_openssl_inputs': len(runtime['collection_overrides_from_verified_openssl_build']),
           'signed_microsoft_external_inputs': len(from_windows), 'generated_package_files': sorted(path.name for path in generated),
           'unattributed_runtime_dependency_inputs': 0, 'scope': 'Original publisher or signed Windows provenance of frozen runtime inputs'}
(base / 'complete-runtime-provenance.json').write_text(json.dumps(receipt, indent=2) + '\n', encoding='utf-8')
print(json.dumps(receipt))
