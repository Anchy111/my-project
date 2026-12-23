"""Independent SSH producer. Only forwards key lines from known Go2 startup logs."""
import argparse
import base64
import json
import re
import subprocess

from journal import ROOT, live_run


def device_host():
    local=ROOT/"device.local.json"
    return json.loads(local.read_text(encoding="utf8"))["ssh"] if local.exists() else "go2"

ERROR=re.compile(r"\b(err|error|fatal|failed|failure|exception|traceback|crashed|panic)\b|失败|故障|错误|异常",re.I)
WARN=re.compile(r"warn|timeout|disconnect|incompatible|超时|告警",re.I)


def remote(host,command):
    if not re.fullmatch(r"[a-zA-Z0-9_][a-zA-Z0-9_.@-]*",host):
        raise ValueError("SSH 地址格式错误")
    return subprocess.Popen(["ssh","-T","-o","StrictHostKeyChecking=yes","-o","ServerAliveInterval=8",
        "-o","ServerAliveCountMax=2","-o","NumberOfPasswordPrompts=1",host,command],
        stdout=subprocess.PIPE)


def accept(j, obj):
    if obj.get("heartbeat"):
        j.append("go2","system.heartbeat","SSH 日志订阅在线",quiet=True)
        return
    text=obj["message"]
    severity=obj.get("severity","")+" "+text
    level="error" if ERROR.search(severity) else "warn" if WARN.search(severity) else "info"
    j.append("go2","system.log",text,level=level,module=obj["module"],log_file=obj.get("file"),
             history=obj.get("history",False),device_time=obj.get("stamp"))


def follow(j,host):
    code=base64.b64encode((ROOT/"dog_agent.py").read_bytes()).decode()
    with remote(host,"echo "+code+" | base64 -d | python3 -u -") as p:
        try:
            for raw in p.stdout:
                if raw.startswith(b"{"):
                    accept(j,json.loads(raw))
            raise RuntimeError("SSH 日志进程已退出，退出码 "+str(p.wait()))
        finally:
            if p.poll() is None:
                p.terminate()


if __name__=="__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("run")
    parser.add_argument("--ssh",default=device_host())
    args=parser.parse_args()
    j=live_run(args.run)
    try:
        follow(j,args.ssh)
    except KeyboardInterrupt:
        j.append("go2","system.disconnected","日志订阅已关闭",level="warn")
    except Exception as exc:
        j.append("go2","system.disconnected","日志订阅中断 · "+str(exc),level="error")
        raise
