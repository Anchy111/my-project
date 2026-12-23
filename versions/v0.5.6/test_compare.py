import unittest
import compare as c


class Comparison(unittest.TestCase):
    def test_boundaries(self):
        for x,y,a,want in [(0,0,-150,'UTURN'),(0,0,-35,'RIGHT'),(1,0,35,'LEFT'),
                           (0,.2,0,'SIDEWAYS'),(-.05,0,0,'BACKWARD'),(.049,0,0,'STILL')]:
            self.assertEqual(c.classify(dict(forward_m=x,left_m=y,yaw_change_deg=a)),want)

    def test_pair(self):
        rows={i:dict(pose=dict(x=0,y=0,yaw=a,z=0),delta=dict(turn=t))
              for i,a,t in [(1,0,0),(2,0,0),(3,95,95),(4,-179,86)]}
        pics={i:str(i) for i in rows}
        a,b=[c.build_input(g,[1,2,4],rows,pics)[0]['content'] for g in 'AB']
        self.assertEqual(a[0],b[0])
        self.assertEqual(a[2::2],b[3::2])
        self.assertEqual([x['text'] for x in a[1::2]],['图片 #1','图片 #2','图片 #4'])
        self.assertIn('"yaw_change_deg": 181',b[-2]['text'])

    def test_foreign_frame(self):
        with self.assertRaises(ValueError):
            c.validate(dict(motion='STILL',advice='STOP',door='VISIBLE',
                            observation='test',evidence_frames=[8]),[1,2,3])
