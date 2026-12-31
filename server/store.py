"""Calls saved locally in SQLite (server/data/calls.db). One JSON document per call."""
import json
import sqlite3
import threading
import time
import uuid
from pathlib import Path
from typing import Optional

import config

_lock = threading.RLock()


class Store:
    def __init__(self, path: Optional[Path] = None):
        path = path or (config.DATA_DIR / "calls.db")
        path.parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(str(path), check_same_thread=False)
        self.db.execute("CREATE TABLE IF NOT EXISTS calls (id TEXT PRIMARY KEY, updated REAL, data TEXT)")
        self.db.commit()

    def create(self, fields: dict) -> dict:
        now = time.time()
        call = {
            "id": uuid.uuid4().hex[:12],
            "created": now,
            "status": "prep",          # prep -> live -> review -> done
            "company": "",
            "website": "",
            "attendees": [],
            "notes": "",
            "frameworks": [],
            "prep": {"status": "none", "brief": "", "error": ""},
            "consent": None,
            "segments": [],            # final transcript lines {speaker, text, t}
            "chunks": [],              # transcript chunks already sent to Claude (append-only, for caching)
            "sent_segments": 0,
            "live": {"checklist": {}, "now": None, "history": [], "talking_points": [], "updated": None, "error": ""},
            "asked_questions": [],
            "findings": [],
            "after": None,             # summary, deal sheet, email, next steps
            "cost": {"usd": 0.0, "calls": []},
        }
        call.update(fields)
        self.save(call)
        return call

    def get(self, call_id: str) -> Optional[dict]:
        with _lock:
            row = self.db.execute("SELECT data FROM calls WHERE id=?", (call_id,)).fetchone()
        return json.loads(row[0]) if row else None

    def save(self, call: dict) -> None:
        with _lock:
            self.db.execute("INSERT OR REPLACE INTO calls (id, updated, data) VALUES (?,?,?)",
                            (call["id"], time.time(), json.dumps(call)))
            self.db.commit()

    def update(self, call_id: str, fn) -> Optional[dict]:
        """Read-modify-write under the lock, so background jobs and requests don't overwrite each other."""
        with _lock:
            call = self.get(call_id)
            if call is None:
                return None
            fn(call)
            self.save(call)
            return call

    def list(self, limit: int = 50) -> list:
        with _lock:
            rows = self.db.execute("SELECT data FROM calls ORDER BY updated DESC LIMIT ?", (limit,)).fetchall()
        out = []
        for (data,) in rows:
            c = json.loads(data)
            out.append({"id": c["id"], "company": c["company"], "status": c["status"], "created": c["created"],
                        "cost_usd": round(c["cost"]["usd"], 4)})
        return out

    def delete(self, call_id: str) -> None:
        with _lock:
            self.db.execute("DELETE FROM calls WHERE id=?", (call_id,))
            self.db.commit()
