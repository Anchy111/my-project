"""Local-only viewer. Camera, ROS time and pose come from one read-only SSH stream."""
import argparse
import base64
from datetime import datetime
import hashlib
from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
import io
import json
import math
from pathlib import Path
import re
import subprocess
import sys
import threading
import time
from uuid import uuid4
import webbrowser
from PIL import Image
from sync_agent import relative

ROOT=Path(__file__).resolve().parent
sys.path.insert(0,str(ROOT.parent/"v0.5.0"))
from dog_logs import device_host


class Store:
    def __init__(self,folder,replay=False):
        self.root=folder
        self.lock=threading.Lock()
        self.rows=[]
        self.last=None
        self.state="历史回放" if replay else "等待 SSH 和相机"
        self.replay=replay
        if replay:
            for i,line in enumerate((folder/"frames.jsonl").read_text(encoding="utf8").splitlines(),1):
                row=json.loads(line)
                if row["id"]!=i or row["image"]!=f"{i:06d}.jpg" or hashlib.sha256((folder/row["image"]).read_bytes()).hexdigest()!=row["sha256"]:
                    raise ValueError("归档校验失败")
                self.rows.append(row)
        else:
            folder.mkdir(parents=True)
            (folder/"thumb").mkdir()

    def add(self,row):
        data=base64.b64decode(row.pop("jpeg"),validate=True)
        with Image.open(io.BytesIO(data),formats=["JPEG"]) as img:
            img.load()
            row["size"]=img.size
            img.thumbnail((120,90))
            thumb=io.BytesIO()
            img.save(thumb,"JPEG",quality=80)
        i=len(self.rows)+1
        prev=self.rows[-1] if self.rows else None
        pose=row["pose"]
        total=prev["distance_m"] if prev else 0.
        segment=prev["segment"] if prev else 0
        if prev and not 0<row["camera_stamp"]-prev["camera_stamp"]<5:
            segment+=1
        if prev and (prev["epoch"]!=row["epoch"] or not prev["pose"] or not pose):
            segment+=1
        delta=None
        if prev and pose and prev["segment"]==segment:
            delta=relative(prev["pose"],pose)
            total+=math.hypot(delta["forward"],delta["left"])
        name=f"{i:06d}.jpg"
        row.update(id=i,image=name,sha256=hashlib.sha256(data).hexdigest(),
                   received=datetime.now().astimezone().isoformat(),segment=segment,
                   delta=delta,distance_m=total)
        line=json.dumps(row,ensure_ascii=False,allow_nan=False)
        (self.root/name).write_bytes(data)
        (self.root/"thumb"/name).write_bytes(thumb.getvalue())
        with (self.root/"frames.jsonl").open("a",encoding="utf8") as f:
            print(line,file=f)
        with self.lock:
            self.rows.append(row)
            self.last=time.monotonic()
            self.state="采集中"

    def snapshot(self,after):
        with self.lock:
            return dict(session=self.root.name,state=self.state,replay=self.replay,count=len(self.rows),
                        age=None if self.last is None else time.monotonic()-self.last,rows=self.rows[after:after+100])


class Handler(BaseHTTPRequestHandler):
    def log_message(self,*args):
        pass

    def do_GET(self):
        if self.headers.get("Host")!="127.0.0.1:%d"%self.server.server_port:
            return self.send_error(403)
        store=self.server.store
        api=re.fullmatch(r"/api/frames\?after=(\d{1,9})",self.path)
        image=re.fullmatch(r"/(photo|thumb)/([1-9]\d{0,8})",self.path)
        if self.path=="/":
            data=(ROOT/"index.html").read_bytes()
            mime="text/html; charset=utf-8"
        elif api:
            data=json.dumps(store.snapshot(int(api[1])),allow_nan=False).encode()
            mime="application/json"
        elif image and int(image[2])<=len(store.rows):
            directory=store.root if image[1]=="photo" else store.root/"thumb"
            try:
                data=(directory/f"{int(image[2]):06d}.jpg").read_bytes()
            except OSError:
                return self.send_error(404)
            mime="image/jpeg"
        else:
            return self.send_error(404)
        self.send_response(200)
        self.send_header("Content-Type",mime)
        self.send_header("Cache-Control","no-store")
        self.send_header("Content-Security-Policy","default-src 'none';connect-src 'self';img-src 'self';style-src 'unsafe-inline';script-src 'unsafe-inline';frame-ancestors 'none'")
        self.send_header("Content-Length",str(len(data)))
        self.end_headers()
        self.wfile.write(data)


def connect(store,host):
    if not re.fullmatch(r"[a-zA-Z0-9_][a-zA-Z0-9_.@-]*",host):
        raise ValueError("SSH 地址无效")
    cmd=["ssh","-T","-o","StrictHostKeyChecking=yes","-o","ServerAliveInterval=5",
         "-o","ServerAliveCountMax=2","-o","NumberOfPasswordPrompts=1",host,
         "source ~/wxj/dog_env.sh </dev/null >&2 && "
         "export CYCLONEDDS_URI=file://$HOME/wxj/go2lidar_planner/cyclonedds_eth0.xml && "
         "exec python3 -u -"]
    with subprocess.Popen(cmd,stdin=subprocess.PIPE,stdout=subprocess.PIPE) as proc:
        try:
            proc.stdin.write((ROOT/"sync_agent.py").read_bytes())
            proc.stdin.close()
            for line in proc.stdout:
                if line.startswith(b"{"):
                    store.add(json.loads(line))
            store.state="SSH 已断开"
        finally:
            if proc.poll() is None:
                proc.terminate()


if __name__=="__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("--port",default=5810,type=int)
    parser.add_argument("--ssh",default=device_host())
    parser.add_argument("--replay")
    parser.add_argument("--open",action="store_true")
    args=parser.parse_args()
    if args.replay and not re.fullmatch(r"sync-[0-9-]+[a-f0-9]{6}",args.replay):
        parser.error("请选择本版本的归档编号")
    name=args.replay or "sync-"+datetime.now().strftime("%Y%m%d-%H%M%S-")+uuid4().hex[:6]
    with ThreadingHTTPServer(("127.0.0.1",args.port),Handler) as http:
        http.store=Store(ROOT/"runs"/name,bool(args.replay))
        threading.Thread(target=http.serve_forever,daemon=True).start()
        url=f"http://127.0.0.1:{http.server_port}/"
        print(url,name,flush=True)
        if args.open:
            webbrowser.open(url)
        try:
            if not args.replay:
                connect(http.store,args.ssh)
            threading.Event().wait()
        except KeyboardInterrupt:
            pass
        finally:
            http.shutdown()
