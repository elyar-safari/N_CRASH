-- Audited primary SQLite schema. Structural DDL only.
PRAGMA foreign_keys = ON;

CREATE TABLE application_errors(
 id INTEGER PRIMARY KEY, session_id INTEGER REFERENCES capture_sessions(id),
 observed TEXT, detail TEXT
);

CREATE TABLE candidate_features(
 id INTEGER PRIMARY KEY, session_id INTEGER, round_id TEXT, name TEXT,
 available TEXT, value REAL, evidence TEXT,
 FOREIGN KEY(session_id,round_id) REFERENCES rounds(session_id,round_id),
 UNIQUE(session_id,round_id,name,available)
);

CREATE TABLE capture_receipts(
                message_id INTEGER PRIMARY KEY REFERENCES raw_messages(id),
                opcode INTEGER, payload_size INTEGER, retention TEXT NOT NULL, stored_sha256 TEXT
            );

CREATE TABLE capture_sessions(
 id INTEGER PRIMARY KEY, source TEXT NOT NULL, started TEXT NOT NULL, ended TEXT,
 status TEXT NOT NULL
);

CREATE TABLE capture_watermarks(
                session_id INTEGER NOT NULL, connection TEXT NOT NULL, final_sequence INTEGER NOT NULL,
                PRIMARY KEY(session_id,connection),
                FOREIGN KEY(session_id,connection) REFERENCES connections(session_id,id)
            );

CREATE TABLE connections(
 session_id INTEGER REFERENCES capture_sessions(id), id TEXT, target TEXT,
 url TEXT NOT NULL, opened TEXT NOT NULL, closed TEXT, PRIMARY KEY(session_id,id)
);

CREATE TABLE experiment_predictions(
 experiment_id INTEGER REFERENCES experiments(id), ordinal INTEGER,
 actual INTEGER, probability REAL, baseline REAL,
 PRIMARY KEY(experiment_id,ordinal)
);

CREATE TABLE experiments(id INTEGER PRIMARY KEY, created TEXT, config TEXT, results TEXT);

CREATE TABLE frames(
 session_id INTEGER REFERENCES capture_sessions(id), id TEXT, parent TEXT,
 url TEXT, last_seen TEXT, state TEXT, PRIMARY KEY(session_id,id)
);

CREATE TABLE message_arrival(
                message_id INTEGER PRIMARY KEY REFERENCES raw_messages(id),
                clock_id TEXT NOT NULL, monotonic_ns INTEGER NOT NULL,
                browser_monotonic_ns INTEGER, relay_delay_ms INTEGER
            );

CREATE TABLE parsed_events(
 message_id INTEGER REFERENCES raw_messages(id), ordinal INTEGER,
 protocol TEXT, target TEXT, body TEXT, PRIMARY KEY(message_id,ordinal)
);

CREATE TABLE protocol_schemas(
 target TEXT, fields TEXT, first_seen TEXT, last_seen TEXT, count INTEGER,
 PRIMARY KEY(target,fields)
);

CREATE TABLE raw_messages(
 id INTEGER PRIMARY KEY, session_id INTEGER NOT NULL, connection TEXT NOT NULL,
 seq INTEGER NOT NULL, observed TEXT NOT NULL, direction TEXT NOT NULL,
 format TEXT NOT NULL, payload TEXT,
 FOREIGN KEY(session_id,connection) REFERENCES connections(session_id,id),
 UNIQUE(session_id,connection,seq)
);

CREATE TABLE research_runs(
                id TEXT PRIMARY KEY, created TEXT NOT NULL, dataset_hash TEXT NOT NULL,
                cutoff TEXT NOT NULL, model_version TEXT NOT NULL,
                config TEXT NOT NULL, output TEXT NOT NULL, digest TEXT NOT NULL
            );

CREATE TABLE resource_observations(
                    session_id INTEGER REFERENCES capture_sessions(id), kind TEXT,
                    resource_type TEXT, origin TEXT, detail TEXT, first_seen TEXT,
                    last_seen TEXT, count INTEGER,
                    PRIMARY KEY(session_id,kind,resource_type,origin,detail)
                );

CREATE TABLE reveal_checks(
                id INTEGER PRIMARY KEY, checked TEXT NOT NULL, algorithm TEXT NOT NULL,
                expected_digest TEXT NOT NULL, computed_digest TEXT NOT NULL, matched INTEGER NOT NULL
            );

CREATE TABLE reveal_rounds(
                check_id INTEGER PRIMARY KEY REFERENCES reveal_checks(id), session_id INTEGER NOT NULL,
                round_id TEXT NOT NULL, observed_multiplier REAL NOT NULL,
                FOREIGN KEY(session_id,round_id) REFERENCES rounds(session_id,round_id)
            );

CREATE TABLE round_events(
 session_id INTEGER, round_id TEXT, message_id INTEGER REFERENCES raw_messages(id),
 FOREIGN KEY(session_id,round_id) REFERENCES rounds(session_id,round_id),
 PRIMARY KEY(session_id,round_id,message_id)
);

CREATE TABLE round_forecasts(
                    session_id INTEGER REFERENCES capture_sessions(id), round_id TEXT,
                    created TEXT NOT NULL, threshold REAL NOT NULL, probability REAL NOT NULL,
                    method TEXT NOT NULL, trained_rounds INTEGER NOT NULL,
                    start_seen INTEGER NOT NULL DEFAULT 0, started TEXT, actual REAL, estimated_multiplier REAL, baseline_multiplier REAL, multiplier_method TEXT, over_five_probability REAL, over_five_baseline REAL, streak_pattern TEXT, streak_probability_used INTEGER NOT NULL DEFAULT 0, log_chart_pattern TEXT, log_chart_probability_used INTEGER NOT NULL DEFAULT 0, context_probability_model TEXT, feed_context TEXT,
                    PRIMARY KEY(session_id,round_id)
                );

CREATE TABLE round_stages(
                session_id INTEGER NOT NULL REFERENCES capture_sessions(id), round_id TEXT NOT NULL,
                message_id INTEGER NOT NULL REFERENCES raw_messages(id), observed TEXT NOT NULL,
                server_time TEXT, PRIMARY KEY(session_id,round_id)
            );

CREATE TABLE rounds(
 session_id INTEGER REFERENCES capture_sessions(id), round_id TEXT,
 first_seen TEXT NOT NULL, betting_open TEXT, betting_closed TEXT, started TEXT,
 crashed TEXT, settled TEXT, multiplier REAL, evidence TEXT NOT NULL,
 PRIMARY KEY(session_id,round_id)
);

CREATE TABLE verification_results(
 session_id INTEGER, round_id TEXT, checked TEXT, evidence TEXT, result TEXT,
 FOREIGN KEY(session_id,round_id) REFERENCES rounds(session_id,round_id),
 PRIMARY KEY(session_id,round_id,checked)
);

CREATE INDEX parsed_target ON parsed_events(target);

CREATE INDEX raw_observed ON raw_messages(observed);

CREATE INDEX reveal_rounds_by_round ON reveal_rounds(round_id);

CREATE INDEX round_forecasts_by_round ON round_forecasts(round_id);

CREATE INDEX round_stage_by_observed ON round_stages(observed);

CREATE INDEX rounds_by_first_seen ON rounds(first_seen);

CREATE INDEX rounds_by_identifier ON rounds(round_id);

CREATE INDEX rounds_by_session_started ON rounds(session_id,started);

CREATE INDEX rounds_by_started ON rounds(started);

CREATE TRIGGER research_runs_keep_delete BEFORE DELETE ON research_runs
                BEGIN SELECT RAISE(ABORT, 'research results are append-only'); END;

CREATE TRIGGER research_runs_keep_existing BEFORE INSERT ON research_runs
                WHEN EXISTS(SELECT 1 FROM research_runs WHERE id=NEW.id)
                BEGIN SELECT RAISE(ABORT, 'research results are append-only'); END;

CREATE TRIGGER research_runs_keep_update BEFORE UPDATE ON research_runs
                BEGIN SELECT RAISE(ABORT, 'research results are append-only'); END;
PRAGMA user_version = 12;
