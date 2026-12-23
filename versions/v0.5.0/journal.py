"""Atomic v1 event journal shared by independent local producers and a read-only API."""
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path
import json
import re
import sqlite3
from uuid import uuid4

ROOT = Path(__file__).resolve().parent
RUNS = ROOT / "runs"


def now():
    return datetime.now(timezone.utc).isoformat()


def redact(text):
    text = re.sub(r"\x1b\[[0-9;]*[A-Za-z]", "", str(text))
    if re.search(r"(?i)passw|口令|密码|密钥|authorization|api.?key|bearer|token|secret|cookie|sk-[\w.-]{8,}|private.key", text):
        return "[敏感内容已隐藏]"
    text = re.sub(r"/home/[^/\s]+", "~", text)
    return re.sub(r"\b(?:\d{1,3}\.){3}\d{1,3}\b", "[IP]", text)[:480]


def clean(value):
    if isinstance(value, str):
        return redact(value)
    if isinstance(value, list):
        return [clean(v) for v in value]
    if isinstance(value, dict):
        return {k:clean(v) for k,v in value.items() if redact(k)==k or
                (k in ("prompt_tokens","completion_tokens","total_tokens") and type(v) is int)}
    return value


class Journal:
    def __init__(self, path):
        self.path = Path(path)
        self.run_id = self.path.stem
        with closing(self.connect()) as db:
            self.mode, self.started = db.execute("SELECT mode, started FROM meta").fetchone()

    @classmethod
    def create(cls, mode, root=RUNS):
        root.mkdir(exist_ok=True, parents=True)
        path = root / (datetime.now().strftime("%Y%m%d-%H%M%S-")+uuid4().hex[:6]+".db")
        with closing(sqlite3.connect(path)) as db, db:
            db.executescript("""
                PRAGMA journal_mode=WAL;
                CREATE TABLE meta(mode TEXT, started TEXT);
                CREATE TABLE events(seq INTEGER PRIMARY KEY, body TEXT NOT NULL);
                CREATE TABLE frames(id INTEGER PRIMARY KEY, ts REAL UNIQUE, mime TEXT, image BLOB);
            """)
            db.execute("INSERT INTO meta VALUES(?,?)", (mode,now()))
        return cls(path)

    def connect(self):
        return sqlite3.connect(self.path.as_uri()+"?mode=rw", uri=True, timeout=5)

    def append(self, source, kind, message, *, level="info", op=None, corr=None, frame=None,
               replay_id=None, tool_call_id=None, **fields):
        payload = clean(dict(message=message,level=level,**fields))
        with closing(self.connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            if frame:
                ts, mime, data = frame
                prev = db.execute("SELECT MAX(ts) FROM frames").fetchone()[0]
                if prev is not None and ts<=prev:
                    return None
                payload["frame_id"] = db.execute("INSERT INTO frames(ts,mime,image) VALUES(?,?,?)",
                                                 (ts,mime,data)).lastrowid
            n = db.execute("SELECT COALESCE(MAX(seq),0)+1 FROM events").fetchone()[0]
            event = dict(schema_version=1, run_id=self.run_id, sequence=n,event_id=f"evt-{n}",
                         occurred_at=now(),mode=self.mode,source=source,type=kind,operation_id=op,
                         correlation_id=corr,payload=payload)
            if replay_id:
                event.update(mode="replay",task_id=replay_id,round_id=1)
            if tool_call_id:
                event["tool_call_id"]=redact(tool_call_id)
            db.execute("INSERT INTO events VALUES(?,?)",(n,json.dumps(event,ensure_ascii=False,allow_nan=False)))
        return event

    def events(self,after,limit):
        with closing(self.connect()) as db:
            rows=db.execute("SELECT body FROM events WHERE seq>? ORDER BY seq LIMIT ?",(after,limit))
            return [adapt(json.loads(row[0])) for row in rows]

    def frame(self,number):
        with closing(self.connect()) as db:
            return db.execute("SELECT mime,image FROM frames WHERE id=?",(number,)).fetchone()


def adapt(event):
    # The initial prototype misclassified this supervisor status. Keep the original journal intact.
    p=event["payload"]
    if (event["source"]=="go2" and p.get("module")=="observer"
        and p["message"]=="ODOM_QUIET · 观察器提示，需核查里程计"):
        p.update(level="info",message="ODOM_QUIET · 里程计有更新，低速状态")
    return event


def live_run(run_id):
    if not re.fullmatch(r"\d{8}-\d{6}-[0-9a-f]{6}",run_id):
        raise ValueError("运行编号无效")
    journal=Journal(RUNS/(run_id+".db"))
    if journal.mode!="live":
        raise ValueError("不能向模拟运行写入真实事件")
    return journal
