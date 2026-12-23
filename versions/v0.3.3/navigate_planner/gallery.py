"""Static local HTML. Server strings are rendered only as escaped text."""

from html import escape

from .capture import records


def gallery(folder, stats):
    output = folder / "index.html"
    label = "本机模拟数据" if stats["simulated"] else "指定端口采集"
    with output.open("w", encoding="utf-8") as page:
        page.write("""<!doctype html><html lang="zh-CN"><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>VLN 推理帧回放</title>
<style>
body{font:16px/1.55 system-ui,sans-serif;color:#182d40;background:#f3f6f8;margin:4vw auto;width:92%;max-width:1180px}
h1{letter-spacing:-.04em;margin:0}header{margin-bottom:26px}small,summary{color:#48637a}
main{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(300px,100%),1fr));gap:18px}
article{padding:16px;background:white;border-radius:14px;overflow-wrap:anywhere}
img{width:100%;display:block;aspect-ratio:4/3;object-fit:contain;background:#eee;border-radius:7px;margin:10px 0}
b{color:#006753}summary{cursor:pointer}details{margin-top:12px}code{display:block}
</style><header><b>TRAJ5 · V0.3.1</b><h1>推理帧回放</h1>""")
        page.write(f"{label} · {stats['saved']} 帧 · 去重 {stats['duplicates']} 次"
                   f"<br><small>服务器缓存时间为 Unix 秒。轨迹点按 x、y、朝向排列。点击图片查看原图。</small></header><main>")
        for row in records(folder):
            d = row["decision"]
            image = row["image"]
            page.write(f'<article><b>#{row["frame_id"]:06d}</b> · <small>{row["ts"]}</small>'
                       f'<a href="{image}"><img loading="lazy" src="{image}" alt="推理帧"></a>'
                       f'<strong>{escape(row["instruction"])}</strong><p>')
            for key, name in (("stop_prob", "停止概率"), ("rem_est", "剩余距离估计"), ("mode", "模式")):
                page.write(f'{name}　{escape(str(d.get(key, "—")))}<br>')
            points = d.get("waypoints") or []
            page.write(f'</p><details><summary>轨迹点 · {len(points)}</summary>')
            for point in points:
                page.write(f"<code>{escape(str(point))}</code>")
            page.write("</details></article>")
        page.write("</main></html>")
    return output
