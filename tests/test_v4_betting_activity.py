from contextlib import closing
from dataclasses import replace
from hashlib import file_digest
import json
from threading import Event

import pytest

from n_crash.betting_activity import activity_report
from n_crash.betting_features import LEGACY_VERSION, Snapshot, qualified_rows
from n_crash.datasets import DEVELOPMENT_END
from n_crash.research_control import ResearchCancelled
from n_crash.storage import connect, initialize, save_message
from n_crash.tab_capture import protocol_summary


def time(second):
    return f"2026-11-27T20:59:{second:02}.000000+00:00"


def invocation(target, fields):
    return json.dumps({"type": 1, "target": target, "arguments": [fields]})


@pytest.fixture
def capture(tmp_path):
    path = tmp_path / "capture.sqlite3"
    initialize(path)
    with closing(connect(path)) as db, db:
        db.execute("INSERT INTO capture_sessions VALUES (1,'live',?,NULL,'fixture')", (time(0),))
        for key in ('sample', 'isolated'):
            db.execute("INSERT INTO connections VALUES (1,?,NULL,'http://127.0.0.1/',?,NULL)", (key, time(0)))

        def put(seq, when, payload, key="sample", direction="incoming"):
            return save_message(db, 1, key, seq, when, direction, payload)

        stage = invocation("OnStage", {"l": 31, "ts": 1795813141000})
        pair = invocation("OnBets", {"n": 4, "bid": 80})
        put(1, time(1), stage + "\x1e" + pair + "\x1e")
        put(2, time(2), pair)
        assert put(2, time(3), pair) is None
        put(3, time(3), invocation("OnBets", {"n": 0, "bid": 0, "q": [{"private": "synthetic-secret"}]}))
        put(4, time(4), invocation("OnBets", {"n": "invalid"}))
        put(5, time(5), invocation("OnBets", {"n": 7, "bid": 140}))
        put(6, time(6), invocation("OnProfits", {}))
        put(7, time(7), invocation("OnTops", {}))
        put(8, time(8), pair, direction="outgoing")
        put(9, DEVELOPMENT_END, pair)
        put(10, "2026-11-28T00:00:00.000000+03:00", pair)
        put(1, time(8), pair, key="isolated")
        put(2, time(10), invocation("OnStage", {"l": 42, "ts": 1795813150000}), key="isolated")
        put(3, time(9), pair, key="isolated")
        damaged = put(4, time(11), pair, key="isolated")
        db.execute("UPDATE parsed_events SET body='malformed-private' WHERE message_id=?", (damaged,))
    return path


def test_report_protects_source_and_cutoff_and_preserves_receipt_lineage(capture):
    def digest():
        with capture.open("rb") as source:
            return file_digest(source, "sha256").hexdigest()

    before = digest()
    report = activity_report(capture, DEVELOPMENT_END)
    assert report == activity_report(capture, DEVELOPMENT_END)
    assert digest() == before
    assert report["target_counts"] == dict(OnBets=8, OnProfits=1, OnTops=1, OnStage=2, OnStart=0, OnCrash=0, OnRegistration=0)
    assert report["on_bets_field_presence"]["q"] == 1
    assert report["quality"]["numeric_pair"] == 6
    assert report["quality"]["malformed_body"] == 1
    assert report["quality"]["zero_n"] == report["quality"]["zero_bid"] == 1
    assert report["quality"]["recorded_transport_receipt"] == 8
    assert report["qualified_betting_feature_rows"] == 0
    assert report["daily"][0]["date"] == "2026-11-27" and report["hourly"][0]["hour"] == 23
    assert report["preceding_phase_counts"] == {"unknown": 2, "stage": 6}
    assert report["within_phase_pair_changes"]["stage"] == {"adjacent_pairs": 2, "equal_numeric_pairs": 1,
                                                              "n_decreased": 1, "bid_decreased": 1}
    by_receipt = {row["receipt"]: row for row in report["evidence_sample"]}
    assert by_receipt[time(1)]["ordinal"] == 1 and by_receipt[time(1)]["phase_receipt"] == [1, 0]
    assert by_receipt[time(9)]["preceding_phase"] == "unknown"
    for entry in report["signal_distributions"].values():
        assert sum(part["count"] for part in entry["bins"]) + entry["below_bins"] + entry["above_bins"] == 6
    exported = json.dumps(report)
    assert "synthetic-secret" not in exported and "malformed-private" not in exported


def test_protocol_allowlist_and_empty_and_sealed_paths(capture):
    payload = [{"target": "OnBets", "l": 5, "q": [{"secret": 1}], "n": 2, "bid": 80, "ts": 123, "currency": "USD"}]
    projected = protocol_summary(payload)
    assert json.loads(projected.rstrip("\x1e"))["arguments"] == [{"n": 2, "bid": 80}]
    assert activity_report(capture, time(0))["signal_distributions"] == {"n": {"count": 0, "bins": []},
                                                                         "bid": {"count": 0, "bins": []}}
    with pytest.raises(ValueError, match="preregistered"):
        activity_report(capture, "2026-11-28T00:00:01+03:00")
    cancel = Event()
    cancel.set()
    with pytest.raises(ResearchCancelled):
        activity_report(capture, cancel=cancel)


def test_snapshot_math_uses_one_latest_complete_pre_start_snapshot_and_only_prior_history():
    one = Snapshot((1, 'one'), 'verified-1', 'fixture-contract', '1', 'USD cents', time(1), time(2), 4, 10, (1, 2, 3, 4))
    old = replace(one, evidence='old', provider_time=time(0), receipt_time=time(5), count=2, total=3, stakes=(1, 2))
    late = replace(one, evidence='late', provider_time=time(3), receipt_time=time(10), count=99, stakes=None)
    two = replace(one, round_key=(1, 'two'), evidence='verified-2', provider_time=time(11), receipt_time=time(12),
                  count=0, total=0, stakes=())
    three = replace(two, round_key=(1, 'three'), evidence='verified-3', provider_time=time(21), receipt_time=time(22),
                    count=1, total=12, stakes=None)
    separate = replace(three, round_key=(1, 'separate'), evidence='different-unit', unit='TRY kuruş')
    invalid = replace(three, round_key=(1, 'invalid'), evidence='mismatched-sum', stakes=(10,))
    sealed = replace(three, round_key=(1, 'sealed'), evidence='sealed')
    starts = {one.round_key: time(10), two.round_key: time(20), three.round_key: time(30),
              separate.round_key: time(30), invalid.round_key: time(30), sealed.round_key: DEVELOPMENT_END}
    inputs = [one, old, one, late, two, three, separate, invalid, sealed]
    results = qualified_rows(inputs, starts)
    assert results == qualified_rows(reversed(inputs), starts)
    by_key = {row['round_key'][1]: row for row in results}
    assert set(by_key) == {'one', 'two', 'three', 'separate'}
    features = by_key['one']['features']
    assert features['average_bet_amount'] == features['median'] == 2.5
    assert features['minimum'] == 1 and features['maximum'] == 4
    assert features['variance'] == 1.25 and features['standard_deviation'] == pytest.approx(1.25**.5)
    assert features['skewness'] == pytest.approx(0) and features['excess_kurtosis'] == pytest.approx(-1.36)
    assert features['stake_share_hhi'] == pytest.approx(.30)
    assert by_key['two']['features']['average_bet_amount'] is None and not by_key['two']['features']['distribution_missing']
    assert by_key['three']['trailing_evidence'] == ['verified-1', 'verified-2']
    assert by_key['three']['features']['bet_count_relative_change'] is None and by_key['three']['features']['distribution_missing']
    assert by_key['three']['features']['total_bet_amount_activity_z_score'] == pytest.approx(1.4)
    assert by_key['three']['features']['total_bet_amount_istanbul_hour_centered'] == 7
    assert by_key['separate']['trailing_evidence'] == []
    tampered = replace(one, count=1, stakes=(10,))
    assert qualified_rows([one, tampered], starts) == []
    assert qualified_rows([one, replace(tampered, evidence='contradictory')], starts) == []


def test_version_two_statistics_and_legacy_snapshot_replay():
    first = Snapshot((1, 'one'), 'one', 'contract', '1', 'USD cents', time(1), time(2), 4, 10, (1, 2, 3, 4))
    second = replace(first, round_key=(1, 'two'), evidence='two', provider_time=time(11), receipt_time=time(12),
                     stakes=(2, 4, 6, 8), total=20, participant_count=3)
    starts = {first.round_key: time(10), second.round_key: time(20)}
    old, = qualified_rows([first], starts, version=LEGACY_VERSION)
    assert "stake_gini" not in old['features'] and old['feature_version'] == LEGACY_VERSION
    result = qualified_rows([first, second], starts)[1]['features']
    assert result['participant_count'] == 3 and result['average_bet_amount_change'] == 2.5
    assert (result['stake_q25'], result['stake_q75'], result['stake_iqr']) == (3.5, 6.5, 3)
    assert result['stake_gini'] == .25 and result['stake_frequency_entropy_bits'] == 2
    assert result['total_bet_amount_istanbul_minute_centered'] == 10
    impossible = replace(second, participant_count=5)
    assert len(qualified_rows([first, impossible], starts)) == 1
