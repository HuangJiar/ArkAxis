"""Non-standard recovery and bullet time. All captures are replayed offline."""
import csv
import unittest
from unittest.mock import Mock, patch
import cv2
import numpy as np
from costbar import CostBar, CostBarError, Sample, StateMismatch
from effect import Seeker, execute_effects
from hud import Hud, Reader
from plan import ROOT, compile_live, level, resume_plan
from recovery import STEP, UNIT
from ruler import Ruler, economy, matches, plan_cycle
from test_axis import Log
from test_costbar import axis, snapshot, SHAPE

LOG=ROOT/'local/20261228-134606-097034'
TRIAL=ROOT.parent/'ArknightsCostBarRuler-PC/实测-20261228-12-17磨难'


def data(f,tick,period,paid,state='1x_paused',frame_id=None):
    return snapshot(tick,frame_id or f+1,f,period,battleState=state,
                    timingDebug=dict(requiredFp=3*UNIT,speedFp=STEP,accumulatorFp=f*STEP-paid*3*UNIT))


def hud(dp,f,tick,period,paid):
    sample=Sample.parse(data(f,tick,period,paid))
    return Hud(dp,tick,True,1,sample)


class RecoveryTests(unittest.TestCase):
    def test_stages(self):
        self.assertEqual(level('12-17')['stageId'],'main_12-15')
        self.assertEqual(level('12-17 磨难')['stageId'],'tough_12-15')
        self.assertEqual(level('磨难12-17')['stageId'],'tough_12-15')
        self.assertEqual(level('CV-EX-7#f#')['stageId'],'act28side_ex07#f#')
        if economy('12-17磨难')[0] is not None:
            self.assertEqual(economy('12-17磨难')[1],90)
            self.assertEqual(economy('12-17')[1],30)
            self.assertEqual(economy('CE-5')[1],90)
            self.assertEqual(plan_cycle(dict(stage='12-17磨难',cycle=30)),90)
            with self.assertRaisesRegex(CostBarError,'2606'):
                Ruler(dict(axis('10+0'),stage='12-17磨难'),
                      Hud(10,0,True,1,Sample.parse(snapshot(0,1,0))))

    def test_automatic_without_data(self):
        with patch('ruler.economy',return_value=(None,30,99)):
            p=axis('13+90','14+0','14+3')
            actions=compile_live(resume_plan(p,0))
            r=Ruler(p,hud(13,359,89,91,3))
            self.assertEqual([r.distance(a) for a in actions],[1,2,5])
            r.observe(hud(13,360,90,91,3))
            self.assertEqual(r.distance(actions[0]),0)
            r.observe(hud(14,361,0,90,4))
            self.assertEqual(r.distance(actions[1]),0)
            self.assertEqual(len(r.frames),3)
            r.observe(hud(14,364,3,90,4))
            self.assertEqual(r.distance(actions[2]),0)
            with self.assertRaisesRegex(CostBarError,'90 帧周期'):
                r.distance(compile_live(axis('14+90'))[0])

    @patch('effect.time.sleep')
    def test_seconds_zero_panel_dismissal(self,_):
        s=Seeker.__new__(Seeker)
        s.plan=axis('18s0','17s0','18s1')
        target,wrong_second,wrong_tick=compile_live(s.plan)
        s.h=hud(11,541,0,90,6)
        s.r=Ruler(s.plan,s.h)
        self.assertGreater(len(s.r.frames),1)
        self.assertEqual(s.r.distance(target),0)
        self.assertFalse(s.acceptable_frame(target))
        s.plan['allow_ambiguous']=True
        self.assertTrue(s.acceptable_frame(target))
        self.assertFalse(s.acceptable_frame(wrong_second))
        self.assertFalse(s.acceptable_frame(wrong_tick))
        s.im=np.zeros(SHAPE,np.uint8)
        s.im[493:502,:553]=(255,158,0)
        s.im[55:95,1790:1830]=255
        s.log=Log()
        s.snapshot=Mock()
        s.afa_tap=Mock(side_effect=lambda *args,**kwargs:s.im.fill(0))
        s.clear_slow_panel(target)
        s.afa_tap.assert_called_once()

    def test_percentage_uses_live_period(self):
        p=axis('13+75%')
        a=compile_live(p)[0]
        self.assertEqual(a.tick_for(90),67)
        self.assertEqual(a.tick_for(91),68)
        self.assertEqual(Ruler(p,hud(13,338,68,91,3)).distance(a),0)
        self.assertEqual(Ruler(p,hud(13,67,67,90,0)).distance(a),0)

    def test_other_periods_and_boundary(self):
        for n in (39,45,60,75,90):
            p=axis(f'10+{n-1}','11+0')
            s=Sample.parse(snapshot(n-1,n,n-1,n,timingDebug=dict(requiredFp=round(n*UNIT/30),
                                 accumulatorFp=(n-1)*STEP,speedFp=STEP)))
            r=Ruler(p,Hud(10,n-1,True,1,s))
            self.assertEqual([r.distance(a) for a in compile_live(p)],[0,1])
        self.assertEqual(matches(270,90),(270,271,272,273))
        self.assertEqual(matches(361,90),(361,362,363))
        self.assertEqual(matches(360,90),(360,))
        self.assertEqual(matches(630,90),(630,))

    def test_manual_and_mixed(self):
        p=dict(axis('14+3','F364'),external_ruler=False,cycle=90,stage_initial_dp=10)
        r=Ruler(p,Hud(14,0,True,1))
        self.assertEqual(r.frames,(361,362,363))
        r.observe(Hud(14,3,True,1))
        self.assertEqual([r.distance(a) for a in compile_live(p)],[0,0])
        with self.assertRaises(ValueError):compile_live(dict(p,cycle=60,actions=axis('14+70')['actions']))

    def test_dim_hand_hold(self):
        for folder,name,dp,tick in [('20261231-233841-904917','30-stop.jpg',31,44),
                                    ('20261231-234100-675586','32-stop.jpg',30,15)]:
            path=ROOT/'local'/folder/name
            if not path.exists():self.skipTest('需要底栏减速停止截图')
            s=Seeker.__new__(Seeker)
            s.io=Mock()
            s.io.grab.return_value=cv2.imread(str(path))
            s.reader=Reader(90)
            s.reader.ignore_bar=True
            s.r=None
            s.meter=CostBar()
            s.meter.last_id=None
            s.meter.latest=Mock(return_value=data(3601+tick,tick,90,40,'deploying_operator'))
            with self.assertRaises(StateMismatch):s.snapshot()
            s.holding_hand=True
            s.snapshot()
            self.assertEqual((s.h.dp,s.h.tick,s.h.paused),(dp,tick,False))
            s.io.grab.return_value[:120,1710:]=0
            with self.assertRaises(StateMismatch):s.snapshot()
            s.io.space.assert_not_called()

    def test_bullet_time_states(self):
        bar=CostBar()
        bar.last_id=None
        bar.latest=Mock(side_effect=[data(253,73,90,2,'0.2x_running'),
                                     data(254,74,90,2,'0.2x_paused'),data(254,74,90,2,'0.2x_paused',256)])
        self.assertEqual(bar.read(Hud(4,0,False,1),SHAPE).tick,73)
        self.assertEqual(bar.read(Hud(4,0,True,1),SHAPE).tick,74)
        for state in ('0.2x_running','2x_paused','deploying_operator'):
            bar.latest=Mock(return_value=data(255,75,90,2,state))
            with self.assertRaises(StateMismatch):bar.read(Hud(4,0,True,1),SHAPE)

    @unittest.skipUnless((LOG/'02-stop.jpg').exists(),'需要本机停止画面')
    def test_stop_image(self):
        io=Mock()
        io.grab.return_value=cv2.imread(str(LOG/'02-stop.jpg'))
        meter=CostBar()
        meter.last_id=None
        meter.latest=Mock(side_effect=[data(253,73,90,2,'0.2x_running'),data(254,74,90,2,'deploying_operator')])
        s=Seeker.__new__(Seeker)
        s.io=io
        s.meter=meter
        s.reader=Reader()
        s.reader.ignore_bar=True
        s.r=None
        s.estimated=False
        for tick in (73,74):
            s.snapshot()
            self.assertEqual((s.h.dp,s.h.tick,s.h.paused),(4,tick,False))
        io.space.assert_not_called()

    @unittest.skipUnless((TRIAL/'game-112739.npz').exists(),'需要本机 12-17 采样')
    def test_replay(self):
        with np.load(TRIAL/'game-112739.npz') as raw:
            stamps,pixels=raw['samples'],raw['pixels']
        index={round(s[0],4):i for i,s in enumerate(stamps)}
        im=np.zeros((1082,1923,3),np.uint8)
        reader=Reader(90)
        rows=list(csv.reader((TRIAL/'开局跟踪.csv').read_text('utf-8-sig').splitlines()))[1:]
        self.assertEqual(len(rows),599)
        for external in (False,True):
            p=dict(axis('17+5','F636'),stage='12-17磨难',cycle=90,external_ruler=external,stage_initial_dp=10)
            r=None
            for d,width,t,_,_,c,f,tick in rows:
                d,c,f,tick=map(int,(d,c,f,tick))
                if external:
                    h=hud(d,f,tick,91 if c==4 else 90,c-1)
                else:
                    im[812:819,1736:1923]=pixels[index[float(t)]]
                    h=Hud(d,reader.read_bar(im),True,1,scale=1923/1920)
                if r is None:r=Ruler(p,h)
                else:r.observe(h)
                self.assertIn(f,r.frames)
            self.assertEqual([r.distance(a) for a in compile_live(p)],[0,0])
