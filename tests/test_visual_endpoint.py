import io
import json
import unittest

from nav_planner.qwen import Qwen
from nav_planner.visual_endpoint import VisualEndpoint, visual_decision
from nav_replay.sources import ROOT
from test_endpoint import fixture, mock_api


def answer(frame=90, **updates):
    return dict(frame_id=frame, identity="MATCH", proximity="AT_DOOR",
                brown_wood="YES", leaves="ONE", glass_strip="YES", paired_handles="NO", approach="THRESHOLD",
                outside=True, verdict="ARRIVED", reason="test") | updates


class VisualTests(unittest.TestCase):
    def test_conflicts_require_evidence(self):
        for changes in (dict(outside=False),dict(identity="UNKNOWN"),dict(proximity="DISTANT"),
                        dict(verdict="WRONG_TARGET"),dict(verdict="TOO_FAR")):
            self.assertEqual(visual_decision(answer(**changes),90,"single"),"NEED_EVIDENCE")
        with self.assertRaises(ValueError):
            visual_decision(answer(identity="invalid"),90,"single")
        with self.assertRaises(ValueError):
            visual_decision(answer(),91,"single")

    def test_observations_override_false_arrival(self):
        self.assertEqual(visual_decision(answer(),90,"double"),"WRONG_TARGET")
        self.assertEqual(visual_decision(answer(approach="AISLE"),90,"single"),"NEED_EVIDENCE")
        self.assertEqual(visual_decision(answer(leaves="UNKNOWN"),90,"double"),"NEED_EVIDENCE")
        self.assertEqual(visual_decision(answer(leaves="TWO",paired_handles="YES"),90,"double"),"ARRIVED")

    def test_visual_too_far_without_coordinates(self):
        self.assertEqual(visual_decision(answer(verdict="TOO_FAR",proximity="DISTANT",approach="AISLE"),90,"single"),"TOO_FAR")

    def test_single_image_and_no_position_leak(self):
        records = []
        archive = fixture()
        config = json.loads((ROOT/"versions/v0.6.1/visual_endpoint.json").read_text(encoding="utf8"))

        def api(body, timeout):
            records.append(json.loads(json.dumps(body)))
            content = body["messages"][1]["content"]
            request = json.loads(content[0]["text"])
            if "allowed" in request:
                self.assertEqual(len(content),1)
                return mock_api(body, timeout)
            i = request["frame_id"]
            self.assertEqual([p["image_url"]["url"] for p in content if p["type"]=="image_url"],
                             [archive.images[i]])
            self.assertEqual(set(request),{"frame_id","goal","history","motion","recent_motion"})
            self.assertNotIn("参考", request["goal"])
            self.assertEqual(set(request["motion"]),{"forward_m","left_m","yaw_change_deg"})
            self.assertEqual(set(request["recent_motion"]),set(request["motion"])|{"intervals"})
            if i in (89,90,116,144):
                self.assertFalse(request["history"])
            changes = {}
            if i in (89,92):
                changes = dict(identity="MISMATCH",verdict="WRONG_TARGET")
            elif i in (116,117):
                changes = dict(identity="UNKNOWN",verdict="NEED_EVIDENCE")
            elif i == 144:
                changes = dict(proximity="DISTANT",verdict="TOO_FAR",approach="AISLE")
            msg = dict(role="assistant",content=json.dumps(answer(i,**changes)))
            return dict(choices=[dict(finish_reason="stop",message=msg)])

        s = VisualEndpoint(Qwen("test",5,api),archive,io.StringIO(),config)
        self.assertEqual(s.play(),["accepted","unresolved","insufficient","insufficient"])
        conflicts = [e for e in s.run.events if e["type"]=="verification.conflict"]
        self.assertEqual([e["payload"]["frames"] for e in conflicts],[[144,148]])
        self.assertFalse(s.run.events[0]["payload"]["supervision"])
        self.assertEqual(len(records),9)
        self.assertNotIn(86,s.run.images)
        for rec in records:
            for field in ("tolerance_m","reference","offset_m","yaw_deg","pose","camera_stamp"):
                self.assertNotIn(field,json.dumps(rec))

        # A real change in the synthetic odometry should permit a fresh positive assessment.
        for event in archive.events:
            if event["payload"]["frame_id"] >= 145:
                event["payload"]["pose"]["x"] += .2
        config["cases"] = config["cases"][2:3]
        moved = VisualEndpoint(Qwen("test",5,api), archive, io.StringIO(), config)
        self.assertEqual(moved.play(), ["accepted"])

    def test_recheck_cannot_go_online(self):
        from nav_planner.acceptance import offline_only
        from nav_planner.qwen import ModelError
        with self.assertRaises(ModelError):
            Qwen("test", 10, offline_only).chat([])

    def test_unconfirmed_stop_prevents_request(self):
        archive = fixture()
        archive.events[3]["payload"]["pose"]["x"] = 2
        config = json.loads((ROOT/"versions/v0.6.1/visual_endpoint.json").read_text(encoding="utf8"))
        config["cases"] = config["cases"][:1]
        s = VisualEndpoint(Qwen("test",5,lambda *a:self.fail()),archive,io.StringIO(),config)
        self.assertEqual(s.play(),["blocked"])
