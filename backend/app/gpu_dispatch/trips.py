"""Group finalized dashcam uploads in recording order on the CPU backend."""
import argparse
from collections import Counter
from contextlib import closing
from datetime import datetime, timezone
import json
from pathlib import Path
import sqlite3
from uuid import UUID

from .store import Queue


def _uuid(value):
    if not isinstance(value, str) or str(UUID(value)) != value:
        raise ValueError("Expected a canonical UUID")
    return value


def _timestamp(value):
    if value is None:
        return None
    ts = datetime.fromisoformat(value)
    if ts.utcoffset() is None:
        raise ValueError("Recording timestamps need an explicit time zone")
    return ts.astimezone(timezone.utc)


def _segments(segments):
    if not isinstance(segments, list) or not segments:
        raise ValueError("Pass a nonempty ordered list of completed uploads")
    ordered = []
    seen = set()
    previous = None
    for item in segments:
        upload = _uuid(item["upload_id"])
        if upload in seen:
            raise ValueError("Duplicate upload in one trip")
        seen.add(upload)
        ts = _timestamp(item.get("recorded_at"))
        if ts is not None:
            if previous is not None and ts < previous:
                raise ValueError("Recording timestamps conflict with the supplied order")
            previous = ts
        ordered.append({"upload_id": upload, "recorded_at": ts.isoformat() if ts else None})
    return ordered


class Trips:
    """Call from an authenticated backend after checking ownership of every upload."""
    def __init__(self, queue):
        self.queue = queue
        with closing(sqlite3.connect(queue.db_path)) as db, db:
            db.execute("CREATE TABLE IF NOT EXISTS driving_trips (trip_id TEXT PRIMARY KEY, segments TEXT NOT NULL)")

    def register(self, trip_id, segments):
        trip_id = _uuid(trip_id)
        segments = _segments(segments)
        content = json.dumps(segments, separators=(",", ":"))
        with closing(sqlite3.connect(self.queue.db_path, timeout=15)) as db, db:
            db.execute("BEGIN IMMEDIATE")
            db.execute("INSERT OR IGNORE INTO driving_trips VALUES (?,?)", (trip_id, content))
            saved, = db.execute("SELECT segments FROM driving_trips WHERE trip_id=?", (trip_id,)).fetchone()
            if saved != content:
                raise ValueError("This trip ID already refers to different uploads or recording times")
        # The ordered manifest is durable first. Repeating the same call resumes a partial registration.
        for segment in segments:
            self.queue.enqueue(segment["upload_id"])
        return trip_id

    def summary(self, trip_id):
        trip_id = _uuid(trip_id)
        with closing(sqlite3.connect(self.queue.db_path, timeout=15)) as db:
            row = db.execute("SELECT segments FROM driving_trips WHERE trip_id=?", (trip_id,)).fetchone()
        if row is None:
            raise KeyError(trip_id)
        configured = json.loads(row[0])
        origin = _timestamp(configured[0]["recorded_at"])
        segments, events, boundaries = [], [], []
        for i, item in enumerate(configured):
            uid = item["upload_id"]
            state = self.queue.status(uid)
            status = state["state"] if state else "awaiting_enqueue"
            result = self.queue.result(uid) if status == "completed" else None
            stamp = _timestamp(item["recorded_at"])
            offset = round((stamp - origin).total_seconds(), 6) if origin and stamp else None
            last = result.get("last_frame_time_sec") if result else None
            segments.append({**item, "segment_index": i, "state": status, "trip_offset_sec": offset,
                             "last_frame_time_sec": last, "fps": result["fps"] if result else None,
                             "event_count": len(result["events"]) if result else None})
            if result:
                for j, event in enumerate(result["events"]):
                    a, b = event["start_sec"], event["end_sec"]
                    events.append({"upload_id": uid, "segment_index": i, "event_index": j, "track_id": event["track_id"],
                                   "type": event["type"], "status": event["status"], "local_range_sec": [a, b],
                                   "trip_range_sec": [round(offset+a, 6), round(offset+b, 6)] if offset is not None else None})
            if i:
                prev = segments[i-1]
                prev_last = prev["last_frame_time_sec"]
                # Adjacent clip IDs never imply the same vehicle, even if frame numbers match.
                elapsed = (stamp - _timestamp(prev["recorded_at"])).total_seconds() if prev["recorded_at"] and stamp else None
                gap = None if elapsed is None or prev_last is None else round(elapsed - prev_last - 1/prev["fps"], 6)
                boundaries.append({"from_upload": prev["upload_id"], "to_upload": uid,
                                   "previous_tail_sec": [max(0., prev_last-3), prev_last] if prev_last is not None else None,
                                   "next_head_sec": [0., min(3., last)] if last is not None else None,
                                   "estimated_gap_sec": gap, "track_link": "not_evaluated"})
        counts = dict(Counter(s["state"] for s in segments))
        return {"trip_id": trip_id, "segment_count": len(segments), "counts": counts,
                "complete": counts.get("completed") == len(segments), "segments": segments,
                "events": events, "boundaries_for_review": boundaries}


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--db", required=True, type=Path)
    p.add_argument("--uploads", required=True, type=Path)
    sub = p.add_subparsers(dest="command", required=True)
    sub.add_parser("enqueue").add_argument("manifest", type=Path)
    sub.add_parser("status").add_argument("trip_id")
    opts = p.parse_args()
    trips = Trips(Queue(opts.db, opts.uploads))
    if opts.command == "enqueue":
        manifest = json.loads(opts.manifest.read_text("utf-8-sig"))
        trip_id = trips.register(manifest["trip_id"], manifest["segments"])
    else:
        trip_id = opts.trip_id
    print(json.dumps(trips.summary(trip_id), ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
