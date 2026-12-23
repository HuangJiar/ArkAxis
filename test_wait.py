import unittest
from unittest.mock import Mock,patch
import time
import numpy as np
from hud import Hud
from ruler import Ruler
from plan import compile_plan,resume_plan
from effect import Seeker,execute_effects
from test_axis import Log
from runner import gestures

def wait(dp, tick=0, hold=False):
    return dict(at=dict(dp=dp,tick=tick),op='wait',slow_after=hold)

def plan(*items):
    return dict(stage='0-2',actions=list(items),allow_ambiguous=True)

def hud(dp,tick):
    return Hud(dp,tick,True,True,1)

class WaitTests(unittest.TestCase):
    def test_editor(self):
        import tkinter as tk
        from tkinter import ttk
        import studio
        root=tk.Tk()
        root.withdraw()
        self.addCleanup(root.destroy)
        with patch('studio.history',return_value={}):
            app=studio.Studio(root)
        app.plan=plan()
        app.refresh()
        app.wait_dialog(True)
        w=next(c for c in root.winfo_children() if isinstance(c,tk.Toplevel))
        checks={c.cget('text'):c for c in w.winfo_children() if isinstance(c,ttk.Checkbutton)}
        check=checks['保持子弹时间']
        single=checks['逐帧过时间']
        self.assertLess(check.grid_info()['row'],single.grid_info()['row'])
        check.invoke()
        single.invoke()
        self.assertFalse(check.instate(['selected']))
        self.assertTrue(single.instate(['selected']))
        single.invoke()
        self.assertFalse(single.instate(['selected']))
        self.assertFalse(check.instate(['selected']))
        single.invoke()
        check.invoke()
        self.assertFalse(single.instate(['selected']))
        w.grid_slaves(row=2,column=1)[0].invoke()
        self.assertTrue(app.steps[0].slow_after)
        self.assertEqual(app.steps[0].kind,'wait')
        self.assertEqual(app.steps[0].dp,3)
        self.assertIn('空操作',app.tree.item('0','values')[2])

    def test_wait_no_click_same_frame(self):
        p=plan(wait(3,0,True),[dict(dp=3,tick=0),'空操作'])
        io=Mock()
        io.grab.return_value=np.zeros((540,960,3),np.uint8)
        with patch('effect.Reader.read',return_value=hud(3,0)):
            log=Log()
            execute_effects(io,p,log)
        self.assertEqual(io.grab.call_count,1)
        for fn in (io.send,io.afa_select,io.space,io.press):fn.assert_not_called()
        self.assertEqual(sum('空操作，保持暂停' in line for line in log.lines),2)
        self.assertEqual(gestures(compile_plan(p)[0]),[])

    def test_cycle_replay(self):
        p=plan(wait(3),wait(0),wait(3),wait(0),[dict(dp=1,tick=8),'skill',2,3])
        r=Ruler(p,hud(0,0))
        for a in compile_plan(p):
            if a.dp==0:
                self.assertGreater(r.distance(a),0)
                r.observe(hud(3,12))
                r.observe(hud(3,25))
                self.assertEqual(r.distance(a),5)
                r.observe(hud(0,0))
            else:
                for dp in range(a.dp):
                    r.observe(hud(dp,14))
                    r.observe(hud(dp,29))
                    r.observe(hud(dp+1,0))
                r.observe(hud(a.dp,a.tick))
            self.assertEqual(r.distance(a),0)

    @patch('effect.selected',return_value=True)
    @patch('effect.pointing',return_value=False)
    def test_pulse_before_debit(self,*_):
        p=plan(wait(0))
        s=Seeker.__new__(Seeker)
        s.h=hud(3,29)
        s.plan=p
        s.r=Ruler(p,s.h)
        s.estimated=False
        s.deadline=time.monotonic()+20
        s.log=Log()
        s.im=None
        def observe(h):
            s.h=h
            s.r.observe(h)
        def slow(a):
            observe(hud(3,14))
            observe(hud(3,28))
        def pulse(_,gap):
            observe(hud(3 if gap==1 else 0,0))
        s.wait_slow=Mock(side_effect=slow)
        s.toggle=Mock()
        s.step=Mock(side_effect=pulse)
        s.reach(compile_plan(p)[0],True)
        self.assertEqual(s.step.call_count,2)
        self.assertEqual(s.h.dp,0)

    def test_keep_and_resume(self):
        p=plan(wait(0,3,True),dict(op='slow_point',tile=[2,3]),wait(4,3),wait(5,3))
        a=compile_plan(resume_plan(p,2))[0]
        self.assertTrue(a.slow_before)
        self.assertEqual(a.slow_tile,(2,3))
        self.assertFalse(compile_plan(p)[3].slow_before)
        s=Seeker.__new__(Seeker)
        s.estimated=False
        s.h=hud(0,3)
        s.r=Ruler(p,s.h)
        s.log=Log()
        s.select_paused=Mock()
        s.approach_slow=Mock()
        s.aim(a)
        s.select_paused.assert_called_once_with(a,120)
        s.approach_slow.assert_not_called()
        with self.assertRaises(ValueError):compile_plan(plan(wait(0,1,'false')))

    @patch('effect.Reader.read',return_value=hud(3,0))
    def test_resume_at_higher_dp(self,_):
        io=Mock()
        io.grab.return_value=np.zeros((540,960,3),np.uint8)
        with patch.object(Seeker,'select_paused',side_effect=InterruptedError) as select:
            with self.assertRaises(InterruptedError):
                execute_effects(io,resume_plan(plan(wait(3,0,True),wait(0)),1),Log())
        select.assert_called_once()

    def test_step_resume_and_validation(self):
        p=plan(dict(wait(0),step_after=True),dict(op='slow_point',tile=[2,3]),wait(1),wait(2))
        a,b=compile_plan(resume_plan(p,2))
        self.assertTrue(a.step_before)
        self.assertFalse(a.slow_before)
        self.assertEqual(a.slow_tile,(2,3))
        self.assertFalse(b.step_before)
        p['actions'][0]['slow_after']=True
        with self.assertRaisesRegex(ValueError,'不能同时'):compile_plan(p)
        with self.assertRaisesRegex(ValueError,'不能同时'):compile_plan(resume_plan(p,2))
        p['actions'][0]['step_after']='false'
        with self.assertRaisesRegex(ValueError,'布尔值'):compile_plan(p)

    def step_seeker(self):
        s=Seeker.__new__(Seeker)
        s.plan=plan(dict(wait(0,1),step_after=True),wait(0,28))
        s.h=hud(0,1)
        s.r=Ruler(s.plan,s.h)
        s.estimated=False
        s.deadline=time.monotonic()+120
        s.log=Log()
        s.im=None
        s.io=Mock()
        s.afa_tap=Mock()
        s.clear_slow_panel=Mock()
        s.toggle=Mock()
        s.wait_slow=Mock()
        return s,compile_plan(s.plan)[1]

    @patch('effect.time.sleep')
    @patch('effect.pointing',return_value=False)
    def test_step_only_R(self,*_):
        s,a=self.step_seeker()
        ticks=iter([1,1,*range(2,29)])
        def observe():
            s.h=hud(0,next(ticks))
            s.r.observe(s.h)
        s.snapshot=observe
        with patch('effect.selected',side_effect=lambda _:s.afa_tap.called):
            s.aim(a)
        self.assertEqual(s.io.press.call_count,28)
        self.assertTrue(all(call.args[0]==ord('R') for call in s.io.press.call_args_list))
        s.clear_slow_panel.assert_called_once_with(a)
        s.toggle.assert_not_called()
        s.wait_slow.assert_not_called()
        s.io.space.assert_not_called()
        s.io.press.reset_mock()
        s.aim(a)
        s.io.press.assert_not_called()

    @patch('effect.time.sleep')
    @patch('effect.selected',return_value=True)
    @patch('effect.pointing',return_value=False)
    def test_step_stall_and_skip(self,*_):
        s,a=self.step_seeker()
        s.snapshot=Mock()
        with self.assertRaisesRegex(RuntimeError,'未见进展'):s.reach(a,True)
        self.assertEqual(s.io.press.call_count,24)
        def jump():
            s.h=hud(0,3)
            s.r.observe(s.h)
        s.snapshot=jump
        with self.assertRaisesRegex(RuntimeError,'跨帧'):s.reach(a,True)
        s.toggle.assert_not_called()
