"""Daily unique people counter for Camera-2.

The count increases only when a new track ID is seen. The same person staying
in view does not increase it again. The count resets at midnight Asia/Kolkata.
"""

from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

IST = ZoneInfo("Asia/Kolkata")


class DailyPeopleCounter:
    def __init__(self, path: Path) -> None:
        self.path = path
        self.date = self._today()
        self.people_count = 0
        self.seen_ids: set[int] = set()
        self.next_id = 1
        self.resume_pending = False
        self._load()

    def _today(self) -> str:
        return datetime.now(IST).date().isoformat()

    def _load(self) -> None:
        if not self.path.exists():
            return
        try:
            payload = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return
        if payload.get("date") != self._today():
            return
        self.date = str(payload["date"])
        self.people_count = int(payload.get("people_count") or 0)
        self.seen_ids = {int(item) for item in payload.get("seen_ids") or []}
        self.next_id = max(1, int(payload.get("next_id") or 1))
        self.resume_pending = self.people_count > 0

    def save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "date": self.date,
            "people_count": self.people_count,
            "seen_ids": sorted(self.seen_ids),
            "next_id": self.next_id,
        }
        self.path.write_text(json.dumps(payload), encoding="utf-8")

    def rollover_if_needed(self) -> bool:
        today = self._today()
        if today == self.date:
            return False
        self.date = today
        self.people_count = 0
        self.seen_ids = set()
        self.next_id = 1
        self.resume_pending = False
        self.save()
        return True

    def observe(self, track_ids: list[int], next_id: int) -> int:
        self.rollover_if_needed()
        self.next_id = max(self.next_id, int(next_id))
        if self.resume_pending:
            if not track_ids:
                return self.people_count
            self.seen_ids.update(int(track_id) for track_id in track_ids)
            self.resume_pending = False
            self.save()
            return self.people_count

        changed = False
        for track_id in track_ids:
            track_id = int(track_id)
            if track_id in self.seen_ids:
                continue
            self.seen_ids.add(track_id)
            self.people_count += 1
            changed = True
        if changed or track_ids:
            self.save()
        return self.people_count

    def snapshot(self) -> dict:
        self.rollover_if_needed()
        return {
            "people_count": self.people_count,
            "count_date": self.date,
            "count_timezone": "Asia/Kolkata",
        }
