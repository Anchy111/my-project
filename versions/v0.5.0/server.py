"""Read-only dashboard. Only the optional GET observer talks to VLN."""
import argparse
import json
import re
import threading
from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
from urllib.parse import parse_qs,urlsplit

from journal import Journal,ROOT,RUNS,live_run
from vln import watch,record
from navigate_planner.mock_vln import sample
import time


class Handler(BaseHTTPRequestHandler):
    def log_message(self,*args):
        pass

    def reply(self,mime,data,status=200):
        self.send_response(status)
        self.send_header("Content-Type",mime)
        self.send_header("Content-Length",str(len(data)))
        self.send_header("Cache-Control","no-store")
        self.send_header("X-Content-Type-Options","nosniff")
        self.send_header("Cross-Origin-Resource-Policy","same-origin")
        self.send_header("Content-Security-Policy","default-src 'self'; style-src 'self' 'unsafe-inline'; frame-ancestors 'none'")
        self.end_headers()
        self.wfile.write(data)

    def send_json(self,obj,status=200):
        self.reply("application/json",json.dumps(obj,ensure_ascii=False).encode(),status)

    def do_GET(self):
        if self.headers.get("Host")!=f"127.0.0.1:{self.server.server_port}":
            return self.send_error(403)
        j=self.server.journal
        req=urlsplit(self.path)
        path=req.path
        if path in ("/","/app.js","/style.css"):
            filename,mime={"/":("index.html","text/html; charset=utf-8"),"/app.js":("app.js","text/javascript"),
                           "/style.css":("style.css","text/css")}[path]
            return self.reply(mime,(ROOT/filename).read_bytes())
        prefix="/api/v1/runs/"+j.run_id
        meta=dict(run_id=j.run_id,mode=j.mode,started_at=j.started,replay=self.server.replay)
        if path=="/api/v1/runs":
            return self.send_json([meta])
        if path==prefix:
            return self.send_json(meta)
        if path==prefix+"/events":
            try:
                query=parse_qs(req.query,keep_blank_values=True,strict_parsing=True)
                after=int(query.get("after",["0"])[0])
                limit=int(query.get("limit",["100"])[0])
                if not 0<=after<2**63 or not 1<=limit<=200:
                    raise ValueError()
                events=j.events(after,limit)
            except ValueError:
                return self.send_json({"error":"invalid cursor or event"},400)
            return self.send_json(dict(events=events,next_sequence=events[-1]["sequence"] if events else after))
        m=re.fullmatch(prefix+r"/frames/([1-9]\d{0,9})",path)
        if m:
            result=j.frame(int(m[1]))
            if result:
                return self.reply(*result)
        self.send_error(404)


def serve(j,port,replay=False):
    http=ThreadingHTTPServer(("127.0.0.1",port),Handler)
    http.journal=j
    http.replay=replay
    return http


def main():
    p=argparse.ArgumentParser()
    modes=p.add_mutually_exclusive_group()
    modes.add_argument("--live",action="store_true")
    modes.add_argument("--replay")
    modes.add_argument("--resume",help="继续观测指定的本地实机运行")
    p.add_argument("--port",type=int,default=5805)
    args=p.parse_args()
    existing=args.replay or args.resume
    j=live_run(existing) if existing else Journal.create("live" if args.live else "simulation")
    stop=threading.Event()
    with serve(j,args.port,bool(args.replay)) as http:
        print(f"http://127.0.0.1:{http.server_port}/   run={j.run_id}",flush=True)
        if args.live or args.resume:
            print(f"python dog_logs.py {j.run_id} --ssh go2",flush=True)
            threading.Thread(target=watch,args=(j,stop),daemon=True).start()
        elif not args.replay:
            j.append("pc","system.demo","本地模拟 · 未连接设备或模型")
            for i in range(5):
                record(j,sample(i,time.time()-5+i),0)
        try:
            http.serve_forever()
        except KeyboardInterrupt:
            pass
        finally:
            stop.set()


if __name__=="__main__":
    main()
