"""Windows read-only telemetry dashboard. No calls to motion, Qwen or VLN."""
import argparse
from collections import deque
from datetime import datetime
from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
import json
from pathlib import Path
import re
import subprocess
import sys
import threading
import time
import webbrowser

ROOT=Path(__file__).resolve().parent
sys.path.insert(0,str(ROOT.parent/"v0.5.0"))
from dog_logs import device_host


class Store:
    def __init__(self):
        self.lock=threading.Lock()
        self.message="等待 SSH 登录"
        self.received=None
        self.packet=None
        self.history=deque(maxlen=150)
        self.events=deque(maxlen=30)
        self.previous={}
        self.seq=0

    def notice(self,text):
        self.events.appendleft([datetime.now().strftime("%H:%M:%S"),text])

    def status(self,text):
        with self.lock:
            self.message=text
            self.notice(text)

    def update(self,p):
        with self.lock:
            self.received=time.monotonic()
            self.message="已连接"
            self.packet=p
            self.seq+=1
            o=p["samples"].get("odom")
            self.history.append([p["t"],o["vx"],o["vy"],o["wz"]] if o and o["age"]<1 else [p["t"],None,None,None])
            changes={k:("运行中" if v else "未检测到") for k,v in p["processes"].items()}
            for k,title in [("odom","里程计"),("cmd","速度指令"),("sport","运动反馈"),("enable","使能消息")]:
                s=p["samples"].get(k)
                if k=="sport" and (not s or s["age"]>1):
                    s=p["samples"].get("fast") or s
                changes[title]="未收到" if not s else ("已停更" if s["age"]>1 else "有更新")
                if s and k=="enable":
                    changes[title]+=" · 上次值 "+str(s["enabled"])
                if s and k=="sport":
                    changes["运动模式"]=str(s["mode"])
            for k,v in changes.items():
                if self.previous.get(k)!=v:
                    self.notice(k+" · "+v)
            self.previous=changes

    def snapshot(self):
        with self.lock:
            age=None if self.received is None else time.monotonic()-self.received
            return dict(message=self.message,age=age,online=age is not None and age<2 and self.message=="已连接",
                        seq=self.seq,packet=self.packet,events=list(self.events),history=list(self.history))


class Handler(BaseHTTPRequestHandler):
    def log_message(self,*args):
        pass

    def do_GET(self):
        if self.headers.get("Host")!="127.0.0.1:%d"%self.server.server_port:
            return self.send_error(403)
        if self.path=="/":
            data=(ROOT/"index.html").read_bytes()
            mime="text/html; charset=utf-8"
        elif self.path=="/api/telemetry":
            data=json.dumps(self.server.store.snapshot(),allow_nan=False).encode()
            mime="application/json"
        else:
            return self.send_error(404)
        self.send_response(200)
        self.send_header("Content-Type",mime)
        self.send_header("Cache-Control","no-store")
        self.send_header("Content-Security-Policy","default-src 'none';connect-src 'self';style-src 'unsafe-inline';script-src 'unsafe-inline';frame-ancestors 'none'")
        self.send_header("Content-Length",str(len(data)))
        self.end_headers()
        self.wfile.write(data)


def connect(store,host):
    if not re.fullmatch(r"[a-zA-Z0-9_][a-zA-Z0-9_.@-]*",host):
        raise ValueError("SSH 地址无效")
    command=("source ~/wxj/dog_env.sh </dev/null >&2 && "
             "export CYCLONEDDS_URI=file://$HOME/wxj/go2lidar_planner/cyclonedds_eth0.xml && "
             "exec python3 -u -")
    cmd=["ssh","-T","-o","StrictHostKeyChecking=yes","-o","ServerAliveInterval=5",
         "-o","ServerAliveCountMax=2","-o","NumberOfPasswordPrompts=1",host,command]
    with subprocess.Popen(cmd,stdin=subprocess.PIPE,stdout=subprocess.PIPE) as proc:
        try:
            proc.stdin.write((ROOT/"telemetry_agent.py").read_bytes())
            proc.stdin.close()
            for line in proc.stdout:
                if line.startswith(b"{"):
                    store.update(json.loads(line))
            store.status("SSH 已断开 · 请检查终端")
        finally:
            if proc.poll() is None:
                proc.terminate()


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument("--ssh",default=device_host())
    parser.add_argument("--port",default=5809,type=int)
    parser.add_argument("--open",action="store_true")
    args=parser.parse_args()
    with ThreadingHTTPServer(("127.0.0.1",args.port),Handler) as http:
        http.store=Store()
        threading.Thread(target=http.serve_forever,daemon=True).start()
        url=f"http://127.0.0.1:{http.server_port}/"
        print(url,flush=True)
        if args.open:
            webbrowser.open(url)
        try:
            connect(http.store,args.ssh)
            print("Disconnected. Ctrl+C to close.",flush=True)
            threading.Event().wait()
        except KeyboardInterrupt:
            pass
        finally:
            http.shutdown()


if __name__=="__main__":
    main()
