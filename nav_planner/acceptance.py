"""Run the four fixed endpoint fixtures with paid Qwen and no robot bindings."""
import argparse
import json
from threading import Event
from uuid import uuid4

from nav_replay.preview import start, stream_publisher
from nav_replay.report import export
from nav_replay.sources import ROOT, load
from .endpoint import Endpoint
from .visual_endpoint import VisualEndpoint
from .managed import ManagedEndpoint
from .retrieval import RetrievalEndpoint
from .qwen import Qwen, ModelError


def offline_only(body, timeout):
    raise ModelError("没有完全匹配的历史响应，离线复核不访问网络")


def main():
    parser = argparse.ArgumentParser(description="仅终点验收，模拟 VLN")
    parser.add_argument("--online", action="store_true")
    parser.add_argument("--allow-upload", action="store_true")
    parser.add_argument("--serve", type=int)
    parser.add_argument("--open", action="store_true")
    parser.add_argument("--visual", action="store_true", help="第六阶段，当前单图和相对运动，无参考图或目标坐标")
    parser.add_argument("--memory", action="store_true", help="第七阶段，统一任务管理和短期记忆")
    parser.add_argument("--retrieve", action="store_true", help="第八阶段，验收时由模型自主检索本任务记忆")
    parser.add_argument("--case", choices=list("ABCD"), help="仅重跑指定独立场景")
    parser.add_argument("--resume", help="复用指定第六阶段日志中完全相同的请求，只补缺失回复")
    parser.add_argument("--recheck", help="完全离线，按当前规则复核原始第六阶段记录")
    args = parser.parse_args()
    if args.retrieve:
        args.memory = True
    if args.memory:
        if args.resume or args.recheck:
            parser.error("第七阶段使用独立的新会话，历史记录用 nav_replay.review 回放")
        args.visual = True
    if args.recheck:
        if args.online or args.allow_upload or args.resume:
            parser.error("离线复核禁止同时使用在线选项")
        args.visual, args.resume = True, args.recheck
    elif not (args.online and args.allow_upload):
        parser.error("向百炼发送终点证据需要 --online --allow-upload")
    base = ROOT/"versions/v0.6.1"
    filename = "visual_endpoint.json" if args.visual else "endpoint.json"
    cfg = json.loads((base/filename).read_text(encoding="utf8"))
    if args.memory:
        cfg.update(json.loads((base/"memory.json").read_text(encoding="utf8")))
    if args.retrieve:
        cfg.update(json.loads((base/"retrieval.json").read_text(encoding="utf8")))
    api = json.loads((base/"planner.json").read_text(encoding="utf8"))
    if (len(cfg["cases"]) != 4 or (not args.visual and not 0 < cfg["tolerance_m"] <= .2)
            or any(len(c["frames"]) != 2 for c in cfg["cases"])):
        parser.error("限四个双帧场景，停点容差须在 0 到 0.2 m 之间")
    archive = load("sync")
    # Adjacent frames are valid for supplementary evidence. Only a restart needs a new stop marker.
    if args.visual and any(c["frames"][1] <= c["frames"][0] for c in cfg["cases"]):
        parser.error("验收帧号必须递增")
    if args.case:
        if not args.retrieve:
            parser.error("--case 仅配合 --retrieve")
        cfg["cases"] = [cfg["cases"]["ABCD".index(args.case)]]
    prior = {}
    if args.resume:
        from .visual_endpoint import previous_answers
        if not args.visual:
            parser.error("--resume 仅适用于第六阶段")
        root = (ROOT/"runs/v0.6.1").resolve()
        path = (root/args.resume/"events.jsonl").resolve()
        if path.parent.parent != root:
            parser.error("需要本版本的实验编号")
        prior = previous_answers(path, archive, api["model"])
    folder = ROOT/"runs/v0.6.1"/uuid4().hex[:12]
    folder.mkdir(parents=True)
    print(folder, flush=True)
    server = start(args.serve) if args.serve is not None else None
    template = "memory.html" if args.memory else "endpoint.html"
    publish = stream_publisher(server, template) if server else None
    if server and args.open:
        import webbrowser
        webbrowser.open(f"http://127.0.0.1:{server.server_port}/")
    with (folder/"events.jsonl").open("x",encoding="utf8") as journal:
        runner = ManagedEndpoint if args.memory else (VisualEndpoint if args.visual else Endpoint)
        if args.retrieve:
            runner = RetrievalEndpoint
        client = (Qwen(api["model"],api["timeout"],offline_only) if args.recheck
                  else Qwen(api["model"],api["timeout"]))
        experiment = runner(client,archive,journal,cfg,publish)
        experiment.prior = prior
        results = experiment.play()
    print(results, export({"endpoint":experiment.run}, folder=folder), flush=True)
    if server:
        try:
            Event().wait()
        except KeyboardInterrupt:
            server.shutdown()
            server.server_close()
    return int("blocked" in results)


if __name__ == "__main__":
    raise SystemExit(main())
