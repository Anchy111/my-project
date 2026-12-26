"""One-shot planar motion tools. Pure simulation, no robot or networking imports."""
from dataclasses import asdict, dataclass
import json
import math

from .tools import unique


@dataclass(frozen=True)
class Pose:
    x: float
    y: float
    yaw_deg: float

    def __post_init__(self):
        if not all(number(v) for v in (self.x,self.y,self.yaw_deg)):
            raise ValueError("位姿必须是有限数值")


def number(value):
    return type(value) in (int,float) and abs(value) < math.inf


@dataclass(frozen=True)
class Command:
    name: str
    amount: float
    reason: str


@dataclass(frozen=True)
class Limits:
    turn_deg: float
    forward_m: float

    def __post_init__(self):
        if (not number(self.turn_deg) or not 0 < self.turn_deg <= 180 or
                not number(self.forward_m) or self.forward_m <= 0):
            raise ValueError("运动范围配置无效")

    def specs(self):
        tools = []
        for name,desc,field,low,high in (
            ("turn_relative","原地相对转向，单位度，正为左转、负为右转，不能为零","angle_deg",-self.turn_deg,self.turn_deg),
            ("move_forward","沿当前机体朝向前进，单位米，必须大于零","distance_m",0,self.forward_m),
            ("stop_motion","停止模拟运动，位姿不变",None,0,0)):
            props = dict(reason=dict(type="string",description="简短中文可见依据",minLength=1,maxLength=300))
            if field:
                props[field] = dict(type="number",minimum=low,maximum=high)
            params = dict(type="object",properties=props,required=list(props),additionalProperties=False)
            tools.append(dict(type="function",function=dict(name=name,description=desc,parameters=params)))
        return tools

    def parse(self, call):
        try:
            args = json.loads(call.arguments,object_pairs_hook=unique)
        except (ValueError,RecursionError):
            raise ValueError("工具参数 JSON 无效或有重复字段") from None
        spec = next((t["function"] for t in self.specs() if t["function"]["name"]==call.name),None)
        if not spec or not isinstance(args,dict) or set(args)!=set(spec["parameters"]["required"]):
            raise ValueError("未知工具或参数字段不匹配")
        command = Command(call.name,args.get("angle_deg",args.get("distance_m",0)),args["reason"])
        self.validate(command)
        return command

    def validate(self, cmd):
        if not isinstance(cmd.reason,str) or not 0<len(cmd.reason.strip())<=300:
            raise ValueError("缺少有效动作依据")
        n = cmd.amount
        if not number(n) or not (
                (cmd.name=="turn_relative" and 0<abs(n)<=self.turn_deg) or
                (cmd.name=="move_forward" and 0<n<=self.forward_m) or
                (cmd.name=="stop_motion" and n==0)):
            raise ValueError("动作或幅度超出模拟接口范围")


class SimulatedMotion:
    """Synchronous relative commands with per-session idempotency by operation ID."""
    def __init__(self, pose, limits):
        self.pose = pose
        self.limits = limits
        self.done = {}

    def execute(self, operation_id, command):
        if not isinstance(operation_id,str) or not operation_id.strip():
            raise ValueError("缺少操作编号")
        self.limits.validate(command)
        if operation_id in self.done:
            prior,before,after = self.done[operation_id]
            if prior != command:
                raise ValueError("同一操作编号对应不同命令")
        else:
            before = after = self.pose
            if command.name=="turn_relative":
                after = Pose(before.x,before.y,(before.yaw_deg+command.amount+180)%360-180)
            elif command.name=="move_forward":
                a = math.radians(before.yaw_deg)
                after = Pose(before.x+command.amount*math.cos(a),before.y+command.amount*math.sin(a),before.yaw_deg)
            self.pose = after
            self.done[operation_id] = command,before,after
        return dict(operation_id=operation_id,tool=command.name,before=asdict(before),
                    after=asdict(after),status="simulated_stop" if command.name=="stop_motion" else "simulated",
                    simulation=True,motion_sent=False,new_observation=False)

