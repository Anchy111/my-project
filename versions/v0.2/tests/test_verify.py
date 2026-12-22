import io
import unittest
from unittest.mock import Mock

from PIL import Image

from navigate_planner.verify import prepare, validate_reply, Verdict


class VerificationTest(unittest.TestCase):
    def setUp(self):
        buf = io.BytesIO()
        Image.new("RGB", (32, 24)).save(buf, "PNG")
        self.image = Mock()
        self.image.read_bytes.return_value = buf.getvalue()
        self.request = prepare(self.image, "停在 302 门外", "曾经过 301")
        self.reply = {"frame_sha256": self.request["frame"]["sha256"],
                      "verdict": "UNCERTAIN", "observation": "门牌模糊"}

    def test_input(self):
        self.assertEqual(self.request["frame"]["width"], 32)
        self.assertEqual(validate_reply(self.request, self.reply), Verdict.UNCERTAIN)

    def test_invalid_image(self):
        self.image.read_bytes.return_value = b"damaged"
        with self.assertRaises(OSError):
            prepare(self.image, "目标")

    def test_unrelated_frame(self):
        with self.assertRaises(ValueError):
            validate_reply(self.request, dict(self.reply, frame_sha256="other"))

    def test_correction_only_for_wrong_destination(self):
        with self.assertRaises(ValueError):
            validate_reply(self.request, dict(self.reply, next_instruction="返回"))
        self.reply.update(verdict="INCORRECT", observation="当前 303")
        with self.assertRaises(ValueError):
            validate_reply(self.request, self.reply)
        self.reply["next_instruction"] = "回到 302 门外"
        with self.assertRaises(ValueError):
            validate_reply(self.request, self.reply)
        self.reply["next_instruction"] = "return to room 302, stop outside the door"
        self.assertEqual(validate_reply(self.request, self.reply), Verdict.INCORRECT)
