import json
import unittest

from nav_planner.correction import check_correction
from nav_planner.loop import configuration
from test_loop import setup

OLD = "go to the brown wooden door and stop before entering it"
TURN = "turn slightly left, approach the brown wooden door and stop before entering it"


def experiment(text):
    run = setup([.7]*8)
    run.cfg = configuration(True)
    fake = run.client.transport
    def transport(body,timeout):
        packet = json.loads(body["messages"][1]["content"][0]["text"])
        if "comparison" in packet["task_memory"]:
            result = dict(instruction=text,reason="target left")
            return dict(choices=[dict(finish_reason="stop",message=dict(role="assistant",content=json.dumps(result)))])
        return fake(body,timeout)
    run.client.transport = transport
    return run


class CorrectionTests(unittest.TestCase):
    def test_goal_constraints(self):
        for value in (None,OLD,OLD.upper()+".",TURN.replace("brown","red"),
                      TURN.replace("before entering it","inside"),TURN+" and enter",
                      "turn left, go to the blue chair",TURN+"\nstop", "左转"):
            with self.subTest(value=value),self.assertRaises(ValueError):
                check_correction(value,OLD)
        self.assertEqual(check_correction(TURN,OLD),TURN)
        self.assertEqual(check_correction("turn right, "+OLD,OLD),"turn right, "+OLD)
        with self.assertRaises(ValueError):
            check_correction(TURN.replace("slightly left","left slightly"),TURN)

    def test_visual_input_and_dispatch(self):
        run = experiment(TURN)
        self.assertEqual(run.play(),["unresolved"]*2)
        requests = [e["payload"] for e in run.run.events if e["type"]=="model.prepared"
                    and e["payload"]["phase"]=="planner"]
        self.assertEqual([p["frames"] for p in requests],[[89,86],[97,94]])
        for p in requests:
            parts = p["body"]["messages"][1]["content"]
            packet = json.loads(parts[0]["text"])
            self.assertNotIn("allowed",packet)
            memory = packet["task_memory"]
            self.assertEqual(memory["comparison"]["from_frame"],p["frames"][1])
            self.assertIn("yaw_change_deg",memory["comparison"])
            self.assertIn(OLD,[r["data"].get("instruction") for r in memory["records"]])
            self.assertEqual(sum(c["type"]=="image_url" for c in parts),2)
        self.assertEqual([e["payload"]["instruction"] for e in run.run.events
                          if e["type"]=="navigation.sent" and e["round_id"]==2],[TURN]*4)

    def test_bad_target_never_sent(self):
        run = experiment("turn left, go to the blue chair")
        self.assertEqual(run.play(),["blocked"]*2)
        self.assertEqual([e["payload"]["passed"] for e in run.run.events
                          if e["type"]=="correction.checked"],[False,False])
        self.assertFalse(any(e["type"]=="navigation.sent" and e["round_id"]==2 for e in run.run.events))

    def test_connector_preserves_target_and_action(self):
        raw = "turn left and "+OLD
        run = experiment(raw)
        self.assertEqual(run.play(),["unresolved"]*2)
        accepted = "turn left, "+OLD
        self.assertEqual(check_correction(raw,OLD),accepted)
        for bad in ("turn left and enter the room and "+OLD,
                    "turn right and go to the blue chair and stop before entering it",
                    "turn left and "+OLD+" and open it"):
            with self.assertRaises(ValueError):
                check_correction(bad,OLD)
        with self.assertRaises(ValueError):
            check_correction(raw,accepted)
        sent = [e["payload"]["instruction"] for e in run.run.events
                if e["type"]=="navigation.sent" and e["round_id"]==2]
        self.assertEqual(sent,[accepted]*4)

