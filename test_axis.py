"""Read-only regression suite. Never connects to the game."""
import unittest as ut
import json
from unittest.mock import patch
import cv2 as cv
from plan import ROOT, level, compile_plan, project
from runner import execute, stroke
from hud import Reader, Hud
from ruler import Ruler
from cards import ready, encode, locate
from studio import parse, pretty, expand
import bridge

LOG=ROOT/'local'/'20261219-143543-480330'
def shot(name):return cv.imread(str(LOG/(name+'.jpg')))

def example():return json.loads((ROOT/'plans/practice.json').read_text(encoding='utf8'))

class Log:
    def __init__(self):self.lines=[]
    def __call__(self,line):self.lines.append(line)
    def save(self,name,im):pass

class Mock:
    def __init__(self,*screens):
        self.q=iter(screens)
        self.events=[]
        self.down=False
    def grab(self,active):return shot(next(self.q))
    def send(self,kind,point):
        self.events.append((kind,point))
        self.down=kind!='up'
    def center(self):pass
    def begin_action(self):pass
    def end_action(self):pass
    def release(self):self.down=False

class Tests(ut.TestCase):
    def test_all_old_plans(self):
        if not bridge.lab_ready(bridge.LAB):self.skipTest("未配置 ArkLab")
        plans=list((bridge.LAB/'plans').glob('*.json'))
        self.assertTrue(plans, f'没有读到 ArkLab 方案，请检查 {bridge.LAB}')
        for f in plans:
            p=json.loads(f.read_text(encoding='utf8'))
            self.assertEqual(len(compile_plan(p,False)),len(p['actions']))
            with self.assertRaises(ValueError):compile_plan(p)
    def test_stage(self):
        self.assertEqual(level('OR-MO-1')['stageId'],'act40side_mo01')
        m=level('0-2')
        x,y=project(m,2,3,False)
        self.assertAlmostEqual(x,.282,places=3)
        self.assertAlmostEqual(y,.523,places=3)
        self.assertAlmostEqual(project(m,2,3,True)[0],.383,places=3)
    def test_syntax(self):
        for s in ['16+9','F1345','21+33.5%']:
            self.assertEqual(pretty(parse(s)),s)
        p=example()
        p['actions'][0]=expand(p['actions'][0])
        p['actions'][0].update(at=parse('16+20%'),face='右')
        self.assertEqual(compile_plan(p)[0].tick,6)
        p['actions'][0]['at']=parse('16+30')
        with self.assertRaises(ValueError):compile_plan(p)
    def test_bar(self):
        clock=Ruler(dict(stage='0-2',sync='relative',natural_at_start=11),Hud(15,29,False,True,1))
        def read(dp,t):
            clock.observe(Hud(dp,t,False,True,1))
            return clock.frames[0]
        self.assertEqual([read(15,29),read(16,0),read(16,2),read(2,5),read(3,6)],[0,1,3,6,7])
        with self.assertRaises(RuntimeError):read(2,26)
    def test_focus_stop(self):
        class Loss(Mock):
            def send(self,kind,p):
                if kind=='move':raise InterruptedError('lost focus')
                super().send(kind,p)
        io=Loss()
        with self.assertRaises(InterruptedError):stroke(io,(.2,.3),(.8,.4))
        self.assertFalse(io.down)
    def test_wrong_tile(self):
        p=example()
        for xy in ((0,0),(-1,1),(555,555)):
            p['actions'][0][3:5]=xy
            with self.assertRaises(ValueError):compile_plan(p)

@ut.skipUnless(LOG.exists(),'无本地演习记录')
class RealFrames(ut.TestCase):
    def test_reader(self):
        for n,cost,tick,pause in [('00-start',12,19,1),('01-before',16,6,0),('01-after',2,18,0),('02-before',45,10,0),('end',56,6,1)]:
            h=Reader().read(shot(n))
            self.assertEqual((h.dp,h.tick,h.paused,h.practice),(cost,tick,pause,True))
    def test_ready(self):
        button=compile_plan(example())[1].path[-1]
        self.assertTrue(ready(shot('02-select'),button))
        self.assertFalse(ready(shot('03-select'),button))
    def test_cards(self):
        start=shot('00-start')
        after=shot('02-before')
        for i in range(10):
            x=.118+i*.0926
            code=encode(start,(x,.924))
            if i==5:
                with self.assertRaises(RuntimeError):locate(after,code)
            else:
                pos,score=locate(after,code)
                self.assertAlmostEqual(pos[0],x+(.0926 if i<5 else 0),delta=.004)
    def test_cost_stop(self):
        p=example()
        p.update(sync='relative')
        p['actions'][0][0]=0
        p['units']['月见夜']['observed']['cost']=30
        io=Mock('00-start')
        with self.assertRaisesRegex(RuntimeError,'需要|费用不足'):execute(io,p,Log())
        self.assertEqual(len(io.events),0)

if __name__=="__main__":ut.main()
