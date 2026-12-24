"""Stage 6. Only the current JPEG and relative odometry can enter verification."""
import json
from nav_replay.motion import estimate
from nav_replay.review import restore
from .endpoint import Endpoint, fresh_motion, validate_answer


def previous_answers(path, archive, model):
    """Only replay real responses paired with identical requests and unchanged JPEGs."""
    run = restore([path])["endpoint"]
    start = run.events[0]["payload"]
    if (start.get("assessment") != "visual_attributes" or start["model"] != model
            or start["archive"] != archive.run_id or start["supervision"] is not False):
        raise ValueError("不同实验或模型不可复用")
    # Original exported images bind the journal to the exact bytes used at inference.
    page = path.with_name("index.html").read_text(encoding="utf8")
    saved, _ = json.JSONDecoder().raw_decode(page.split("const local=", 1)[1])
    if saved["events"] != run.events or any(saved["images"][str(i)] != archive.images[i] for i in run.images):
        raise ValueError("历史图像或事件已变化")
    prior = {}
    for request, response in zip(run.events, run.events[1:]):
        phase = request["type"].split(".")[0]
        if (phase in ("planner", "verifier") and request["type"] == phase+".requested"
                and response["type"] == phase+".completed" and response["source"] in ("qwen","qwen_replay")
                and request["correlation_id"] == response["correlation_id"]):
            prior[json.dumps([phase, request["payload"]], sort_keys=True, ensure_ascii=False)] = response
    return prior


def relative_fields(motion):
    return dict(forward_m=motion.forward_m, left_m=motion.left_m,
                yaw_change_deg=motion.yaw_change_deg)


def visual_decision(answer, frame, target):
    validate_answer(answer, frame)
    identity, proximity = answer.get("identity"), answer.get("proximity")
    if identity not in ("MATCH", "MISMATCH", "UNKNOWN") or proximity not in ("AT_DOOR", "DISTANT", "UNKNOWN"):
        raise ValueError("缺少有效门型或相对远近判断")
    required = {"brown_wood":"YES", "leaves":"ONE", "glass_strip":"YES"} if target == "single" else {
        "brown_wood":"YES", "leaves":"TWO", "paired_handles":"YES"}
    for field in ("brown_wood","glass_strip","paired_handles"):
        if answer.get(field) not in ("YES","NO","UNKNOWN"):
            raise ValueError("门的可见特征字段不完整")
    if answer.get("leaves") not in ("ONE","TWO","UNKNOWN") or answer.get("approach") not in (
            "THRESHOLD","AISLE","UNKNOWN"):
        raise ValueError("门扇或门前通道字段无效")
    if answer["leaves"] == "UNKNOWN":
        return "NEED_EVIDENCE"
    if any(answer[k] not in ("UNKNOWN", expected) for k, expected in required.items()):
        return "WRONG_TARGET"
    if any(answer[k] == "UNKNOWN" for k in required):
        return "NEED_EVIDENCE"
    verdict = answer["verdict"]
    if identity == "MATCH" and answer["outside"]:
        if verdict == "ARRIVED" and proximity == "AT_DOOR" and answer["approach"] == "THRESHOLD":
            return verdict
        if verdict == "TOO_FAR" and proximity == "DISTANT" and answer["approach"] == "AISLE":
            return verdict
    return "NEED_EVIDENCE"


class VisualEndpoint(Endpoint):
    mode = "visual_attributes"

    def goal(self, target):
        return self.cfg["goals"][target]

    def verify(self, target, frame, stop, previous, history):
        current = fresh_motion(self.rows, frame, stop, self.operation, previous)
        # Keep a short movement trend without sending earlier images or absolute poses.
        start = max(min(self.rows), frame-4, previous)
        trend = estimate([self.rows[i] for i in range(start, frame+1)])
        context = dict(goal=self.goal(target), frame_id=frame, motion=relative_fields(current),
                       recent_motion=dict(intervals=frame-start, **relative_fields(trend)),
                       history=history)
        self.run.images[frame] = self.archive.images[frame]
        self.emit("archive", "evidence.received", dict(**context, frames=[frame],
                  archive=self.archive.run_id, camera_stamp=self.rows[frame]["camera_stamp"]))
        result = self.ask("verifier", self.cfg["verify"], context, [("当前验收",frame)])
        verdict = visual_decision(result, frame, target)
        conflict = None
        if verdict == "ARRIVED" and history and history[-1]["verdict"] == "TOO_FAR":
            change = estimate([self.rows[i] for i in range(previous, frame+1)])
            if change.motion != "FORWARD":
                conflict = "上轮判远，但两次验收之间未观察到明确前进，无法确认已接近目标。"
                verdict = "NEED_EVIDENCE"
                self.emit("manager", "verification.conflict",
                          dict(reason=conflict, frames=[previous, frame], change=relative_fields(change)))
        summary = dict(frame_id=frame, verdict=verdict, identity=result["identity"],
                       proximity=result["proximity"], outside=result["outside"], reason=conflict or result["reason"],
                       observed={k:result[k] for k in ("brown_wood","leaves","glass_strip","paired_handles","approach")})
        self.emit("manager","verification.decided",dict(**summary, model_verdict=result["verdict"]))
        return summary
