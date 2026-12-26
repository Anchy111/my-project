import json
import unittest
from nav_planner.task_memory import TaskManager

from nav_planner.loop import configuration
from nav_replay.report import render
from test_loop import setup
from test_retrieval import call,tool_reply


def run_choice(actions,verdict="TOO_FAR"):
    loop = setup([.8]*8,verdict)
    loop.cfg = configuration(motion_choice=True)
    original = loop.client.transport
    def answer(body,timeout):
        if any(t["function"]["name"]=="restart_navigation" for t in body.get("tools",[])):
            return tool_reply(*actions.pop(0))
        if len(body["messages"])>2 and body["messages"][-2]["role"]=="tool":
            return dict(choices=[dict(finish_reason="stop",message=dict(role="assistant",content='{"reason":"ok"}'))])
        return original(body,timeout)
    loop.client.transport=answer
    return loop,loop.play()


def events(loop,kind):
    return [e for e in loop.run.events if e["type"]==kind]


class RecoveryTests(unittest.TestCase):
    def test_old_operation_cannot_trigger_motion(self):
        manager=TaskManager("t")
        manager.state="replanned"
        manager.operation="current"
        manager.operations.add("current")
        manager.frame=4
        with self.assertRaises(ValueError):
            manager.apply("t","motion.requested",dict(frame_id=4,simulation=True,parent_operation="old"),
                          seq=10,source="manager",round_id=1,operation="m",correlation="c")
        self.assertEqual(manager.operation,"current")
        self.assertEqual(manager.state,"replanned")

    def test_two_independent_paths(self):
        text="approach the brown wooden door and stop before entering it"
        loop,results=run_choice([[call("a","restart_navigation",reason="test",instruction=text)],
                                 [call("b","turn_relative",angle_deg=15,reason="test")]])
        self.assertEqual(results,["unresolved","awaiting_observation"])
        sent=events(loop,"navigation.sent")
        self.assertEqual(len(sent),6)
        self.assertTrue(sent[2]["payload"]["reset"])
        self.assertEqual(sent[2]["payload"]["instruction"],text)
        self.assertEqual(len(events(loop,"verification.decided")),3)
        motion=events(loop,"motion.completed")[0]
        self.assertEqual(motion["payload"]["result"]["after"]["yaw_deg"],15)
        self.assertNotEqual(motion["operation_id"],sent[-1]["operation_id"])
        self.assertFalse(events(loop,"task.completed"))
        prepared=events(loop,"model.prepared")
        self.assertEqual([e["payload"]["frames"] for e in prepared if e["payload"]["phase"]=="planner"],
                         [[89,86],[97,94]])
        for event in prepared:
            p=event["payload"]
            if p["phase"]=="feedback":
                self.assertNotIn("tools",p["body"])
                self.assertEqual(p["body"]["messages"][-2]["role"],"tool")
            if p["phase"]=="planner":
                self.assertNotIn("waypoints",json.dumps(p["body"]))
                self.assertEqual(len(p["body"]["tools"]),4)
        self.assertIn("motion_choice",render({"endpoint":loop.run}))

    def test_forward_and_stop(self):
        loop,result=run_choice([[call("a","move_forward",distance_m=.12,reason="test")],
                                [call("b","stop_motion",reason="test")]])
        self.assertEqual(result,["awaiting_observation","stopped"])
        a,b=[e["payload"]["result"] for e in events(loop,"motion.completed")]
        self.assertEqual(a["after"]["x"],.12)
        self.assertEqual(b["before"],b["after"])
        self.assertFalse(a["motion_sent"] or b["new_observation"])

    def test_unknown_or_multiple_never_execute(self):
        c=call("a","move_forward",distance_m=.1,reason="test")
        loop,result=run_choice([[c,c],[call("b","unknown",reason="test")]])
        self.assertEqual(result,["blocked","blocked"])
        self.assertFalse(events(loop,"motion.requested"))
        self.assertEqual(len(events(loop,"navigation.started")),2)

    def test_out_of_bounds_and_goal_drift(self):
        loop,result=run_choice([[call("a","turn_relative",angle_deg=90,reason="test")],
             [call("b","restart_navigation",reason="test",instruction="go to the blue chair")]])
        self.assertEqual(result,["blocked","blocked"])
        self.assertFalse(events(loop,"motion.requested"))
        self.assertEqual(len(events(loop,"navigation.started")),2)

    def test_hold_and_evidence(self):
        loop,result=run_choice([[],[]])
        self.assertEqual(result,["held","held"])
        loop,result=run_choice([],"NEED_EVIDENCE")
        self.assertEqual(result,["insufficient"]*2)
        self.assertFalse(events(loop,"planner.requested"))

