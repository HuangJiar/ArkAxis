import unittest
from unittest.mock import Mock, patch, call
import bridge
from effect import Seeker, execute_effects
from plan import compile_plan,level,project,RIGHTMOST
from test_axis import example

class SlowPoints(unittest.TestCase):
    def axis(self):
        p=example()
        p['slow_portrait']='obsolete'
        p['actions'].insert(1,dict(op='子弹时间选点修改',tile=[2,3]))
        p['actions'].insert(3,dict(op='slow_point'))
        return p

    def test_order_and_round_trip(self):
        p=self.axis()
        steps=compile_plan(p)
        field=project(level(p['stage']),2,3,False)
        self.assertEqual([a.slow_point for a in steps],[RIGHTMOST,field,field,RIGHTMOST,RIGHTMOST])
        payload=bridge.export_plan(p)
        self.assertEqual(payload,bridge.export_plan(example()))
        report=dict(payload,rows=[dict(actions=payload['actions'],inputs=[
            [187,0,18,6],[1400,1,45,19],[1500,2,48,29]])])
        out=bridge.resolved(p,report)
        self.assertEqual(out['actions'][1::2],p['actions'][1::2])
        self.assertEqual([a[0] for a in out['actions'][::2]],[187,1400,1500])

    def test_invalid(self):
        for data in [dict(tile=[999,0]),dict(tile=[]),dict(at=2)]:
            p=self.axis()
            p['actions'][1].update(data)
            with self.assertRaisesRegex(ValueError,'第 2 步'):compile_plan(p)
        with self.assertRaises(ValueError):compile_plan(dict(stage='0-2',actions=[dict(op='slow_point')]))

    @patch('effect.Seeker')
    def test_no_extra_inputs(self,cls):
        s=cls.return_value
        s.estimated=False
        s.r.offset=9999
        execute_effects(Mock(),self.axis(),Mock())
        self.assertEqual([c.args[0] for c in s.commit.call_args_list],[1,3,5])
        self.assertEqual(s.aim.call_count,3)

    def seeker(self):
        s=Seeker.__new__(Seeker)
        s.plan=self.axis()
        s.estimated=False
        import numpy as np
        s.im=np.zeros((90,160,3),np.uint8)
        s.r=Mock(frames=(1400,))
        s.r.distance.return_value=0
        s.h=Mock(paused=False,dp=45,tick=19)
        s.last_read=1
        s.log=Mock()
        s.io=Mock()
        s.stroke=Mock()
        s.snapshot=Mock()
        s.approach=Mock()
        s.toggle=lambda paused:setattr(s.h,'paused',paused)
        s.state=lambda:'test'
        return s

    @patch('effect.time.sleep')
    @patch('effect.pointing',return_value=False)
    @patch('effect.selected',return_value=False)
    def test_default_hand(self,*_):
        s=self.seeker()
        s.approach_slow(compile_plan(s.plan)[0])
        self.assertEqual(s.io.send.call_args_list,[call('down',RIGHTMOST),
            call('move',(RIGHTMOST[0],.855)),call('move',RIGHTMOST)])
        s.io.release.assert_called_once()
        self.assertTrue(s.h.paused)

    @patch('effect.time.sleep')
    @patch('effect.pointing',return_value=False)
    def test_field_exit(self,*_):
        for change in ['ok','frame','fee','panel']:
            s=self.seeker()
            a=compile_plan(s.plan)[2]
            def clear(point,**kwargs):
                self.assertTrue(s.h.paused)
                self.assertGreater(point[0],.9)
                if change=='frame':s.r.frames=(1401,)
                if change=='fee':s.h.dp+=1
            s.io.afa_select.side_effect=clear
            s.r.distance.side_effect=lambda _:0 if s.stroke.called else 30
            s.select_same_frame=Mock()
            with patch('effect.selected',side_effect=[True]*4+[change=='panel']*20):
                if change=='ok':
                    s.aim(a)
                    s.select_same_frame.assert_called_once_with(a)
                else:
                    with self.assertRaises(RuntimeError):s.aim(a)
                    s.select_same_frame.assert_not_called()
            s.stroke.assert_called_once_with(s.io,a.slow_point,ms=34,rest=190)
            self.assertEqual(s.io.afa_select.call_count,2 if change=="panel" else 1)
            self.assertTrue(s.h.paused)
            s.io.send.assert_not_called()

    @patch('effect.time.sleep')
    @patch('effect.pointing',return_value=False)
    def test_left_retreat_after_hand(self,*_):
        for blocked in (True,False):
            s=self.seeker()
            a=compile_plan(dict(stage='UR-8',actions=[[1400,'retreat',1,3]]))[0]
            s.r.distance.side_effect=lambda _:0 if s.io.send.called else 30
            with patch('effect.selected',side_effect=[True,blocked]+([True] if blocked else [])+[False]*(4 if blocked else 3)+[True]):
                s.aim(a)
            points=[c.args[0] for c in s.io.afa_select.call_args_list]
            self.assertEqual(points,([(.982,.46)] if blocked else [])+[a.path[0]])
            self.assertLess(a.path[0][0],.4)


    def test_lead_override(self):
        p=self.axis()
        self.assertEqual([a.slow_lead for a in compile_plan(p)[::2]],[24,24,24])
        p['lead']=28
        self.assertEqual(compile_plan(p)[0].slow_lead,28)

    @patch('effect.time.sleep')
    @patch('effect.pointing',return_value=False)
    @patch('effect.selected',side_effect=[False,False,True,True,False,False])
    def test_hand_retry(self,*_):
        s=self.seeker()
        # A fixed slot still needs the portrait dismissed before dragging.
        s.plan.pop('portraits',None)
        a=compile_plan(s.plan)[0]
        s.r.distance.side_effect=lambda _:0 if s.stroke.called else 16
        s.approach_slow(a)
        s.approach.assert_called_once_with(a,24)
        s.io.release.assert_called_once()
        s.stroke.assert_called_once_with(s.io,RIGHTMOST,ms=45,rest=125)
        s.io.afa_select.assert_called_once_with((.982,.46),hold=.10)
        self.assertTrue(s.h.paused)

    @patch('effect.time.sleep')
    def test_ur8_deploy_panel(self,_):
        import cv2, json, time
        from plan import ROOT
        from test_axis import Log
        from effect import selected
        d=ROOT/'local/20261222-224729-738473'
        clean=ROOT/'local/20261222-221619-902934/release-32.jpg'
        if not (d/'panel-32.jpg').exists() or not clean.exists():self.skipTest('需要 UR-8 两次实机截图')
        p=json.loads((d/'plan.json').read_text(encoding='utf8'))
        p.pop('initial_dp',None)
        a=compile_plan(p)[0]
        panel=cv2.imread(str(d/'panel-32.jpg'))
        normal=cv2.imread(str(clean))
        for mode in ('first','second','stuck'):
            io=Mock()
            io.afa_select.side_effect=lambda point,**kwargs:time.monotonic()
            stop=cv2.imread(str(d/'01-stop.jpg'))
            needed={'first':1,'second':2,'stuck':3}[mode]
            io.grab.side_effect=lambda _:normal if io.afa_select.call_count>=needed else (stop if io.afa_select.called else panel)
            s=Seeker(io,p,Log())
            self.assertTrue(selected(s.im))
            if mode=='stuck':
                with self.assertRaisesRegex(RuntimeError,'面板仍在'):s.clear_slow_panel(a)
            else:
                s.clear_slow_panel(a)
                self.assertFalse(selected(s.im))
                self.assertTrue(s.r.fee_only)
                self.assertEqual((s.h.dp,s.h.tick,s.r.distance(a)),(11,1,0))
                s.bind(a)
                self.assertAlmostEqual(a.path[0][0],.493,places=2)
            self.assertEqual(io.afa_select.call_count,min(needed,2))

    @patch('effect.time.sleep')
    @patch('effect.pointing',return_value=False)
    @patch('effect.selected',return_value=True)
    def test_dismiss_no_retry_if_changed(self,*_):
        for change in ('portrait','tick','dp','pause'):
            s=self.seeker()
            s.h.paused=True
            a=compile_plan(s.plan)[0]
            def sample():
                if s.snapshot.call_count==8:
                    if change=='portrait':s.im[:]=180
                    elif change=='tick':s.h.tick+=1
                    elif change=='dp':s.h.dp+=1
                    else:s.h.paused=False
            s.snapshot.side_effect=sample
            with self.assertRaisesRegex(RuntimeError,'立绘'):
                s.clear_slow_panel(a)
            s.io.afa_select.assert_called_once_with((.982,.46),hold=.10)

    def test_configured_lead_boundary(self):
        for override in [0,9,36,60]:
            p=self.axis()
            p['lead']=36 if override==9 else 0
            for a in compile_plan(p)[::2]:
                a.lead=override
                for gap in [1,8,a.slow_lead,a.slow_lead+1]:
                    s=self.seeker()
                    s.h.paused=True
                    s.r.distance.return_value=gap
                    s.select_paused=Mock(side_effect=InterruptedError)
                    s.approach_slow=Mock(side_effect=InterruptedError)
                    with self.assertRaises(InterruptedError):s.aim(a)
                    if gap<=a.slow_lead:
                        s.select_paused.assert_called_once_with(a,gap)
                        s.approach_slow.assert_not_called()
                    else:s.approach_slow.assert_called_once_with(a)

    @patch('effect.pointing',return_value=False)
    @patch('effect.selected',side_effect=[False,False,True,True])
    @patch('effect.time.sleep')
    def test_long_paused_entry(self,*_):
        s=self.seeker()
        s.h.paused=True
        a=compile_plan(s.plan)[-1]
        s.r.distance.return_value=24
        s.afa_tap=Mock()
        s.toggle=Mock()
        s.wait_slow=Mock()
        s.reach=Mock()
        events=Mock()
        for key in ['afa_tap','toggle','wait_slow','reach']:
            events.attach_mock(getattr(s,key),key)
        s.aim(a)
        self.assertEqual(events.mock_calls,[call.afa_tap(a.path[0],'提前 24 帧暂停选人'),
            call.toggle(False),call.wait_slow(a),call.reach(a,True)])
