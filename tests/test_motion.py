import unittest

from nav_replay.events import Recording
from nav_replay.motion import analyze, classify, estimate


def sample(i, yaw=0, x=0, y=0):
    return dict(frame_id=i, camera_stamp=i, epoch=0, segment=1, reference=["odom","base"],
                reason="estimated", gap_ms=10, pose=dict(x=x, y=y, yaw=yaw))


def recording():
    run = Recording("sync")
    for i in range(1, 4):
        run.emit("go2", "evidence.received", sample(i, x=i))
        run.images[i] = f"photo-{i}"
    return run


class MotionTests(unittest.TestCase):
    def test_rotation_and_translation(self):
        m = estimate([sample(1, 90), sample(2, 91, 0.1, -0.3)])
        self.assertEqual((m.motion, m.forward_m, m.left_m), ("BACKWARD", -.3, -.1))

    def test_wrap(self):
        self.assertEqual(estimate([sample(1, 179), sample(2, -179)]).yaw_change_deg, 2)
        m = estimate([sample(1), sample(2, 95), sample(3, -179)])
        self.assertEqual((m.yaw_change_deg, m.motion), (181, "UTURN"))

    def test_thresholds(self):
        for x, y, angle, expected in [(0,0,150,"UTURN"), (0,0,-35,"RIGHT"),
                                      (0,0,35,"LEFT"), (.049,0,0,"STILL"),
                                      (.05,0,0,"FORWARD"), (0,.1,0,"SIDEWAYS")]:
            self.assertEqual(classify(x, y, angle), expected)

    def test_invalid_data(self):
        for patch in [dict(reason="odom_gap"), dict(gap_ms=51), dict(camera_stamp=1),
                      dict(camera_stamp=5), dict(segment=2), dict(epoch=1), dict(frame_id=3),
                      dict(reference=["map","base"]), dict(pose=None), dict(gap_ms=float("nan"))]:
            with self.subTest(patch=patch), self.assertRaises(ValueError):
                estimate([sample(1), sample(2) | patch])

    def test_failure_visible_without_mutation(self):
        run = recording()
        run.events[1]["payload"]["pose"] = None
        result = analyze(run)
        self.assertEqual([e["type"] for e in result.events], ["motion.failed"]*2)
        self.assertNotIn("motion", run.events[1]["payload"])
        self.assertEqual(result.events[0]["payload"]["motion"], "UNKNOWN")

    def test_window_uses_last_pair_and_checks_images(self):
        run = recording()
        comparison = Recording("ab", images=run.images.copy())
        comparison.emit("pc", "evidence.received", dict(frames=[1,2,3]))
        event = analyze(run, comparison).events[0]
        self.assertEqual(event["payload"]["frames"], [2,3])
        self.assertEqual(event["payload"]["forward_m"], 1)
        comparison.images[1] = "unrelated"
        with self.assertRaises(ValueError):
            analyze(run, comparison)
