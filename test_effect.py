import unittest as ut
from unittest.mock import patch
from pathlib import Path
import json
import cv2 as cv
from plan import compile_plan,ROOT
from test_axis import Log,Mock,example,LOG
from hud import Reader,Hud
from ruler import Ruler,display,matches,hint,economy
from effect import Seeker,execute_effects,pointing
from cards import ready
import bridge

TRIAL=ROOT/'local/20261219-150229-039892'
FIFTH=ROOT/'local/20261219-150948-804932'
FOURTH=ROOT/'local/20261219-150438-521505'
def sample(dp,mark):return Hud(dp,mark,True,True,1)

class RulerTests(ut.TestCase):
    @ut.skipUnless((ROOT/'local/20261220-000453-417664/00-start.jpg').exists(),'需要 2-10 演习记录')
    def test_dim_direction_bar(self):
        class Replay(Mock):
            def grab(self,active):
                return cv.imread(str(ROOT/'local'/next(self.q)))
        io=Replay('20261220-000335-331177/01-select.jpg','20261220-000453-417664/00-start.jpg')
        s=Seeker.__new__(Seeker)
        s.estimated=False
        s.io=io
        s.reader=Reader()
        s.h=sample(14,24)
        s.r=Ruler(dict(stage='2-10'),s.h)
        s.snapshot(dial=True)
        self.assertEqual(s.r.frames,(145,))
        s.snapshot()
        self.assertEqual((s.h.dp,s.h.tick,s.r.frames),(5,24,(145,)))
    def test_early(self):
        for f in range(0,301,30):
            self.assertEqual(matches(f),(f,f+1))
        self.assertEqual(display(330),(10,29))
        self.assertEqual(display(331),(11,0))
        self.assertEqual(matches(331),(331,))
        p=example()
        a=compile_plan(p)[0]
        self.assertEqual(Ruler(p,sample(12,19)).distance(a),107)
        p['actions'][0][0]=120
        self.assertIn('F121',hint(p,compile_plan(p)[0]))
    @ut.skipUnless((LOG/'00-start.jpg').exists(),'需要本机截图')
    def test_stop_on_ambiguous(self):
        p=example()
        p['actions'][0][0]=120
        p['actions']=p['actions'][:1]
        io=Mock('00-start')
        with self.assertRaisesRegex(ValueError,'同显'):execute_effects(io,p,Log())
        self.assertFalse(io.events)
    def test_same_display_targets_are_both_candidates(self):
        p=example()
        c=Ruler(p,sample(14,0))
        self.assertEqual(c.frames,(120,121))
        for target in c.frames:
            p['actions'][0][0]=target
            self.assertEqual(c.distance(compile_plan(p)[0]),0)
    @ut.skipUnless(TRIAL.exists(),'需要本机截图')
    @patch('runner.time.sleep',return_value=None)
    def test_replay_slow_steps_and_skill(self,_):
        class Replay(Mock):
            def press(self,key,duration):
                self.events.append(chr(key))
            def grab(self,active):
                return cv.imread(str(TRIAL/(next(self.q)+'.jpg')))
        p=example()
        p.update(sync='relative',natural_at_start=49,initial_dp=45)
        p['actions'][1][0]=3
        p['actions'][0][0]=0
        io=Replay('sfreeze','sstep0','sstep1','sstep2','sstep3','sconfirm0')
        s=Seeker(io,p,Log())
        a=compile_plan(p)[1]
        s.reach(a,True)
        self.assertEqual(s.r.frames,(3,))
        self.assertEqual(len(io.events),4)
        self.assertEqual(io.events[-1],'R')
        self.assertTrue(ready(s.im,a.path[1]))
        s.commit(1,a)
        self.assertTrue(s.data[0]['accepted'])
        self.assertFalse(s.data[0]['verified'])
        self.assertEqual(s.data[0]['confirmation'],[3])
    def test_relative_and_absolute(self):
        c=Ruler(dict(stage='0-2',sync='relative',natural_at_start=49),sample(52,23))
        for v in [sample(39,23),sample(39,28),sample(40,0),sample(40,13),sample(40,28),sample(41,1)]:
            c.observe(v)
        self.assertEqual(c.frames,(38,))
        self.assertEqual(Ruler(dict(stage='0-2',sync='anchor',start_frame=330),sample(12,29)).frames,(330,))
    def test_no_natural_dp(self):
        if economy('OR-MO-1')[0] is None:self.skipTest('需要 OR-MO-1 关卡数据')
        with self.assertRaisesRegex(ValueError,'精准模式'):Ruler(dict(stage='OR-MO-1'),sample(50,0))
    @ut.skipUnless(TRIAL.exists(),'需要本机记录')
    def test_trace(self):
        rows=json.loads((TRIAL/'ruler.json').read_text())
        split=next(i for i,r in enumerate(rows) if r[1]==2)
        for group,base in ((rows[:split],10),(rows[split:],-4)):
            for i,(_,dp,width,_) in enumerate(group):
                h=sample(dp,round(width*29/242))
                if i==0:r=Ruler(dict(stage='0-2',natural_at_start=dp-base),h)
                else:r.observe(h)
                self.assertTrue(all(display(f)[0]==dp-base for f in r.frames))
    @ut.skipUnless(FOURTH.exists(),'需要本机截图')
    def test_pause_and_direction(self):
        im=cv.imread(str(FOURTH/'pauseDrag.jpg'))
        self.assertTrue(pointing(im))
        self.assertTrue(Reader().read(im).paused)
        self.assertFalse(Reader().read(cv.imread(str(TRIAL/'dselect.jpg'))).paused)
        self.assertTrue(ready(cv.imread(str(TRIAL/'sfreeze.jpg')),compile_plan(example())[1].path[1]))
    @ut.skipUnless(FIFTH.exists(),'需要本机截图')
    @patch('runner.time.sleep',return_value=None)
    def test_frozen_commit(self,_):
        class Replay(Mock):
            def grab(self,active):
                return cv.imread(str(FIFTH/(next(self.q)+'.jpg')))
        p=json.loads((FIFTH/'plan.json').read_text(encoding='utf8'))
        io=Replay('01-select','01-after')
        s=Seeker(io,p,Log())
        s.commit(1,compile_plan(p)[0])
        self.assertTrue(s.data[0]['verified'])
        self.assertEqual(s.data[0]['delta'],[0])
    def test_bridge(self):
        p=example()
        o=bridge.export_plan(p)
        self.assertNotIn('portraits',o)
        row=dict(actions=o['actions'],inputs=[[187,0,16,6],[1400,1,42,19],[1500,2,45,29]],errors={})
        report=dict(o,rows=[row])
        out=bridge.resolved(p,report)
        self.assertEqual(out['actions'][0][0],187)
        self.assertEqual(out['portraits'],p['portraits'])
        self.assertIsInstance(p['actions'][0][0],dict)
        self.assertEqual(bridge.report_plan(report,0,p)['actions'][0][0],187)

if __name__=='__main__':ut.main()
