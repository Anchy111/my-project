"""Read existing archives without importing a previous version or starting its services."""
from contextlib import closing, contextmanager
import json
from pathlib import Path
import sqlite3

from .events import Recording

ROOT = Path(__file__).resolve().parents[1]
CONFIG = ROOT / "versions/v0.6.0/sources.json"


@contextmanager
def location(path, number):
    try:
        yield
    except (KeyError, IndexError, TypeError, ValueError, AttributeError, OSError) as error:
        detail = str(error) if isinstance(error, ValueError) else type(error).__name__
        raise ValueError(f"{path.name} 第 {number} 条记录异常 · {detail}") from error


def lines(path):
    with path.open(encoding="utf-8-sig") as stream:
        for i, line in enumerate(stream, 1):
            with location(path, i):
                row = json.loads(line)
                if not isinstance(row, dict):
                    raise ValueError("应为 JSON 对象")
            yield i, row


def read_photo(folder, run, number, digest):
    if type(number) is not int or number <= 0:
        raise ValueError("无效帧号")
    photo = folder / f"{number:06d}.jpg"
    if photo.resolve().parent != folder:
        raise ValueError("图片路径越界")
    run.image(number, photo.read_bytes(), digest)


def journal(path):
    with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as db:
        db.execute("BEGIN")
        run = Recording(path.stem)
        for i, body in db.execute("SELECT seq, body FROM events ORDER BY seq"):
            with location(path, i):
                event = json.loads(body)
                if i != event["sequence"]:
                    raise ValueError("数据库序号不一致")
                p = event["payload"]
                if "frame_id" in p:
                    number = p["frame_id"]
                    raw = db.execute("SELECT image FROM frames WHERE id=?", (number,)).fetchone()
                    if raw is None:
                        raise ValueError("所引图片缺失")
                    run.image(number, raw[0], p["sha256"])
                if any(n not in run.images for n in p.get("frames", [])):
                    raise ValueError("证据帧未登记")
                run.append(event)
        return run


def simulation(path):
    run = Recording(path.parent.name)
    for i, r in lines(path):
        with location(path, i):
            # Repeated inputs in old state-machine tests remain separate trace entries.
            run.emit(r["source"], r["kind"], r, mode="simulation", stamp=r.get("time"),
                     task_id=r["task_id"], round_id=r["round_id"])
    return run


def telemetry(path):
    run = Recording(path.stem)
    previous = 0
    for i, r in enumerate(json.loads(path.read_text(encoding="utf-8")), 1):
        with location(path, i):
            if not isinstance(r["packet"]["samples"], dict) or r["seq"] <= previous:
                raise ValueError("遥测样本或来源顺序异常")
            previous = r["seq"]
            # The packet clock is monotonic, not wall time.
            run.emit("go2", "telemetry.sample", r)
    return run


def sync(path, start, end):
    if not 1 <= start <= end:
        raise ValueError("同步区间无效")
    run = Recording(path.parent.name)
    for i, r in lines(path):
        if i < start:
            continue
        with location(path, i):
            if r["id"] != i or r["image"] != f"{i:06d}.jpg":
                raise ValueError("帧序号不符")
            read_photo(path.parent, run, i, r["sha256"])
            run.emit("go2", "evidence.received", dict(r, frame_id=i), stamp=r.get("received"))
        if i == end:
            return run
    raise ValueError("同步记录不足，未覆盖指定区间")


NAMES = {"start": "experiment.started", "evidence": "evidence.received",
         "request": "verifier.requested", "response": "verifier.completed",
         "failure": "verifier.failed", "compare": "comparison.recorded", "end": "experiment.finished"}


def comparison(path):
    run = Recording(path.parent.name)
    windows, pending, done = [], set(), {}
    rounds = failures = 0
    evidence_ready = False
    ended = False
    for i, r in lines(path):
        with location(path, i):
            kind, n, group = r["kind"], r["n"], r["group"]
            if ended or r["seq"] != i or (i == 1) != (kind == "start"):
                raise ValueError("实验顺序异常")
            if type(n) is not int or (kind in {"start", "end"}) != (n == 0):
                raise ValueError("轮次编号无效")
            corr = None
            if kind == "start":
                windows = r["windows"]
                if not isinstance(windows, list) or not windows:
                    raise ValueError("实验窗口为空")
            elif kind == "end":
                if pending or done or rounds != r["count"] or rounds != len(windows):
                    raise ValueError("实验轮次未闭合")
                ended = True
                r.update(failed_requests=failures, status="partial" if failures else "complete")
            elif n != rounds + 1:
                raise ValueError("轮次不连续")
            elif kind == "evidence":
                if evidence_ready or not r["frames"] or r["frames"] != windows[n-1] or len(r["frames"]) != len(r["sha256"]):
                    raise ValueError("证据与窗口不符")
                evidence_ready = True
                for frame, digest in zip(r["frames"], r["sha256"]):
                    read_photo(path.parent, run, frame, digest)
            elif kind == "compare":
                if set(done) != {"A", "B"} or r["complete"] is not all(done.values()):
                    raise ValueError("对照结果与调用状态冲突")
                done.clear()
                evidence_ready = False
                rounds += 1
            else:
                if not evidence_ready or group not in ("A", "B") or group in done:
                    raise ValueError("组别无效或重复")
                corr = f"{run.run_id}:{n}:{group}"
                if kind == "request":
                    if group in pending or r["frames"] != windows[n-1] or any(
                            f not in run.images for f in r["frames"]):
                        raise ValueError("重复请求或证据不完整")
                    pending.add(group)
                else:
                    if group not in pending:
                        raise ValueError("没有对应的请求")
                    pending.remove(group)
                    if kind == "response":
                        refs = r["result"]["evidence_frames"]
                        if not isinstance(refs, list) or not refs or any(
                                type(f) is not int or f not in windows[n-1] for f in refs):
                            raise ValueError("回复引用了无效的证据")
                    if kind == "failure" and not r.get("error"):
                        raise ValueError("缺少错误类别")
                    done[group] = kind == "response"
                    failures += kind == "failure"
            run.emit("qwen" if kind == "response" else "pc", NAMES[kind], r,
                     stamp=r.get("time"), task_id=run.run_id, round_id=n or None,
                     correlation_id=corr)
    if not ended:
        raise ValueError("实验缺少结束记录")
    return run


READERS = {"journal": journal, "telemetry": telemetry, "sync": sync,
           "comparison": comparison, "simulation": simulation}


def load(name):
    specs = json.loads(CONFIG.read_text(encoding="utf-8"))
    if name not in specs:
        raise ValueError("未知运行")
    kind, filename, *args = specs[name]
    path = (ROOT / filename).resolve()
    if not path.is_relative_to(ROOT) or not path.is_file():
        raise ValueError(f"{name} 归档缺失或路径无效")
    run = READERS[kind](path, *args)
    if not run.events:
        raise ValueError("空归档")
    return run
