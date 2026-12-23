import json,unittest
from unittest.mock import Mock,patch
import cv2,pc
from plan import ROOT,compile_plan
from test_axis import Log
from effect import Seeker

class H7(unittest.TestCase):
    @patch('effect.time.sleep')
    def test_obstacle(self,_):
        d=ROOT/'local/20261223-190106-823035'
        if not (d/'01-stop.jpg').exists():self.skipTest('H7-1 screenshots needed')
        p=json.loads((d/'plan.json').read_text(encoding='utf8'))
        p.update(sync='anchor',start_frame=32)
        p['actions'][0].update(face='N',cost=5)
        a=compile_plan(p)[0]
        io=Mock()
        io.grab.side_effect=[cv2.imread(str(d/f)) for f in ('release-32.jpg','01-stop.jpg')]
        s=Seeker(io,p,Log())
        s.stroke=Mock()
        s.aim(a)
        s.stroke.assert_not_called()
        s.commit(1,a)
        s.stroke.assert_called_once()
        self.assertTrue(s.data[0]['accepted'])
        self.assertEqual((s.h.dp,s.h.tick,s.r.frames),(6,1,(32,)))

    @patch('effect.time.sleep')
    def test_right_box_confirmation(self,_):
        d=ROOT/'local/20261223-215957-237048'
        if not (d/'20-observed-later.jpg').exists():self.skipTest('H7-1 box screenshots needed')
        p=json.loads((d/'plan.json').read_text(encoding='utf8'))
        a=compile_plan(p)[19]
        io=Mock()
        io.grab.side_effect=[cv2.imread(str(d/f)) for f in ('20-select.jpg','20-observed-later.jpg')]
        s=Seeker(io,p,Log())
        s.stroke=Mock()
        s.aim(a)
        self.assertEqual((s.h.dp,s.h.tick),(59,1))
        s.commit(20,a)
        s.stroke.assert_called_once()
        self.assertTrue(s.data[-1]['accepted'])
        self.assertEqual((s.h.dp,s.h.tick),(54,1))

    def test_unreadable_keeps_last_frame(self):
        s=Seeker.__new__(Seeker)
        s.io=Mock()
        last=object()
        s.io.grab.side_effect=[object(),object(),last]
        s.reader=Mock()
        s.reader.read.return_value=None
        with self.assertRaisesRegex(RuntimeError,'费用条不可读'):s.snapshot()
        self.assertIs(s.im,last)

    @patch('pc.win32api.SetCursorPos')
    @patch('pc.gui')
    def test_pointer_near_fee(self,g,put):
        c=pc.Client.__new__(pc.Client)
        c.h=42
        c.check=Mock(return_value=(1920,1080))
        c.center=c.log=Mock()
        c.dev=Mock()
        c.dev.post_screencap.return_value.wait.return_value.get.return_value.shape=(1080,1920,3)
        g.GetCursorPos.return_value=(600,450)
        c.begin_action()
        g.ScreenToClient.return_value=(1713,736)
        g.ClientToScreen.return_value=(1536,983)
        g.WindowFromPoint.return_value=42
        for active,c.write,c.down in [(False,True,False),(True,False,False),(True,True,True)]:
            c.grab(active)
        c.down=False
        c.grab(True)
        g.ClientToScreen.assert_called_once_with(42,(960,540))
        put.assert_called_once_with((1536,983))
        g.ScreenToClient.return_value=(960,540)
        c.grab(True)
        put.assert_called_once()
        g.GetCursorPos.side_effect=[(1536,983),(600,450)]
        c.end_action()
        put.assert_called_with((600,450))

    def test_zero_tick(self):
        a=compile_plan(dict(stage='H7-1',actions=[[{'dp':21,'tick':0},'skill',3,4]]))[0]
        s=Seeker.__new__(Seeker)
        s.plan={}
        s.h=Mock(dp=21,tick=0)
        s.r=Mock(frames=(330,331))
        self.assertFalse(s.acceptable_frame(a))
        s.plan['allow_ambiguous']=True
        self.assertTrue(s.acceptable_frame(a))
        s.h.tick=1
        self.assertFalse(s.acceptable_frame(a))

    @patch('pc.win32api.SetCursorPos')
    @patch('pc.gui.GetCursorPos')
    def test_restore(self,get,put):
        c=pc.Client.__new__(pc.Client)
        c.down=False
        c.center=Mock()
        get.side_effect=[(521,35),(101,44),(521,35),(71,87),(999,801),(71,87)]
        for pos in [(521,35),(71,87)]:
            c.begin_action()
            c.end_action()
            put.assert_called_with(pos)
        self.assertEqual(put.call_count,2)

    @patch('pc.win32api.SetCursorPos')
    def test_focus_lost(self,put):
        c=pc.Client.__new__(pc.Client)
        c.down=False
        c.saved_cursor=(80,90)
        c.center=Mock(side_effect=InterruptedError)
        with self.assertRaises(InterruptedError):c.end_action()
        put.assert_not_called()

    @unittest.skipUnless((ROOT/'local/20261223-200151-634465/09-stop.jpg').exists(),'需要 H7-1 行铃截图')
    def test_left_edge_direction(self):
        from effect import pointing,selected
        d=ROOT/'local/20261223-200151-634465'
        p=json.loads((d/'plan.json').read_text(encoding='utf8'))
        a=compile_plan(p)[8]
        def shot(name):return cv2.imread(str(d/(name+'.jpg')))
        for name,expected in [('09-stop',True),('06-select',True),('09-before',False),
                              ('07-select',False),('08-select',False),('08-after',False)]:
            im=shot(name)
            for w in [960,1280,1600,1920,2560]:
                with self.subTest(name=name,width=w):
                    scaled=cv2.resize(im,(w,w*9//16),interpolation=cv2.INTER_AREA)
                    self.assertEqual(pointing(scaled),expected)
        io=Mock()
        io.grab.side_effect=[shot('09-before'),shot('09-stop')]
        seeker=Seeker(io,p,Log())
        seeker.stroke=Mock()
        seeker.aim(a)
        self.assertEqual(a.tile,(1,4))
        self.assertTrue(selected(seeker.im))
        self.assertEqual((seeker.h.dp,seeker.h.tick,seeker.h.paused),(21,0,True))
        seeker.stroke.assert_called_once()
        io.afa_select.assert_not_called()

    @unittest.skipUnless((ROOT/'local/20261223-212646-479700/16-stop.jpg').exists(),'需要 H7-1 第 16 步截图')
    @patch('effect.time.sleep')
    def test_one_tick_skill(self,_):
        from dataclasses import replace
        import time
        from hud import Reader
        from effect import ready
        d=ROOT/'local/20261223-212646-479700'
        p=json.loads((d/'plan.json').read_text(encoding='utf8'))
        a=compile_plan(p)[15]
        base=cv2.imread(str(d/'16-before.jpg'))
        panel=cv2.imread(str(d/'16-stop.jpg'))
        hud=Reader().read(base)
        self.assertEqual((hud.dp,hud.tick,a.dp,a.tick),(21,3,21,4))
        for marks in ([4],[3,4],[5],[]):
            with self.subTest(marks=marks):
                io=Mock()
                io.grab.side_effect=[base,base]+[panel]*(3+len(marks))
                io.afa_select.side_effect=lambda point:time.monotonic()
                s=Seeker(io,p,Log())
                s.stroke=Mock()
                s.deadline=time.monotonic()+10
                s.reader=Mock()
                s.reader.read.side_effect=[hud,hud,replace(hud,tick=3 if marks else 4)]+[
                    replace(hud,tick=t) for t in marks]
                with patch('effect.ready',side_effect=lambda im,pt:s.h.tick==4 and ready(im,pt)) as check:
                    if marks and marks[-1]==4:
                        s.aim(a)
                        self.assertEqual(s.h.tick,4)
                        check.assert_called_once()
                    else:
                        with self.assertRaisesRegex(RuntimeError,'错过目标|期间时间或费用改变'):s.aim(a)
                        check.assert_not_called()
                events=[c[0] for c in io.method_calls if c[0] in ('afa_select','space')]
                self.assertEqual(events,['afa_select'])
                self.assertEqual([chr(c.args[0]) for c in io.press.call_args_list],['R']*len(marks))
                io.afa_select.assert_called_once_with(a.path[0])
                s.stroke.assert_not_called()
                self.assertTrue(s.h.paused)

    @unittest.skipUnless((ROOT/'local/20261223-214544-537136/16-stop.jpg').exists(),'需要 H7-1 第 16 步截图')
    @patch('effect.time.sleep')
    def test_six_ticks_afa_finish(self,_):
        from dataclasses import replace
        import time
        from hud import Reader
        d=ROOT/'local/20261223-214544-537136'
        p=json.loads((d/'plan.json').read_text(encoding='utf8'))
        a=compile_plan(p)[15]
        base=cv2.imread(str(d/'16-before.jpg'))
        panel=cv2.imread(str(d/'16-stop.jpg'))
        hud=Reader().read(base)
        self.assertEqual((hud.dp,hud.tick,a.dp,a.tick),(21,3,21,9))
        for final in (9,10):
            io=Mock()
            io.afa_select.side_effect=lambda point:time.monotonic()
            io.grab.side_effect=[base,base]+[panel]*16
            s=Seeker(io,p,Log())
            s.deadline=time.monotonic()+10
            s.stroke=Mock()
            s.reader=Mock()
            s.reader.read.side_effect=[hud]*3+[
                replace(hud,tick=t,paused=False) for t in [3,4,5,6,7]
            ]+[replace(hud,tick=t) for t in (7,8,8,final)]

            if final==9:s.aim(a)
            else:
                with self.assertRaisesRegex(RuntimeError,'错过目标'):s.aim(a)
            self.assertEqual([c[0] for c in io.method_calls if c[0] in ('afa_select','space')],
                             ['afa_select','space','space'])
            self.assertEqual([chr(c.args[0]) for c in io.press.call_args_list],['T','R','R'])
            self.assertTrue(s.h.paused)
            self.assertEqual(s.h.tick,final)
            s.stroke.assert_not_called()
