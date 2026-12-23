"""Wall-clock playback with a separate, bounded Qwen worker."""
import argparse
import base64
import json
import math
from datetime import datetime
from http.server import ThreadingHTTPServer
from pathlib import Path
import sys
import threading
import time
import webbrowser

ROOT=Path(__file__).resolve().parent
RUNS=ROOT/"runs"
sys.path.insert(0,str(ROOT.parent/"v0.5.2"))
from supervise import Journal, archive, Trigger, review, chat, load_dotenv, ARCHIVE
from server import Handler


class Dashboard(Handler):
    def do_GET(self):
        if self.path in ("/","/dashboard.js") and self.headers.get("Host")==f"127.0.0.1:{self.server.server_port}":
            top,body=page().split("<script>",1)
            if self.path=="/dashboard.js":
                return self.reply("text/javascript; charset=utf-8",body.split("</script>")[0].encode())
            return self.reply("text/html; charset=utf-8",(top.replace("script-src 'unsafe-inline'","script-src 'self'")+'<script src="/dashboard.js"></script></html>').encode())
        return super().do_GET()


def page(data="null"):
    return (ROOT/"dashboard.html.in").read_text(encoding="utf8").replace("/*RUN*/",data)


def export(j):
    events,images=[],{}
    while batch:=j.events(len(events),200):
        for e in batch:
            p=e["payload"]
            if e["type"]=="navigation.progress":
                mime,raw=j.frame(p["frame_id"])
                images[p["frame_id"]]="data:"+mime+";base64,"+base64.b64encode(raw).decode()
            events.append(e)
    data=json.dumps(dict(events=events,images=images),ensure_ascii=False).replace("<",r"\u003c")
    path=j.path.with_suffix(".html")
    path.write_text(page(data),encoding="utf8")
    print(path,flush=True)


class Supervisor:
    def __init__(self,j,meta,ask=chat):
        self.j,self.meta,self.ask=j,meta,ask
        self.cv=threading.Condition()
        self.queue=[]
        self.memory=[]
        self.history=[]
        self.gate=Trigger()
        self.closed=False
        self.verdict=None
        self.failures=0
        self.worker=threading.Thread(target=self.consume)

    def emit(self,i,stage,kind,message,source="pc",**kw):
        return self.j.append(source,kind,message,op="history-01",replay_id=self.j.run_id,
                             index=i,stage=stage,latest=len(self.history),**kw)

    def submit(self,stage,keys):
        # Under the same lock as frame publication. Only one pending routine job.
        i=len(self.history)
        for old in self.queue[:]:
            if old[0]!="验收":
                self.queue.remove(old)
                self.emit(len(old[1]),old[0],"review.superseded","新证据已替代排队中的复核",level="warn")
        self.queue.append((stage,self.history.copy(),keys,time.monotonic()))
        reason="连续两帧停止概率 ≥ 50%" if stage=="验收" else (
            "累计 6 张变化帧" if len(keys)>=6 else "末帧补充复核")
        self.emit(i,stage,"supervisor.triggered",reason,keys=keys,pending=len(self.queue))
        self.cv.notify()

    def publish(self,row,raw,due,offset):
        i=row["frame_id"]
        d=row["raw"]
        prob=d["stop_prob"]
        if i!=len(self.history)+1 or row["reset"]!=(i==1):
            raise ValueError("历史序列错误")
        with self.cv:
            stage,keys,diff=self.gate.feed(i,raw,prob,i==41)
            self.history.append(dict(id=i,mode=d["mode"],stop=round(prob,5),
                                     yaw=round(math.degrees(d["waypoints"][-1][2]),1)))
            ev=self.emit(i,stage,"navigation.progress",f"VLN #{i}",source="vln",
                frame=(row["ts"],"image/jpeg",raw),mode=d["mode"],stop_prob=prob,
                waypoints=d["waypoints"],infer_time_ms=d["infer_time_ms"],received_at=row["received_at"],
                hits=self.gate.hits,keys=keys,diff=diff,sha256=row["sha256"],offset_s=offset,
                delay_ms=round(1000*(time.monotonic()-due),2))
            if not ev or ev["payload"]["frame_id"]!=i:
                raise ValueError("照片顺序错误")
            if stage:
                self.submit(stage,keys)

    def consume(self):
        while True:
            with self.cv:
                self.cv.wait_for(lambda:self.queue or self.closed)
                if not self.queue:
                    return
                stage,history,keys,queued=self.queue.pop(0)
                i=len(history)
                memory=self.memory.copy()
                start=time.monotonic()
                self.emit(i,stage,"review.started","开始异步复核",wait_ms=round((start-queued)*1000))
            def emit(kind,message,source="pc",**kw):
                with self.cv:
                    stale=stage!="验收" and (self.gate.stop and stage=="途中" or len(self.history)-i>=6)
                    self.emit(i,stage,kind,message,source,stale=bool(stale),**kw)
            try:
                result=review(self.j,emit,self.ask,self.meta,history,memory,stage,keys)
                with self.cv:
                    stale=stage!="验收" and ((self.gate.stop is not None and stage=="途中") or len(self.history)-i>=6)
                    if not stale:
                        self.memory=memory
                    if stage=="验收":
                        self.verdict=result
                        self.emit(i,stage,"stop.recorded","首次验收锁定 · 停稳未知",verdict=result)
                    self.emit(i,stage,"review.finished","仅保留过期记录" if stale else "复核结束",
                              stale=stale,lag=len(self.history)-i,duration_ms=round((time.monotonic()-start)*1000))
            except Exception as exc:
                with self.cv:
                    self.failures+=1
                    self.emit(i,stage,"review.failed",type(exc).__name__,level="error")

    def run(self,rows):
        self.emit(0,None,"task.started",self.meta["goal"],instruction=self.meta["instruction"],
                  archive=ARCHIVE.name,model="qwen3.8-flash",motion_sent=False)
        self.worker.start()
        try:
            start=time.monotonic()
            previous=-1
            for row,raw in rows:
                stamp=datetime.fromisoformat(row["received_at"])
                if previous<0:
                    initial=stamp
                offset=(stamp-initial).total_seconds()
                if offset<=previous:
                    raise ValueError("接收时间未递增")
                previous=offset
                due=start+offset
                time.sleep(max(0,due-time.monotonic()))
                self.publish(row,raw,due,offset)
            if len(self.history)!=41:
                raise ValueError("缺少照片")
            self.emit(41,None,"stream.completed","41 帧已送完，等待千问")
        finally:
            with self.cv:
                self.closed=True
                self.cv.notify()
            self.worker.join()
        self.emit(41,None,"task.completed","回放结束",first_stop=self.gate.stop,verdict=self.verdict,
                  failures=self.failures,task_success=None,stop_confirmed=False)


if __name__=="__main__":
    p=argparse.ArgumentParser()
    p.add_argument("--port",type=int,default=5807)
    mode=p.add_mutually_exclusive_group(required=True)
    mode.add_argument("--online",action="store_true",help="按原间隔播放，向百炼发送选帧和摘要")
    mode.add_argument("--export",type=Path)
    mode.add_argument("--watch",type=Path)
    p.add_argument("--open",action="store_true")
    args=p.parse_args()
    if args.export:
        path=args.export.resolve()
        if path.parent!=RUNS or path.suffix!=".db" or not path.is_file():
            p.error("请选择 runs 下的数据库")
        export(Journal(path))
        sys.exit()
    load_dotenv(ROOT.parent/"v0.2/.env",interpolate=False,encoding="utf-8-sig")
    with ThreadingHTTPServer(("127.0.0.1",args.port),Dashboard) as http:
        if args.watch and (args.watch.resolve().parent!=RUNS or args.watch.suffix!=".db" or not args.watch.is_file()):
            p.error("请选择 runs 下的数据库")
        j=http.journal=Journal(args.watch.resolve()) if args.watch else Journal.create("replay",RUNS)
        http.replay=True
        threading.Thread(target=http.serve_forever,daemon=True).start()
        url=f"http://127.0.0.1:{http.server_port}/"
        print(url,j.run_id,flush=True)
        if args.open:
            webbrowser.open(url)
        if args.watch:
            threading.Event().wait()
        rows=archive()
        supervisor=Supervisor(j,next(rows))
        try:
            supervisor.run(rows)
        except Exception as exc:
            supervisor.emit(len(supervisor.history),None,"task.failed",type(exc).__name__,level="error")
            raise
        finally:
            export(j)
        print("回放完成，看板保持在线。Ctrl+C 关闭。",flush=True)
        try:
            while True:
                time.sleep(60)
        except KeyboardInterrupt:
            http.shutdown()
