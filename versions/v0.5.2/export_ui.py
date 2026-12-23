"""Export a local, self-contained replay without credentials or external services."""
import base64
import hashlib
from html import escape
import json
from pathlib import Path
import sys

ROOT=Path(__file__).resolve().parent
sys.path.insert(0,str(ROOT.parent/"v0.5.0"))
from journal import Journal


def export(j):
    events=[]
    images={}
    while page:=j.events(len(events),200):
        for e in page:
            if e["sequence"]!=len(events)+1:
                raise ValueError("日志序号错误")
            p=e["payload"]
            if e["type"]=="navigation.progress":
                i=p["frame_id"]
                mime,raw=j.frame(i)
                if i!=len(images)+1 or i!=p["index"] or hashlib.sha256(raw).hexdigest()!=p["sha256"]:
                    raise ValueError("帧校验失败")
                images[i]="data:image/jpeg;base64,"+base64.b64encode(raw).decode()
            if any(f not in images for f in p.get("frames",[])):
                raise ValueError("证据引用异常")
            events.append(e)
    if not images:
        raise ValueError("无已记录照片")
    data=json.dumps(dict(events=events,images=images),ensure_ascii=False,allow_nan=False).replace("<",r"\u003c")
    stop=next((e["payload"]["index"] for e in events if e["type"]=="stop.recorded"),1)
    preview=['<main style="max-width:900px"><h1>Go2 · 监督回放静态预览</h1>',
             '<p>如需播放和切换图片，请用 Edge 打开本地 HTML 文件。</p>',
             f'<h2>第 {stop} 帧 · 共 {len(images)} 帧</h2>',
             f'<img style="max-width:640px" src="{images[stop]}" alt="第 {stop} 帧">']
    for e in events:
        if e["type"]=="verifier.completed":
            p=e["payload"]
            preview.append(f'<article>第 {p["index"]} 帧 · {escape(p["stage"])} · {escape(p["verdict"])}<p>{escape(p["message"])}</p></article>')
    preview.append("</main>")
    template=(ROOT/"replay_template.html.in").read_text(encoding="utf8")
    html=template.replace("/*RUN*/",data).replace("<!--PREVIEW-->","".join(preview))
    path=j.path.with_suffix(".html")
    path.write_text(html,encoding="utf8")
    latest=path.with_name("latest.html")
    temp=path.with_suffix(".tmp")
    temp.write_text(html,encoding="utf8")
    temp.replace(latest)
    return path


if __name__=="__main__":
    path=Path(sys.argv[1]).resolve()
    if not path.is_file() or path.suffix!=".db" or path.parent!=ROOT/"runs":
        raise SystemExit("请选择本版 runs 下的数据库")
    print(export(Journal(path)))
