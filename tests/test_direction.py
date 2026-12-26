import hashlib
import io
import json
import math
import unittest

from nav_planner.direction import audit,compare,config,interpretation,project,Traj5
from nav_replay.events import Recording
from nav_replay.report import render
from test_shadow import Service,JPEG


class Geometry(Service):
    def __call__(self,path,body=None,mime=None):
        result = super().__call__(path,body,mime)
        if path=="/navigate":
            meta = json.loads(body.split(b"\r\n\r\n")[1].split(b"\r\n")[0])
            self.frame["instruction"] = meta["instruction"]
            result.update(d=[1]*5,phi=[0]*5,psi=[.1]*5)
            self.frame["decision"] = result.copy()
        return result


class DirectionTests(unittest.TestCase):
    def setUp(self):
        self.cfg=config()
        self.cfg["sha256"]=hashlib.sha256(JPEG).hexdigest()
        self.pose=dict(x=2,y=3,yaw=90)

    def test_transform(self):
        x,y,a = project([1,2,math.pi*.75],self.pose)
        self.assertAlmostEqual(x,0)
        self.assertAlmostEqual(y,4)
        self.assertAlmostEqual(a,-.75*math.pi)
        result=dict(waypoints=[[0,1,.5]]*5,d=[1]*5,phi=[math.pi/2]*5,psi=[.5]*5)
        check=audit(result,self.pose,self.cfg["client"])
        for key in ("polar_error_m","inverse_error_m","psi_error_rad","inverse_yaw_rad"):
            self.assertLess(check[key],1e-12)
        result["phi"][1]*=-1
        self.assertGreater(audit(result,self.pose,self.cfg["client"])["polar_error_m"],1.9)

    def test_branch(self):
        cfg=self.cfg["client"]
        wp=[[.1,0,.2]]*4+[[.19,0,-2]]
        self.assertEqual(interpretation(wp,cfg),dict(branch="pure_turn",slot=5,quantized_deg=-60))
        wp[4]=[1,0,-2]
        self.assertEqual(interpretation(wp,cfg),dict(branch="short_turn",slot=1,quantized_deg=15))
        wp[0]=[.3,0,.2]
        self.assertEqual(interpretation(wp,cfg),dict(branch="goal",slot=5))
        wp[4]=[.4,0,0]
        self.assertEqual(interpretation(wp,cfg)["branch"],"forward_fallback")

    def test_six_resets(self):
        service=Geometry([.9]*6)
        run=Recording("contrast")
        compare(run,Traj5(service),self.cfg,dict(pose=self.pose,camera_stamp=1,reference=["odom","base"]),
                JPEG,None,io.StringIO())
        self.assertEqual(len(service.posts),6)
        self.assertTrue(all(b'"reset": true' in body and JPEG in body for body in service.posts))
        self.assertEqual([e["payload"]["name"] for e in run.events if e["type"]=="direction.checked"],
                         ["left","straight","right","right","straight","left"])
        self.assertIn("direction.finished",render({"direction":run}))

    def test_geometry_mismatch(self):
        service=Geometry([.1])
        def mismatched(path,*args):
            result=service(path,*args)
            if path=="/frame" and result:
                result["decision"]["psi"]=[0]*5
            return result
        client=Traj5(mismatched)
        client.begin("test",expected=None)
        with self.assertRaises(ValueError):
            client.step(JPEG,geometry=True)
        self.assertFalse(client.ready)

