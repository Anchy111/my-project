"""Memory tools operate on one task's observations. No paths, network or robot actions."""
from copy import deepcopy
import json

from nav_replay.events import SECRET, redact
from nav_replay.motion import estimate
from .tools import schema, unique


def tool_specs():
    tools = [
        schema("get_task_memory", "读取当前任务的目标、验收结论、冲突和模型笔记，不含图片"),
        schema("get_navigation_history", "按轮次查看本任务已校验的导航指令、模拟执行、停止及纠错记录"),
        schema("get_journey_summary", "读取已记录的相对运动、历史至当前帧的累计转角及净位移，单位米和度"),
        schema("get_keyframes", "列出本任务当前帧之前可读取的帧号和时间，不返回原图"),
        schema("get_frame", "按目录中的历史帧号取一张实拍图，图片随工具结果后的消息送达"),
        schema("write_memory", "记录一条简短的本任务观察，标记为模型笔记", text=300),
    ]
    tools[4]["function"]["parameters"].update(
        properties={"frame_id":dict(type="integer",minimum=1)},required=["frame_id"])
    return tools


SPECS = {t["function"]["name"]:t["function"]["parameters"] for t in tool_specs()}
KINDS = {
    "get_task_memory":{"goal","decision","conflict","note"},
    "get_navigation_history":{"instruction","execution","navigation","stop","correction"},
    "get_journey_summary":{"observation"},
    "get_keyframes":{"keyframes"},
}


def parse_args(call):
    if call.name not in SPECS:
        raise ValueError("未授权的工具")
    try:
        args = json.loads(call.arguments, object_pairs_hook=unique)
    except (ValueError, RecursionError):
        raise ValueError("无效工具参数") from None
    if not isinstance(args,dict) or args.keys() != SPECS[call.name]["properties"].keys():
        raise ValueError("工具参数不符")
    if "frame_id" in args and (type(args["frame_id"]) is not int or args["frame_id"] < 1):
        raise ValueError("帧号必须是正整数")
    if "text" in args:
        text = args["text"]
        if not isinstance(text,str) or not text.strip() or len(text)>300 or SECRET.search(text):
            raise ValueError("笔记无效")
    return args


def relative(rows, a, b):
    change = estimate([rows[i] for i in range(a,b+1)])
    return dict(from_frame=a,to_frame=b,forward_m=change.forward_m,left_m=change.left_m,
                yaw_change_deg=change.yaw_change_deg)


class MemoryTools:
    def __init__(self, manager, rows):
        self.manager, self.rows = manager, rows
        self.seen = set()
        self.current = None
        self.available = {}
        self.fetched = set()

    def index(self, frame, save):
        if frame != self.manager.frame or self.manager.state != "verifying":
            raise ValueError("尚未进入当前帧验收")
        first = self.current if self.current is not None else max(min(self.rows),frame-4)
        self.current = frame
        self.fetched = set()
        # These are preset historical slices, never the whole source archive.
        entries = []
        for i in range(first,frame):
            item = dict(frame_id=i, camera_stamp=self.rows[i]["camera_stamp"])
            entries.append(item)
        if entries:
            catalog = save("keyframes",dict(frames=entries), "archive")
            self.available.update({x["frame_id"]:catalog["id"] for x in entries})

    def execute(self, call, save):
        if self.manager.frame != self.current or self.manager.state != "verifying":
            raise ValueError("禁止访问旧任务或旧帧")
        if call.id in self.seen:
            raise ValueError("工具编号重复")
        self.seen.add(call.id)
        args = parse_args(call)
        name = call.name
        if name == "get_frame":
            i = args["frame_id"]
            if i not in self.available or i >= self.current:
                raise ValueError("帧未登记、非历史帧或超出本任务范围")
            if i in self.fetched or len(self.fetched)>=2:
                raise ValueError("重复读取或超过两张历史图上限")
            change = relative(self.rows,i,self.current)
            self.fetched.add(i)
            return dict(memory_ids=[self.available[i]], frame_id=i, change=change)
        if name == "write_memory":
            note = save("note",dict(text=redact(args["text"]),frame_id=self.current),"qwen")
            return dict(memory_ids=[], written=note["id"])
        records = [deepcopy(m) for m in self.manager.memory.entries if m["kind"] in KINDS[name]]
        result = dict(memory_ids=[m["id"] for m in records],records=records)
        if name == "get_journey_summary" and self.available:
            result["net_motion"] = relative(self.rows,min(self.available),self.current)
        return result
