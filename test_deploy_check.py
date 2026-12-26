import json
import unittest
from unittest.mock import Mock, patch

import cv2 as cv
from effect import Seeker
from hud import Hud
from plan import ROOT, compile_live, resume_plan
from test_axis import Log


def fixture(**opts):
    action=dict(op='deploy',name='装置',at=dict(dp=2,tick=0),tile=[5,6],
                face='N',card=[.4,.905],**opts)
    return dict(stage='EA-EX-3',actions=[action],allow_ambiguous=True)


class DeploymentCheck(unittest.TestCase):
    def test_default_and_validation(self):
        self.assertFalse(compile_live(fixture(cost=0))[0].skip_deploy_check)
        for value in ('false',1,None):
            with self.assertRaisesRegex(ValueError,'布尔值'):
                compile_live(fixture(skip_deploy_check=value))
        p=fixture(skip_deploy_check=True)
        p['actions'][0]['op']='wait'
        with self.assertRaisesRegex(ValueError,'仅部署'):
            compile_live(p)

    @patch('effect.time.sleep')
    def test_commit(self,_):
        for skip,dp,tick,paused,ok in [(False,2,0,True,False),(False,1,0,True,True),
                                      (True,2,0,True,True),(True,1,0,True,True),
                                      (True,2,1,True,False),(True,2,0,False,False)]:
            with self.subTest(skip=skip,dp=dp,tick=tick,paused=paused):
                p=fixture(skip_deploy_check=skip)
                a=compile_live(p)[0]
                s=Seeker.__new__(Seeker)
                s.log=Log()
                s.io=Mock()
                s.im=None
                s.stroke=Mock()
                from runner import gestures
                s.gestures=gestures
                s.data=[]
                s.estimated=False
                s.r=Mock(frames=(60,),fee_only=False)
                s.h=Hud(2,0,True,1.)
                s.snapshot=Mock(side_effect=lambda:setattr(s,'h',Hud(dp,tick,paused,1.)))
                if ok:
                    s.commit(1,a)
                    self.assertTrue(s.data[0]['accepted'])
                    self.assertEqual(s.data[0]['verified'],not skip)
                    if skip:
                        self.assertTrue(s.data[0]['skip_deploy_check'])
                        self.assertIsNone(s.data[0]['confirmation'])
                        self.assertIn('跳过部署确认',s.data[0]['evidence'])
                else:
                    with self.assertRaisesRegex(RuntimeError,'时间发生变化' if skip else '生效证据不足'):
                        s.commit(1,a)
                s.stroke.assert_called_once()

    @patch('effect.time.sleep')
    def test_free_device_replay(self,_):
        d=ROOT/'local/20261226-105722-070904'
        files=[d/'03-select.jpg',d/'03-after.jpg']
        if not all(f.exists() for f in files+[d/'plan.json']):
            self.skipTest('需要 EA-EX-3 第 3 步的 0 费装置截图')
        p=json.loads((d/'plan.json').read_text('utf8'))
        p['actions'][2]['skip_deploy_check']=True
        q=resume_plan(p,2)
        steps=compile_live(q)
        self.assertTrue(steps[0].skip_deploy_check)
        self.assertFalse(steps[2].skip_deploy_check)
        io=Mock()
        io.grab.side_effect=[cv.imread(str(f)) for f in files]
        s=Seeker(io,q,Log())
        s.stroke=Mock()
        s.aim(steps[0])
        s.commit(3,steps[0])
        self.assertEqual((s.h.dp,s.h.tick,s.h.paused),(2,0,True))
        self.assertTrue(s.data[0]['accepted'])
        self.assertFalse(s.data[0]['verified'])

    def test_editor(self):
        import tkinter as tk
        from tkinter import ttk
        import studio
        root=tk.Tk()
        root.withdraw()
        self.addCleanup(root.destroy)
        with patch('studio.history',return_value={}):
            app=studio.Studio(root)
        app.plan=fixture()
        app.refresh()
        def dialog(**kwargs):
            app.edit(**kwargs)
            w=next(c for c in root.winfo_children() if isinstance(c,tk.Toplevel))
            check=next(c for c in w.winfo_children() if isinstance(c,ttk.Checkbutton)
                       and c.cget('text')=='删除部署确认')
            button=next(c for c in w.winfo_children() if isinstance(c,ttk.Button))
            return w,check,button
        w,check,button=dialog()
        self.assertFalse(check.instate(['selected']))
        check.invoke()
        op=w.grid_slaves(row=1,column=1)[0]
        op.set('技能')
        self.assertFalse(check.grid_info())
        op.set('部署')
        self.assertTrue(check.grid_info())
        button.invoke()
        self.assertTrue(app.steps[0].skip_deploy_check)
        w,check,button=dialog()
        self.assertTrue(check.instate(['selected']))
        check.invoke()
        button.invoke()
        self.assertNotIn('skip_deploy_check',app.plan['actions'][0])
        w,check,button=dialog(add=True,target_tile=(5,6),target_kind='deploy')
        self.assertFalse(check.instate(['selected']))
        check.invoke()
        button.invoke()
        self.assertTrue(app.plan['actions'][1]['skip_deploy_check'])
