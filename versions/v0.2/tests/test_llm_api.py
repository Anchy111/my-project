import json
import unittest
from unittest.mock import patch

from navigate_planner import llm_api


@patch("navigate_planner.llm_api.dotenv_values", return_value={})
@patch("navigate_planner.llm_api.requests.post")
class QwenTests(unittest.TestCase):
    @patch.dict("os.environ", {}, clear=True)
    def test_missing_key(self, post, env):
        with self.assertRaises(ValueError):
            llm_api.chat([])
        post.assert_not_called()

    @patch.dict("os.environ", {"DASHSCOPE_API_KEY": "test-only"}, clear=True)
    def test_request(self, post, env):
        response = post.return_value
        response.status_code = 200
        response.json.return_value = {"choices": [{"message": {"content": "ok"}}]}
        message, _ = llm_api.chat([{"role": "user", "content": "hello"}])
        self.assertEqual(message["content"], "ok")
        self.assertEqual(post.call_args.kwargs["json"]["model"], "qwen3.8-flash")
        self.assertFalse(post.call_args.kwargs["allow_redirects"])
        self.assertNotIn("test-only", json.dumps(post.call_args.kwargs["json"]))

    @patch.dict("os.environ", {"DASHSCOPE_API_KEY": "test-only"}, clear=True)
    def test_response_error_is_sanitized(self, post, env):
        post.return_value.status_code = 401
        post.return_value.text = "test-only"
        with self.assertRaisesRegex(ValueError, "401") as err:
            llm_api.chat([])
        self.assertNotIn("test-only", str(err.exception))
