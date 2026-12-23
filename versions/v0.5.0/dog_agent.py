"""Go2-side read-only log follower. Executed over SSH without installing files."""
import json
import re
import sys
import time
from pathlib import Path
from collections import deque

FILES=("events.jsonl","motion.log","planner.log","router.log","observer.log","system.log")
KEY=re.compile(r"warn|error|fatal|failed|traceback|exception|timeout|crash|disconnect|incompatible|异常|失败|错误|超时|ODOM_QUIET|ready|connected|started|wait for goal|initialized",re.I)


def emit(**data):
    print(json.dumps(data,ensure_ascii=True),flush=True)


def line_event(file,line):
    if file=="events.jsonl":
        try:
            obj=json.loads(line)
            return dict(module=str(obj["module"])[:32],message=str(obj["message"])[:500],
                        stamp=obj.get("time"),severity=str(obj["level"]))
        except (ValueError,TypeError,KeyError):
            return dict(module=file,message="启动事件格式异常",severity="WARN")
    if not KEY.search(line):
        return
    if file=="system.log" and re.match(r"^\[\d\d:\d\d:\d\d\] \[\w+\] \[\w+\]",line):
        return
    if "ODOM_QUIET" in line:
        line="ODOM_QUIET · 里程计有更新，低速状态"
    stamp=re.search(r"\[(\d{10}\.\d+)\]",line)
    return dict(module=file[:-4],message=line.strip()[:500],stamp=stamp.group(1) if stamp else None)


def follow():
    root=Path.home()/"wxj/go2lidar_planner/logs"
    folder=None
    streams={}
    tick=0
    seen={}
    while True:
        latest=max((x for x in root.iterdir() if x.is_dir() and not x.is_symlink()
                    and re.fullmatch(r"\d{8}_\d{6}_\d+",x.name)),default=None)
        if not latest:
            raise RuntimeError("no startup logs")
        if latest!=folder:
            for stream in streams.values():
                stream.close()
            streams.clear()
            seen.clear()
            folder=latest
            emit(module="logs",message="已接入启动日志 "+folder.name)
        for name in FILES:
            f=folder/name
            if f.is_symlink() or not f.is_file():
                continue
            old=name not in streams
            if old:
                streams[name]=f.open(encoding="utf8",errors="replace")
            stream=streams[name]
            if stream.tell()>f.stat().st_size:
                stream.seek(0)
            lines=deque(stream,maxlen=100) if old else stream
            for line in lines:
                event=line_event(name,line)
                if not event:
                    continue
                key=(event["module"],re.sub(r"\d+\.\d+","#",event["message"]))
                if time.monotonic()-seen.get(key,-100)<30:
                    continue
                seen[key]=time.monotonic()
                emit(history=old,file=name,**event)
        if time.monotonic()>=tick:
            emit(heartbeat=True)
            tick=time.monotonic()+5
            seen={k:t for k,t in seen.items() if time.monotonic()-t<30}
        time.sleep(1)


if __name__=="__main__":
    follow()
