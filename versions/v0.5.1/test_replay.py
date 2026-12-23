import unittest
from unittest.mock import Mock,patch
from replay import execute,validate,run
import json


class ReplayTest(unittest.TestCase):
    def test_scope(self):
        for args in [{"ids":[7]},{"ids":[True]},{"ids":[1,1]},{"path":"private"}]:
            with self.assertRaises(ValueError):
                execute("get_frames",args,{1:None},[])
        with self.assertRaises(ValueError):
            execute("move",{}, {}, [])

    def test_evidence(self):
        with self.assertRaises(ValueError):
            validate(dict(verdict="CORRECT",observation="x",evidence_frames=[8]),[1,2])

    @patch("replay.evidence")
    def test_order(self,source):
        source.return_value={i:({"instruction":"Stop.","mode":0,"stop_prob":.7},"image/jpeg",b"test") for i in range(1,7)}
        def ask(messages,tools=None,structured=False):
            if tools:
                spec=tools[0]["function"]
                props=spec["parameters"]["properties"]
                args={"ids":props["ids"]["items"]["enum"]} if props else {}
                fn=dict(name=spec["name"],arguments=json.dumps(args))
                return {"tool_calls":[dict(id="call",type="function",function=fn)]},{}
            if len(messages)==2:
                return {"content":'{"instruction":"Stop."}'},{}
            self.assertEqual(len([p for p in messages[-1]["content"] if p["type"]=="image_url"]),6)
            return {"content":'{"verdict":"UNCERTAIN","observation":"test","evidence_frames":[6]}'},{}
        j=Mock()
        run(j,"test",ask)
        self.assertEqual(len([c for c in j.append.call_args_list if c.args[1]=="tool.completed"]),3)
        self.assertFalse(j.append.call_args.kwargs["stop_confirmed"])
        self.assertIsNone(j.append.call_args.kwargs["task_success"])
