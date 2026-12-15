"""Derive a replayable snapshot from the game feed at OnStage."""

import json
import math
from dataclasses import dataclass
from datetime import datetime

from .feed_rounds import round_id, server_time


PHASE_EVENTS = ("OnStage", "OnStart", "OnCrash", "OnBets", "OnCashouts", "OnProfits")
SIGNAL_NAMES = {
    "stage_delay": "Stage delivery delay",
    "crash_to_stage": "Time from crash to stage",
    "round_id_gap": "Round ID gap",
    "previous_duration": "Feed round duration",
    "previous_n": "Prior OnBets n",
    "previous_bid": "Prior OnBets bid",
    "previous_bid_per_n": "Prior OnBets bid per n",
    "previous_bet_updates": "Prior OnBets updates",
    "previous_cashout_updates": "Prior cashout updates",
    "previous_profit_updates": "Prior profit updates",
}


@dataclass
class RoundActivity:
    identifier: int
    started: int | None = None
    n: float | None = None
    bid: float | None = None
    bet_updates: int = 0
    cashout_updates: int = 0
    profit_updates: int = 0


def log_bucket(value):
    return min(20, int(math.log2(1 + value)))


def timing_bucket(milliseconds, unit, limit):
    return int(milliseconds // unit) if 0 <= milliseconds <= limit else None


class FeedFeatures:
    def __init__(self):
        self.active = None
        self.completed = None

    def observe(self, name, observed, fields):
        identifier = round_id(fields.get("l"))
        timestamp = fields.get("ts")
        if not server_time(timestamp):
            timestamp = None
        if name == "OnStage" and identifier:
            features = self.snapshot(identifier, timestamp, observed)
            if self.active is None or self.active.identifier < identifier:
                self.active = RoundActivity(identifier)
            return features
        if name == "OnCrash" and identifier:
            previous = self.active if self.active and self.active.identifier == identifier else None
            if self.completed is None or identifier > self.completed[0]:
                self.completed = identifier, timestamp, previous
            if self.active and self.active.identifier <= identifier:
                self.active = None
        active = self.active
        if active is None:
            return None
        if name == "OnStart" and identifier == active.identifier:
            active.started = timestamp
        elif name == "OnBets" and active.started is None:
            valid = False
            for key in ("n", "bid"):
                value = fields.get(key)
                if type(value) in (int, float) and 0 <= value <= 1e15:
                    setattr(active, key, value)
                    valid = True
            if valid:
                active.bet_updates += 1
        elif active.started is not None:
            if name == "OnCashouts":
                active.cashout_updates += 1
            elif name == "OnProfits":
                active.profit_updates += 1
        return None

    def snapshot(self, identifier, timestamp, observed):
        features = {}
        if timestamp is not None:
            delay = datetime.fromisoformat(observed).timestamp() * 1000 - timestamp
            features["stage_delay"] = timing_bucket(delay, 250, 5000)
        if self.completed and timestamp is not None:
            previous_id, crash, activity = self.completed
            if previous_id < identifier and crash is not None and 0 <= timestamp - crash <= 60_000:
                features["crash_to_stage"] = timing_bucket(timestamp - crash, 250, 60_000)
                features["round_id_gap"] = log_bucket(identifier - previous_id)
                if activity and activity.started is not None and activity.started <= crash:
                    features["previous_duration"] = log_bucket((crash - activity.started) / 1000)
                    for key in ("n", "bid"):
                        amount = getattr(activity, key)
                        if amount is not None:
                            features[f"previous_{key}"] = log_bucket(amount)
                    if activity.n is not None and activity.n >= 1 and activity.bid is not None:
                        features["previous_bid_per_n"] = log_bucket(activity.bid / activity.n)
                    features["previous_bet_updates"] = log_bucket(activity.bet_updates)
                    features["previous_cashout_updates"] = log_bucket(activity.cashout_updates)
                    features["previous_profit_updates"] = log_bucket(activity.profit_updates)
        return {key: value for key, value in features.items() if value is not None}


def backfill_feed_features(db):
    forecasts = {
        (row["session_id"], row["round_id"]): row["created"]
        for row in db.execute(
            "SELECT session_id,round_id,created FROM round_forecasts WHERE created<started AND actual IS NOT NULL"
        )
    }
    if not forecasts:
        return
    trackers = {}
    updates = []
    placeholders = ",".join("?" for _ in PHASE_EVENTS)
    for row in db.execute(
        f"""SELECT m.session_id,m.connection,m.observed,p.target,p.body FROM raw_messages m
            JOIN parsed_events p ON m.id=p.message_id
            WHERE m.direction='incoming' AND p.target IN ({placeholders})
              AND m.session_id IN (SELECT DISTINCT session_id FROM round_forecasts)
            ORDER BY m.id,p.ordinal""", PHASE_EVENTS,
    ):
        try:
            payload = json.loads(row["body"])
        except (ValueError, TypeError):
            continue
        arguments = payload.get("arguments") if isinstance(payload, dict) else None
        fields = arguments[0] if isinstance(arguments, list) and arguments and isinstance(arguments[0], dict) else {}
        tracker_key = row["session_id"], row["connection"]
        if tracker_key not in trackers:
            trackers[tracker_key] = FeedFeatures()
        features = trackers[tracker_key].observe(row["target"], row["observed"], fields)
        if features:
            key = row["session_id"], f'feed-{fields["l"]}'
            if key in forecasts and row["observed"] <= forecasts[key]:
                updates.append((json.dumps(features), *key))
                del forecasts[key]
    db.executemany("UPDATE round_forecasts SET feed_context=? WHERE session_id=? AND round_id=?", updates)
