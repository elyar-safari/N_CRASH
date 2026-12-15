from collections import Counter, defaultdict
from contextlib import closing
from hashlib import file_digest
import json
from pathlib import Path
import sqlite3
import sys

from threadpoolctl import threadpool_limits

from n_crash.adaptive_time import TIME_LIBRARY
from n_crash.formula_lab import Configuration, run_formula_lab
from n_crash.formula_library import LIBRARY
from n_crash.formula_registry import registry_archive_evidence, registry_records
from n_crash.model_provenance import software_identity
from n_crash.registry_eval import capability
from n_crash.research import run_research, save_run


def sha(path):
    with path.open('rb') as stream:
        return file_digest(stream, 'sha256').hexdigest()


def clone(source, target):
    with closing(sqlite3.connect(source.resolve().as_uri() + '?mode=ro', uri=True)) as frozen, \
            closing(sqlite3.connect(target)) as copy:
        frozen.backup(copy)


target = Path(sys.argv[1])
target.mkdir(parents=True, exist_ok=False)
capture = Path('build/v4-closeout-20261202/clock-catalog/capture.sqlite3')
registry = Path('build/v4-closeout-acceptance-20261202/policy-catalog/immutable-catalog-sweep.sqlite3')
with closing(sqlite3.connect(capture.resolve().as_uri() + '?mode=ro', uri=True)) as frozen:
    history_counts = dict(frozen.execute("SELECT round_id, multiplier FROM rounds WHERE multiplier IS NOT NULL"))
immutable = {path: sha(path) for path in (capture, registry)}
fixture = target / 'capture.sqlite3'
clone(capture, fixture)
by_key = {entry['key']: entry for entry in registry_records(registry)}
with threadpool_limits(limits=2):
    point = run_formula_lab(fixture, Configuration(engine='Native', candidates=30, finalists=3, adaptive=True,
                            methods=tuple(model.name for model in (*LIBRARY, *TIME_LIBRARY))), development_only=True)
    threshold = run_research(fixture, 2.2, optional=True, sequence_device='cpu', development_only=True)
assert point['status'] == 'completed' and threshold['status'] == 'completed'
model_links = registry_archive_evidence(fixture, point['id'])['links']
probability_links = registry_archive_evidence(fixture, threshold['id'])['links']
point_links = {row['key']: row for row in model_links if row.get('identity') == 'exact'}
probability_links = {row['key']: row for row in probability_links}
deliberate_legacy = dict(point['candidates'][0])
deliberate_legacy.pop('formula_version', None)
deliberate_legacy.pop('parameter_sha256', None)
prior = save_run(fixture, {'status': 'completed', 'dataset': point['dataset'], 'candidates': [deliberate_legacy]},
                 {'scope': 'synthetic legacy missing definition version and fit digest'}, point['version'])
legacy = registry_archive_evidence(fixture, prior['id'])['links']
assert legacy and legacy[0]['identity'] == 'unverified_legacy_or_version'

results = []
families = defaultdict(Counter)
for key, definition in by_key.items():
    group = capability(definition)
    reason = None
    proof = None
    if group == 'point':
        proof = point_links.get(key)
        state = proof.get('fitted_state', 'missing') if proof else 'unavailable_on_fixture'
    elif group == 'probability':
        proof = probability_links.get(key)
        if proof:
            proof = registry_archive_evidence(fixture, threshold['id'], selected_key=key)['links']
            proof = next(row for row in proof if row['key'] == key)
        state = proof.get('fitted_state', 'missing') if proof else 'unavailable_on_fixture'
        if not proof:
            reason = threshold.get('unavailable', {}).get(definition['name'])
    elif group == 'authored':
        state = 'fixed_expression_version'
        reason = 'Versioned authored expression and coefficients. No trained state is required for this entry.'
    else:
        state = 'archive_only_or_external_input'
        reason = definition.get('availability') or definition.get('implementation_provenance')
    family = definition['family']
    families[family][state] += 1
    item = {'key': key, 'name': definition['name'], 'definition_version': definition['version'], 'family': family,
            'evaluation_group': group, 'reconstruction_state': state, 'classification_reason': reason}
    if proof:
        item.update(fit_digest=proof.get('parameter_sha256'), identity=proof.get('identity'),
                    holdout_replay=proof.get('holdout_replay'), development_verdict=proof.get('development_verdict'))
    results.append(item)

assert len(results) == len(by_key) == 181
assert sum(row['evaluation_group'] is not None for row in results) == 66
assert any(row['reconstruction_state'] == 'reconstruction_verified' for row in results)
assert all(sha(path) == digest for path, digest in immutable.items())
with closing(sqlite3.connect(fixture.resolve().as_uri() + '?mode=ro', uri=True)) as db:
    assert dict(db.execute("SELECT round_id, multiplier FROM rounds WHERE multiplier IS NOT NULL")) == history_counts
    assert db.execute('PRAGMA integrity_check').fetchall() == [('ok',)]
    assert db.execute('PRAGMA foreign_key_check').fetchall() == []

archive = {'scope': 'All registry families and exact fitted archive states on an immutable 480-round disposable dataset',
           'build': software_identity(), 'source_fixtures_unchanged': True, 'capture_rows_preserved': True,
           'original_rounds': len(history_counts), 'same_dataset': point['dataset']['sha256'] == threshold['dataset']['sha256'],
           'point_archive': point['id'], 'threshold_archive': threshold['id'], 'missing_metadata_probe': legacy,
           'family_states': families, 'definitions': results}
assert archive['same_dataset']
(target / 'receipt.json').write_text(json.dumps(archive, indent=2) + '\n', encoding='utf-8')
print(json.dumps(families, indent=2))
