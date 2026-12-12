"""SQLite WAL hash-chained event store and canonical JSON-LD dossier exporter."""

from __future__ import annotations

import hashlib
import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _canonical(obj: Any) -> str:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=True)


class MissionStore:
    """Append-only SQLite WAL mission log with SHA-256 hash chaining."""

    def __init__(self, db_path: str | Path = ":memory:") -> None:
        self.db_path = str(db_path)
        if self.db_path != ":memory:":
            Path(self.db_path).parent.mkdir(parents=True, exist_ok=True)
        self._conn = sqlite3.connect(self.db_path)
        self._conn.row_factory = sqlite3.Row
        self._init_schema()

    def _init_schema(self) -> None:
        cur = self._conn.cursor()
        if self.db_path != ":memory:":
            cur.execute("PRAGMA journal_mode=WAL;")
        cur.execute("PRAGMA foreign_keys=ON;")
        cur.executescript(
            """
            CREATE TABLE IF NOT EXISTS missions (
                mission_id TEXT PRIMARY KEY,
                title TEXT NOT NULL,
                plan_digest TEXT NOT NULL,
                spec_json TEXT NOT NULL,
                created_at TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS events (
                seq INTEGER PRIMARY KEY AUTOINCREMENT,
                mission_id TEXT NOT NULL,
                event_type TEXT NOT NULL,
                step_id TEXT NOT NULL,
                payload_json TEXT NOT NULL,
                prev_hash TEXT NOT NULL,
                event_hash TEXT NOT NULL,
                created_at TEXT NOT NULL,
                FOREIGN KEY(mission_id) REFERENCES missions(mission_id)
            );
            CREATE TABLE IF NOT EXISTS approvals (
                intent_id TEXT PRIMARY KEY,
                mission_id TEXT NOT NULL,
                digest TEXT NOT NULL,
                approved_by TEXT NOT NULL,
                intent_json TEXT NOT NULL,
                created_at TEXT NOT NULL,
                FOREIGN KEY(mission_id) REFERENCES missions(mission_id)
            );
            """
        )
        self._conn.commit()

    def close(self) -> None:
        self._conn.close()

    def save_mission(self, mission_id: str, title: str, plan_digest: str, spec_dict: dict[str, Any]) -> None:
        self._conn.execute(
            """
            INSERT OR REPLACE INTO missions(mission_id, title, plan_digest, spec_json, created_at)
            VALUES (?, ?, ?, ?, ?)
            """,
            (mission_id, title, plan_digest, _canonical(spec_dict), _now_iso()),
        )
        self._conn.commit()

    def get_mission(self, mission_id: str) -> dict[str, Any] | None:
        row = self._conn.execute(
            "SELECT mission_id, title, plan_digest, spec_json, created_at FROM missions WHERE mission_id = ?",
            (mission_id,),
        ).fetchone()
        if row is None:
            return None
        return {
            "mission_id": row["mission_id"],
            "title": row["title"],
            "plan_digest": row["plan_digest"],
            "spec": json.loads(row["spec_json"]),
            "created_at": row["created_at"],
        }

    def list_missions(self) -> list[dict[str, Any]]:
        rows = self._conn.execute(
            "SELECT mission_id, title, plan_digest, created_at FROM missions ORDER BY created_at DESC"
        ).fetchall()
        return [dict(r) for r in rows]

    def append_event(
        self,
        mission_id: str,
        event_type: str,
        step_id: str,
        payload: dict[str, Any],
    ) -> str:
        last = self._conn.execute(
            "SELECT event_hash FROM events WHERE mission_id = ? ORDER BY seq DESC LIMIT 1",
            (mission_id,),
        ).fetchone()
        prev_hash = last["event_hash"] if last is not None else "GENESIS"
        payload_json = _canonical(payload)
        raw = f"{prev_hash}|{mission_id}|{event_type}|{step_id}|{payload_json}"
        event_hash = hashlib.sha256(raw.encode("utf-8")).hexdigest()
        self._conn.execute(
            """
            INSERT INTO events(mission_id, event_type, step_id, payload_json, prev_hash, event_hash, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (mission_id, event_type, step_id, payload_json, prev_hash, event_hash, _now_iso()),
        )
        self._conn.commit()
        return event_hash

    def get_events(self, mission_id: str) -> list[dict[str, Any]]:
        rows = self._conn.execute(
            """
            SELECT seq, mission_id, event_type, step_id, payload_json, prev_hash, event_hash, created_at
            FROM events WHERE mission_id = ? ORDER BY seq ASC
            """,
            (mission_id,),
        ).fetchall()
        out = []
        for r in rows:
            out.append(
                {
                    "seq": r["seq"],
                    "mission_id": r["mission_id"],
                    "event_type": r["event_type"],
                    "step_id": r["step_id"],
                    "payload": json.loads(r["payload_json"]),
                    "prev_hash": r["prev_hash"],
                    "event_hash": r["event_hash"],
                    "created_at": r["created_at"],
                }
            )
        return out

    def save_approval(
        self,
        intent_id: str,
        mission_id: str,
        digest: str,
        approved_by: str,
        intent_dict: dict[str, Any],
    ) -> None:
        self._conn.execute(
            """
            INSERT OR REPLACE INTO approvals(intent_id, mission_id, digest, approved_by, intent_json, created_at)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (intent_id, mission_id, digest, approved_by, _canonical(intent_dict), _now_iso()),
        )
        self._conn.commit()

    def verify_chain(self, mission_id: str) -> tuple[bool, int, str]:
        events = self.get_events(mission_id)
        expected_prev = "GENESIS"
        for ev in events:
            if ev["prev_hash"] != expected_prev:
                return (
                    False,
                    len(events),
                    f"Chain break at seq {ev['seq']}: expected prev_hash {expected_prev}, got {ev['prev_hash']}.",
                )
            raw = f"{ev['prev_hash']}|{mission_id}|{ev['event_type']}|{ev['step_id']}|{_canonical(ev['payload'])}"
            recomputed = hashlib.sha256(raw.encode("utf-8")).hexdigest()
            if recomputed != ev["event_hash"]:
                return (
                    False,
                    len(events),
                    f"Hash mismatch at seq {ev['seq']}: tampered event payload.",
                )
            expected_prev = ev["event_hash"]
        return True, len(events), f"Verified {len(events)} hash-chained event(s) for '{mission_id}'."

    def export_jsonld(self, mission_id: str, execution_summary: dict[str, Any] | None = None) -> dict[str, Any]:
        mission = self.get_mission(mission_id)
        events = self.get_events(mission_id)
        ok, count, msg = self.verify_chain(mission_id)
        doc: dict[str, Any] = {
            "@context": {
                "@vocab": "https://schema.org/",
                "prov": "http://www.w3.org/ns/prov#",
                "mi": "https://himanshu5trpth.github.io/mission-improbable/ns#",
            },
            "@type": "mi:MissionDossier",
            "@id": f"urn:mission-improbable:{mission_id}",
            "name": mission["title"] if mission else mission_id,
            "mi:planDigest": mission["plan_digest"] if mission else "",
            "prov:wasGeneratedBy": "mission-improbable/0.1.0",
            "mi:chainVerified": ok,
            "mi:eventCount": count,
            "mi:chainMessage": msg,
            "mi:events": [
                {
                    "@type": "prov:Activity",
                    "mi:seq": ev["seq"],
                    "mi:eventType": ev["event_type"],
                    "mi:stepId": ev["step_id"],
                    "mi:eventHash": ev["event_hash"],
                    "mi:prevHash": ev["prev_hash"],
                    "prov:endedAtTime": ev["created_at"],
                    "mi:payload": ev["payload"],
                }
                for ev in events
            ],
        }
        if execution_summary is not None:
            doc["mi:execution"] = execution_summary
        return doc
