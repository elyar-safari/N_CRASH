"""Read-only inventory for the existing capture and research database."""

from contextlib import closing

from .high_threshold import VERSION as HIGH_VERSION
from .point_tolerance import LEGACY_VERSION, VERSION as TOLERANCE_VERSION
from .research import ADAPTIVE_VERSION, CATALOG_VERSION, FORMULA_VERSION
from .research_diagnostics import capture_loss
from .storage import connect

REPLAY_VERSIONS = (CATALOG_VERSION, ADAPTIVE_VERSION, FORMULA_VERSION)
TOLERANCE_VERSIONS = (LEGACY_VERSION, TOLERANCE_VERSION)


def inventory(path):
    with closing(connect(path, read_only=True)) as db:
        db.execute("PRAGMA query_only=ON")
        db.execute("BEGIN")
        rounds = dict(db.execute("""SELECT count(*) AS stored, count(multiplier) AS completed,
            count(CASE WHEN started IS NOT NULL AND multiplier IS NULL THEN 1 END) AS without_result,
            count(CASE WHEN multiplier IS NOT NULL AND (started IS NULL OR crashed IS NULL) THEN 1 END) AS untimed,
            min(started) AS first_start, max(started) AS last_start FROM rounds""").fetchone())
        duplicates = db.execute("""SELECT coalesce(sum(c-1),0) FROM (
            SELECT count(*) AS c FROM rounds JOIN capture_sessions s ON s.id=session_id
            WHERE s.source='live' AND rounds.started IS NOT NULL AND crashed IS NOT NULL AND multiplier IS NOT NULL
            GROUP BY round_id,rounds.started,crashed,multiplier HAVING count(*)>1)""").fetchone()[0]
        conflicts = db.execute("""SELECT count(*) FROM (
            SELECT round_id FROM rounds JOIN capture_sessions s ON s.id=session_id
            WHERE s.source='live' AND rounds.started IS NOT NULL AND crashed IS NOT NULL AND multiplier IS NOT NULL
            GROUP BY round_id HAVING min(rounds.started)<>max(rounds.started) OR min(crashed)<>max(crashed)
                OR min(multiplier)<>max(multiplier))""").fetchone()[0]
        sources = dict(db.execute("SELECT source,count(*) FROM capture_sessions GROUP BY source"))
        evidence = dict(db.execute("SELECT evidence,count(*) FROM rounds GROUP BY evidence"))
        transport = capture_loss(db)
        fields = db.execute("""SELECT count(*) AS pre_start_receipts,
            count(server_time) AS provider_stage_timestamps FROM round_stages""").fetchone()
        features = dict(db.execute("SELECT name,count(*) FROM candidate_features GROUP BY name"))
        versions = (*REPLAY_VERSIONS, HIGH_VERSION, *TOLERANCE_VERSIONS)
        runs = [dict(row) for row in db.execute("""SELECT id,created,model_version FROM research_runs
            WHERE model_version IN (?,?,?,?,?,?) ORDER BY rowid DESC LIMIT 50""", versions)]
        return {"rounds": rounds, "duplicate_observations": duplicates, "conflicting_ids": conflicts,
                "sources": sources, "evidence": evidence, "transport": transport, "stages": dict(fields),
                "feature_observations": features, "runs": runs,
                "messages": db.execute("SELECT count(*) FROM raw_messages").fetchone()[0],
                "latest_message": db.execute("SELECT max(observed) FROM raw_messages").fetchone()[0],
                "bytes": db.execute("PRAGMA page_count").fetchone()[0] * db.execute("PRAGMA page_size").fetchone()[0],
                "schema_version": db.execute("PRAGMA user_version").fetchone()[0],
                "journal_mode": db.execute("PRAGMA journal_mode").fetchone()[0]}
