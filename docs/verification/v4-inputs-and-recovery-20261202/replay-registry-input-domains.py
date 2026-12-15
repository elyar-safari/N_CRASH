from collections import Counter
from datetime import datetime, timezone
import json
from pathlib import Path

import numpy as np

from n_crash.adaptive_time import TIME_LIBRARY
from n_crash.formula_catalog import QUICK_KEYS
from n_crash.formula_library import COLUMNS, LIBRARY, WINDOW, write_library_features
from n_crash.formula_registry import definitions, registry_record
from n_crash.model_provenance import software_identity
from n_crash.registry_eval import Configuration, capability
from n_crash.research_data import FEATURES, Round, microseconds, write_features
from n_crash.research_models import probability_logit
from n_crash.sequence_models import SETTINGS, sequence_starts


guide = Path('docs/FORMULA_REGISTRY_USER_GUIDE.md').read_text(encoding='utf-8')
point_labels = {
    'direct': 'Statistical desktop baselines and direct moving summaries',
    'robust-rolling': 'Robust rolling, damped trend and streak-conditioned median',
    'streak-median': 'Robust rolling, damped trend and streak-conditioned median',
    'arima': 'ARIMA and SARIMA',
    **dict.fromkeys(('markov', 'hmm', 'distribution', 'likelihood'), 'Point distributions and state models'),
    **dict.fromkeys(('linear', 'polynomial', 'exponential', 'power', 'quantile', 'ar', 'bayes', 'huber'),
                    'Regression, Fourier and Haar point fits'),
    **dict.fromkeys(('calendar-polynomial', 'adaptive-linear', 'splines', 'gaussian-process', 'adaptive-bayes', 'recent-fit'),
                    'Calendar polynomial, harmonic, interaction, spline, Gaussian process, Bayesian and time-varying fits'),
    **dict.fromkeys(('kalman', 'switching'), 'Local-level and Markov switching'),
}
models = {f'model:{row.name}': row for row in (*LIBRARY, *TIME_LIBRARY)}
output = []
for key, definition in definitions().items():
    record = registry_record(definition)
    category = capability(record)
    if category is None:
        continue
    if key in QUICK_KEYS:
        section = 'Statistical desktop baselines and direct moving summaries'
    elif category == 'point':
        model = models[key]
        section = point_labels[model.kind]
        assert tuple(record['input_definitions'][i]['name'] for i in range(len(model.features))) == model.features
    elif record['implementation'] == 'n_crash.sequence_models:sequence_predictions':
        section = 'Threshold HMM and neural sequence methods'
    else:
        section = 'Threshold frequency, random reference, classifiers and mixtures'
    assert f'| {section} |' in guide
    assert all(field['type'] and field['unit'] for field in record['input_definitions']), key
    output.append({'key': key, 'name': record['name'], 'version': str(record['version']),
                   'scope': category, 'guide_group': section, 'inputs': record['input_definitions'],
                   'parameters': record.get('parameter_settings', ()),
                   'policy': record.get('missing_data_policy'), 'observations': record.get('observation_requirements')})

assert Counter(row['scope'] for row in output) == {'point': 46, 'probability': 19}
reference = json.loads(Path('docs/verification/v4-inputs-and-recovery-20261202/registry-policy-census.json').read_bytes())
scored = {row['key']: row for row in reference['formulas'] if row['scored_rounds'] and not row['key'].startswith('user:')}
assert {row['key'] for row in output} == scored.keys()
assert all(row['version'] == str(scored[row['key']]['formula_version']) for row in output)

start = microseconds(datetime(2026, 1, 1, tzinfo=timezone.utc).isoformat())
values = [1., 1.5, 2., 5., 7., 10.]
released = [Round(str(index), start - (8-index) * 1_000_000, start - (8-index) * 1_000_000,
                  start - (8-index) * 1_000_000, value, 8) for index, value in enumerate(values)]
basic = np.full(len(FEATURES), np.nan)
write_features(basic, start, released, threshold=5.)
observed = dict(zip(FEATURES, basic.tolist(), strict=True))
assert observed['rate_5x'] == 2/6 and observed['entropy_8'] == 1.0
assert observed['recent_count'] == 6 and observed['gap_seconds'] == 3.
assert observed['lag_1'] == np.log(10) and abs(observed['hour_sin']) <= 1
library = np.full(len(COLUMNS), np.nan)
library[:len(FEATURES)] = basic
history = np.full(WINDOW, np.nan)
write_library_features(library, history, values, threshold=5.)
assert history[-6] == 0.
prepared = dict(zip(COLUMNS, library.tolist(), strict=True))
assert prepared['harmonic_8'] == len(values) / np.sum(1 / np.array(values))
assert np.isfinite(prepared['haar_detail_4']) and np.isnan(prepared['haar_detail_8'])

assert np.isfinite(probability_logit(np.array([0., 1.]))).all()
events = [Round('a', start, start, start, 1., 1),
          Round('b', start + SETTINGS['max_gap_us'], start + SETTINGS['max_gap_us'], start + SETTINGS['max_gap_us'], 2., 1),
          Round('c', start + 2*SETTINGS['max_gap_us']+1, start + 2*SETTINGS['max_gap_us']+1,
                start + 2*SETTINGS['max_gap_us']+1, 3., 1),
          Round('d', start + 2*SETTINGS['max_gap_us']+2, start + 2*SETTINGS['max_gap_us']+2,
                start + 2*SETTINGS['max_gap_us']+2, 4., 2)]
assert sequence_starts(events).tolist() == [0, 0, 2, 3]
selection = ((output[0]['key'], output[0]['version']),)
Configuration(selection, threshold=1000.).validate()
try:
    Configuration(selection, threshold=1.).validate()
except ValueError:
    pass
else:
    raise AssertionError('The lower threshold endpoint must be exclusive.')

receipt = {'scope': 'All reproducible built-in registry definitions and their documented input domains',
           'build': software_identity(), 'definitions': output, 'built_in_count': len(output),
           'guide_group_counts': Counter(row['guide_group'] for row in output),
           'same_versions_scored_on_prior_immutable_fixture': True,
           'boundary_checks': {'minimum_multiplier_log': history[-6], 'threshold_entropy': observed['entropy_8'],
                               'strict_rate_5x': observed['rate_5x'], 'clipped_logit_at_zero_and_one': True,
                               'threshold_lower_excluded_and_upper_included': True, 'sequence_resets': True}}
path = Path('build/v4-closure-candidate-20261203/registry-input-domain-census.json')
path.write_text(json.dumps(receipt, indent=2) + '\n', encoding='utf-8')
print(json.dumps({'built_in_count': len(output), 'guide_group_counts': receipt['guide_group_counts']}))
