"""Windows convenience entry for the read-only UI and SSH log follower."""
import argparse
import subprocess
import sys
import time
import webbrowser

import requests
from journal import ROOT, live_run
from datetime import datetime
from contextlib import closing
import json
from dog_logs import device_host, follow


def connected(j):
    with closing(j.connect()) as db:
        rows=db.execute("SELECT body FROM events ORDER BY seq DESC LIMIT 200")
        for body, in rows:
            event=json.loads(body)
            if event["source"]!="go2":
                continue
            if event["type"]=="system.disconnected":
                return False
            if event["type"]=="system.heartbeat":
                return time.time()-datetime.fromisoformat(event["occurred_at"]).timestamp()<15
    return False


def main():
    p=argparse.ArgumentParser()
    p.add_argument("--ssh",default=device_host())
    args=p.parse_args()
    url="http://127.0.0.1:5805/"
    worker=None
    with requests.Session() as s:
        s.trust_env=False
        try:
            for i in range(15):
                try:
                    res=s.get(url+"api/v1/runs",timeout=2,allow_redirects=False)
                    res.raise_for_status()
                    meta=res.json()[0]
                    break
                except requests.ConnectionError:
                    if not worker:
                        worker=subprocess.Popen([sys.executable,"-u","server.py","--live"],cwd=ROOT)
                    time.sleep(.4)
            else:
                raise SystemExit("界面没有启动，请检查 5805 端口")
            webbrowser.open(url)
            if meta["mode"]!="live" or meta["replay"]:
                raise SystemExit("当前为离线展示，不连接狗端")
            print("只读观测 · Ctrl+C 退出本终端启动的进程")
            j=live_run(meta["run_id"])
            if not worker and connected(j):
                print("已有日志订阅，已打开页面。")
                return
            try:
                follow(j,args.ssh)
            except KeyboardInterrupt:
                j.append("go2","system.disconnected","已退出日志订阅",level="warn")
            except Exception as exc:
                j.append("go2","system.disconnected",str(exc),level="error")
                print("狗端日志连接失败",exc)
                if worker:
                    input("仍可查看 VLN，按 Enter 关闭本次启动的服务")
        finally:
            if worker and worker.poll() is None:
                worker.terminate()
                worker.wait()


if __name__=="__main__":
    main()
