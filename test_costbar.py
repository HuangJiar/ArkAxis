"""External cost bar tests. No network, game input or real saved plans."""
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

import numpy as np
import bridge
import studio
from costbar import CostBar, CostBarError, Sample, StateMismatch
from effect import Seeker, execute_effects
from hud import Hud
from plan import ROOT, compile_live, resume_plan
from ruler import Ruler, hint
from runner import prepare_battle
from test_axis import Log

SHAPE=(1080,1920,3)


def axis(*times):
    return dict(stage='H7-1',external_ruler=True,
                actions=[[studio.parse(t),'wait'] for t in times])


def snapshot(tick=13,frame_id=91,elapsed=43,period=30,acc=0,**extra):
    data=dict(apiVersion=2,isRunning=True,battleState='1x_paused',
              captureWidth=1920,captureHeight=1080,frameId=frame_id,
              currentFrame=tick,totalFramesInCycle=period,totalElapsedFrames=elapsed,
              timingDebug=dict(accumulatorFp=acc,speedFp=559240))
    return dict(data,**extra)


def reading(dp,tick,elapsed,period=30,acc=0,paused=True):
    s=Sample.parse(snapshot(tick,elapsed+1,elapsed,period,acc))
    return Hud(dp,tick,paused,1,s)


class CostBarTests(unittest.TestCase):
    def test_settings_per_file(self):
        root=studio.tk.Tk()
        root.withdraw()
        self.addCleanup(root.destroy)
        def options(app):
            app.options()
            w=next(c for c in root.winfo_children() if isinstance(c,studio.tk.Toplevel))
            check=next(c for c in w.winfo_children() if isinstance(c,studio.ttk.Checkbutton))
            save=next(c for c in w.winfo_children() if isinstance(c,studio.ttk.Button))
            self.assertIn('接入费用尺',check.cget('text'))
            return check,save
        with tempfile.TemporaryDirectory() as d,patch.object(studio,'HISTORY',Path(d)/'history.json'), \
                patch('studio.messagebox.showerror',side_effect=AssertionError):
            old=axis('16+13')
            del old['external_ruler']
            app=studio.Studio(root)
            app.plan=old.copy()
            check,save=options(app)
            self.assertFalse(check.instate(['selected']))
            check.invoke()
            save.invoke()
            dst=Path(d)/'test.json'
            with patch('studio.filedialog.asksaveasfilename',return_value=str(dst)):
                app.save()
            reopened=studio.Studio(root)
            self.assertIs(reopened.plan['external_ruler'],True)
            self.assertEqual(reopened.plan['actions'],old['actions'])
            self.assertTrue(options(reopened)[0].instate(['selected']))
            self.assertNotIn('external_ruler',old)
            self.assertTrue(resume_plan(reopened.plan,0)['external_ruler'])

    def test_validation(self):
        p=axis('25+30')
        a=compile_live(p)[0]
        self.assertEqual(a.tick,30)
        self.assertIn('31',hint(p,a))
        for bad in (dict(p,external_ruler=False),dict(p,external_ruler=1),
                    dict(p,clock='time'),axis('25+181')):
            with self.assertRaises(ValueError):compile_live(bad)
        with self.assertRaisesRegex(ValueError,'循环帧'):bridge.export_plan(p)

    def test_paused_stale_and_fresh(self):
        meter=CostBar()
        meter.last_id=90
        meter.latest=Mock(side_effect=[snapshot(12),snapshot(12),snapshot(frame_id=92)])
        # An old image tick must never override the external currentFrame.
        h=meter.read(Hud(16,12,True,1),SHAPE)
        self.assertEqual((h.dp,h.tick,h.external.frame_id),(16,13,92))
        self.assertEqual(meter.latest.call_count,3)
        self.assertEqual(Ruler(axis('16+13'),h).distance(compile_live(axis('16+13'))[0]),0)

    def test_reject_stale_or_wrong_source(self):
        meter=CostBar()
        meter.last_id=90
        for data in [snapshot(frame_id=89),snapshot(captureWidth=1280),
                     snapshot(battleState='1x_running'),snapshot(cursorBlocked=True),
                     snapshot(isRunning=False),snapshot(costIsNegative=True),snapshot()]:
            meter.latest=Mock(side_effect=[data,data,CostBarError('采集未更新')])
            with self.assertRaises(CostBarError):meter.read(Hud(16,12,True,1),SHAPE)
        for data in [snapshot(tick=None),snapshot(period=0),snapshot(tick=30),snapshot(timingDebug=None)]:
            with self.assertRaises(CostBarError):Sample.parse(data)

    def test_frozen_meter_diagnostics(self):
        bar=CostBar()
        bar.last_id=None
        for extra,reason in [({},'循环刻度冻结'),(dict(cursorBlocked=True),'鼠标遮挡'),
                             (dict(battleState='not_in_battle'),'尚未捕获战斗'),
                             (dict(costIsNegative=True),'负费用')]:
            data=snapshot(None,163000,2023,90,isRunning=False,rawPixelWidth=0,**extra)
            timeout=CostBarError('timeout')
            timeout.__cause__=TimeoutError()
            bar.latest=Mock(side_effect=[data,timeout])
            with self.assertRaisesRegex(CostBarError,reason):
                bar.read(Hud(8,0,True,1),SHAPE)

    def test_paused_external_delay(self):
        p=axis('5+0')
        io=Mock()
        io.grab.return_value=np.zeros(SHAPE,np.uint8)
        meter=Mock()
        meter.read.side_effect=[reading(5,0,270),reading(5,0,270),reading(5,0,300)]
        with patch('effect.Reader.read',return_value=Hud(5,0,True,1)):
            s=Seeker(io,p,Log(),meter)
            s.resume_at=0
            s.snapshot()
            with self.assertRaises(CostBarError):s.snapshot()

    def test_refund_inside_lead(self):
        p=axis('8+30')
        a=compile_live(p)[0]
        s=Seeker.__new__(Seeker)
        s.h=reading(7,22,1462,90)
        s.r=Ruler(p,s.h)
        s.estimated=False
        s.deadline=s.last_change=float('inf')
        s.log=Mock()
        s.io=Mock()
        s.select_paused=Mock()
        def update(paused):
            tick=25 if paused else 23
            s.h=reading(8,tick,1440+tick,90,paused=paused)
            s.r.observe(s.h)
        s.toggle=Mock(side_effect=update)
        s.aim(a)
        s.select_paused.assert_called_once_with(a,5)
        s.io.send.assert_not_called()

    @patch('effect.time.sleep')
    def test_zero_refund_retreat(self,_):
        from effect import field_hp
        folder=ROOT/'local/20261231-215434-164295'
        if not folder.exists():self.skipTest('需要本地撤退截图')
        import cv2 as cv
        p=json.loads((folder/'plan.json').read_text('utf-8-sig'))
        a=next(x for x in compile_live(p) if x.kind=='retreat' and x.name=='@卡片7')
        before=cv.imread(str(folder/'13-before.jpg'))
        after=cv.imread(str(folder/'13-after.jpg'))
        self.assertTrue(field_hp(before,a.path[0]))
        self.assertFalse(field_hp(after,a.path[0]))
        s=Seeker.__new__(Seeker)
        s.h=reading(7,4,1444,90)
        s.r=Ruler(p,s.h)
        s.retreat_hp=True
        s.estimated=False
        s.io=s.stroke=s.snapshot=Mock()
        s.gestures=lambda _: [(0,0,0)]
        s.log=Log()
        s.data=[]
        s.im=after
        s.commit(13,a)
        self.assertTrue(s.data[-1]['accepted'])
        s.im=before
        with self.assertRaisesRegex(RuntimeError,'生效证据不足'):s.commit(13,a)

    @patch('effect.time.sleep')
    def test_early_zero_refund_retreat(self,_):
        import cv2 as cv
        folder=ROOT/'local/20261231-222111-212407'
        if not folder.exists():self.skipTest('需要提前选中磐蟹的截图')
        p=json.loads((folder/'plan.json').read_text('utf-8-sig'))
        a=next(x for x in compile_live(p) if x.kind=='retreat' and x.name=='@卡片7')
        s=Seeker.__new__(Seeker)
        s.plan=p
        s.h=reading(7,3,1444,90)
        s.r=Ruler(p,s.h)
        s.retreat_hp=False
        s.estimated=False
        s.io=s.stroke=Mock()
        s.gestures=lambda _: [(0,0,0)]
        s.log=Log()
        s.data=[]
        s.im=cv.imread(str(folder/'11-select.jpg'))
        s.snapshot=Mock()
        with self.assertRaisesRegex(RuntimeError,'生效证据不足'):s.commit(11,a)
        after=cv.imread(str(folder/'11-after.jpg'))
        s.snapshot=lambda:setattr(s,'im',after)
        s.commit(11,a)
        self.assertTrue(s.data[-1]['accepted'])
        self.assertIn('血条消失',s.data[-1]['evidence'])

    def test_seconds_and_cycle_tick(self):
        p=axis('13S28','13s28','9+28')
        a,b,c=compile_live(resume_plan(p,0))
        self.assertEqual(studio.pretty(p['actions'][0][0]),a.when)
        self.assertEqual(a.when,'13s28')
        clock=Ruler(p,reading(7,27,417))
        self.assertEqual(clock.distance(a),1)
        clock.observe(reading(9,28,418))
        for step in (a,b,c):self.assertEqual(clock.distance(step),0)
        clock.observe(reading(9,29,419))
        with self.assertRaises(CostBarError):clock.distance(a)
        with self.assertRaises(ValueError):bridge.export_plan(p)
        with self.assertRaisesRegex(ValueError,'接入费用尺'):
            compile_live(dict(p,external_ruler=False))

    def test_seconds_uses_live_origin(self):
        p=axis('13s28','13s58','14s60')
        a,b,c=compile_live(p)
        def clock(tick,elapsed):
            return Ruler(p,Hud(7,tick,True,1,Sample.parse(snapshot(tick,7,elapsed,90))))
        r=clock(28,388)
        with self.assertRaises(CostBarError):r.distance(a)
        self.assertEqual(r.distance(b),30)
        self.assertEqual(clock(58,418).distance(b),0)
        self.assertEqual(clock(60,420).distance(c),0)
        self.assertEqual(clock(27,400).distance(a),1)
        self.assertEqual(clock(28,401).distance(a),0)
        self.assertEqual(clock(89,389).distance(a),29)

    def test_squad_capture_updates_without_battle(self):
        bar=CostBar()
        bar.initial=dict(frameId=11,isRunning=False)
        fresh=dict(frameId=12,isRunning=False)
        bar.latest=Mock(side_effect=[bar.initial,fresh])
        self.assertEqual(bar.check_capture(),fresh)

    def test_stale_listener_before_start(self):
        io=Mock()
        cached=dict(frameId=208209,isRunning=False)
        error=CostBarError('采集未更新')
        error.__cause__=TimeoutError()
        with patch('costbar.socket.create_connection'),patch.object(
                CostBar,'latest',side_effect=[cached,cached,error]):
            with self.assertRaisesRegex(CostBarError,'ruler-app.exe'):
                prepare_battle(io,axis('16+13'),Log())
        io.begin_action.assert_not_called()
        io.send.assert_not_called()

    def test_failure_before_start(self):
        io=Mock()
        with patch('costbar.socket.create_connection',side_effect=ConnectionRefusedError):
            with self.assertRaisesRegex(CostBarError,'2606'):
                prepare_battle(io,axis('16+13'),Log())
        io.begin_action.assert_not_called()
        io.send.assert_not_called()

    def test_no_contact_if_disabled(self):
        io=Mock()
        with patch('costbar.socket.create_connection') as connect, \
             patch('hud.Reader.read',return_value=Hud(16,13,True,1)):
            p=dict(axis('16+13'),external_ruler=False)
            execute_effects(io,prepare_battle(io,p,Log()),Log())
            connect.assert_not_called()
        io.send.assert_not_called()

    def test_executor_uses_external_for_wait_and_records(self):
        io=Mock()
        io.grab.return_value=np.zeros(SHAPE,np.uint8)
        log=Log()
        with tempfile.TemporaryDirectory() as d,patch('effect.CostBar') as meter, \
             patch('hud.Reader.read',return_value=Hud(16,0,True,1)):
            log.path=Path(d)
            read=meter.return_value.__enter__.return_value.read
            read.side_effect=[StateMismatch(),reading(16,13,43)]
            execute_effects(io,axis('16+13','16+13'),log)
            records=json.loads((log.path/'effects.json').read_text('utf8'))
            self.assertEqual([row['observed_dp'] for row in records],[[16,13]]*2)
            self.assertTrue(all(row['external_ruler'] and row['accepted'] for row in records))
            self.assertEqual(io.grab.call_count,2)
            io.send.assert_not_called()
            io.space.assert_not_called()

    @patch('effect.time.sleep')
    @patch('effect.selected',return_value=True)
    @patch('effect.pointing',return_value=False)
    def test_stepping_and_overshoot(self,*_):
        for target,states,error in [
                ('16+2',[(16,0,30,30),(16,2,32,30)],None),
                ('16+1',[(16,0,30,30),(16,2,32,30)],'错过目标'),
                ('26+0',[(25,29,329,31),(25,30,330,31),(26,0,331,30)],None),
                ('16+15',[(16,13,43,30),(16,15,45,30)],'跨帧')]:
            with self.subTest(target=target):
                io=Mock()
                io.grab.return_value=np.zeros(SHAPE,np.uint8)
                p=axis(target)
                a=compile_live(p)[0]
                a.step_before=True
                meter=CostBar()
                meter.last_id=None
                # Every paused sample requires a second, newer capture.
                meter.latest=Mock(side_effect=[
                    snapshot(tick,2*i+n,elapsed,period,559064 if elapsed==331 else 0)
                    for i,(_,tick,elapsed,period) in enumerate(states) for n in (1,2)])
                with patch('effect.Reader.read',side_effect=[Hud(dp,0,True,1) for dp,*_ in states]):
                    s=Seeker(io,p,Log(),meter)
                    s.deadline=float('inf')
                    if error:
                        with self.assertRaisesRegex(RuntimeError,error):s.reach(a,True)
                    else:
                        s.reach(a,True)
                        self.assertEqual(s.r.distance(a),0)
                    self.assertEqual(io.press.call_count,len(states)-1)
                    io.space.assert_not_called()

    def test_running_to_paused(self):
        meter=CostBar()
        meter.last_id=90
        meter.latest=Mock(side_effect=[
            snapshot(12,91,42,battleState='1x_running'),
            snapshot(13,92,43,battleState='1x_running'),snapshot(13,93,43)])
        p=axis('16+13')
        a=compile_live(p)[0]
        r=Ruler(p,meter.read(Hud(16,0,False,1),SHAPE))
        self.assertEqual(r.distance(a),1)
        r.observe(meter.read(Hud(16,0,True,1),SHAPE))
        self.assertEqual(r.distance(a),0)
        self.assertEqual(r.h.external.frame_id,93)

    def test_boundary_and_debit(self):
        p=axis('25+30','26+0','26+1','20+1')
        full,empty,one,drop=compile_live(p)
        r=Ruler(p,reading(25,29,329,31))
        self.assertEqual(r.distance(empty),2)
        r.observe(reading(25,30,330,31))
        self.assertEqual(r.distance(full),0)
        self.assertEqual(r.distance(empty),1)
        r.observe(reading(26,0,331,30,559064))
        self.assertEqual(r.frames,(2,))
        self.assertEqual(r.distance(empty),0)
        r.observe(reading(26,1,332))
        self.assertEqual(r.distance(one),0)
        self.assertGreater(r.distance(drop),0)
        r.observe(reading(20,1,332))
        self.assertEqual(r.distance(drop),0)
        with self.assertRaises(CostBarError):Ruler(p,reading(25,29,299)).distance(full)

    def test_early_hidden_frame_and_reset(self):
        p=axis('16+1')
        a=compile_live(p)[0]
        r=Ruler(p,reading(16,0,30))
        self.assertEqual(len(r.frames),2)
        self.assertEqual(r.distance(a),1)
        r.observe(reading(16,2,32))
        self.assertEqual(r.distance(a),-1)
        self.assertEqual(r.frames,(2,))
        for t in (2,62,31):
            with self.assertRaises(CostBarError):r.observe(reading(16,2,t))

    def test_mixed_logical_sync_does_not_use_app_timer_as_F(self):
        p=dict(axis('16+13','F43'),stage_initial_dp=15)
        r=Ruler(p,reading(16,12,912))
        self.assertEqual(r.frames,(42,))
        r.observe(reading(16,13,913))
        self.assertEqual([r.distance(a) for a in compile_live(p)],[0,0])
        r=Ruler(dict(p,sync='anchor',start_frame=330),reading(25,30,330,31))
        r.observe(reading(26,0,331,30,559064))
        self.assertEqual(r.frames,(331,))

    @unittest.skipUnless((ROOT/'local/compare-ruler/ruler.json').exists(),'需要本机费用尺实测记录')
    def test_replay(self):
        data=json.loads((ROOT/'local/compare-ruler/ruler.json').read_text('utf8'))
        p=dict(axis('16+13','F43'),stage_initial_dp=15)
        a,b=compile_live(p)
        r=None
        checks=0
        for item in data:
            if not item['isRunning'] or item['currentFrame'] is None:continue
            s=Sample.parse(item)
            f=s.elapsed
            h=Hud(15+(f-int(f>=331))//30,s.tick,True,1,s)
            if r is None:r=Ruler(p,h)
            else:r.observe(h)
            self.assertIn(f,r.frames)
            if f==43:
                self.assertEqual((r.distance(a),r.distance(b)),(0,0))
                checks+=1
        self.assertGreater(checks,0)
        self.assertGreater(r.frames[0],331)
