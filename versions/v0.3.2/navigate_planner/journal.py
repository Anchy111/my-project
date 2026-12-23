"""One append-only JSONL journal per replay."""

import json
from dataclasses import asdict
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4

from .models import Event, Transition


class Journal:
    def __init__(self, root: Path):
        run_id = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ") + "-" + uuid4().hex[:8]
        self.path = root / run_id / "events.jsonl"
        self.path.parent.mkdir(parents=True)

    def append(self, event: Event, change: Transition, active_round: int, instruction: str):
        record = {
            "time": datetime.now(timezone.utc).isoformat(),
            **asdict(event),
            **asdict(change),
            "active_round": active_round,
            "instruction": instruction,
        }
        if change.command:
            record["action_id"] = f"{event.task_id}:{active_round}:{change.command}"
        with self.path.open("a", encoding="utf-8") as stream:
            stream.write(json.dumps(record, ensure_ascii=False) + "\n")


def read_events(path: Path, *, frame_id: int | None = None):
    """Stream the trace, optionally selecting events that cite one frame."""
    with path.open(encoding="utf-8") as stream:
        for line in stream:
            row = json.loads(line)
            frames = row["data"].get("frames")
            if frame_id is None or (isinstance(frames, list) and frame_id in frames):
                yield row
