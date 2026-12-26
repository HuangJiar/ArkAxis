import json
import unittest
from unittest.mock import Mock,patch

import cv2 as cv
from cards import ready
from effect import Seeker
from hud import Hud
from pc import Client
from plan import ROOT,compile_live
from test_axis import Log


class ReadyPointerTests(unittest.TestCase):
    @patch('pc.time.sleep')
    @patch('pc.win32api.SetCursorPos')
    @patch('pc.gui')
    def test_cursor_bounds(self,g,put,_):
        c=Client.__new__(Client)
        c.h=42
        c.log=Mock()
        c.write=True
        c.down=False
        c.saved_cursor=(800,40)
        c.check=Mock(return_value=(1920,1080))
        g.ScreenToClient.return_value=(1245,639)
        g.ClientToScreen.return_value=(1056,983)
        g.WindowFromPoint.return_value=42
        button=(.64619,.55110)
        self.assertTrue(c.clear_ready_pointer(button))
        g.ClientToScreen.assert_called_once_with(42,(480,540))
        put.assert_called_once_with((1056,983))
        c.down=True
        self.assertFalse(c.clear_ready_pointer(button))
        c.down=False
        g.ScreenToClient.return_value=(800,60)
        self.assertFalse(c.clear_ready_pointer(button))
        put.assert_called_once()

    @patch('effect.time.sleep')
    @patch('effect.selected',return_value=True)
    @patch('effect.pointing',return_value=False)
    @patch('effect.ready')
    def test_retry_only_under_same_pause(self,check,*_):
        a=Mock(kind='skill',path=[None,(.64619,.55110)])
        for moved,paused,tick,visible in [(False,True,0,True),(True,False,0,True),
                (True,True,1,True),(True,True,0,False),(True,True,0,True)]:
            with self.subTest(moved=moved,paused=paused,tick=tick,visible=visible):
                s=Seeker.__new__(Seeker)
                s.h=Hud(25,0,True,1)
                s.plan={}
                s.im=None
                s.r=Mock(frames=(123,))
                s.log=Log()
                s.io=Mock()
                s.io.clear_ready_pointer.return_value=moved
                s.snapshot=Mock(side_effect=lambda:setattr(s,'h',Hud(25,tick,paused,1)))
                check.side_effect=[False,visible]
                if moved and paused and tick==0 and visible:
                    s.check_skill_ready(a)
                else:
                    with self.assertRaisesRegex(RuntimeError,'未开技能'):
                        s.check_skill_ready(a)
                self.assertEqual(s.snapshot.call_count,int(moved))
                s.io.afa_select.assert_not_called()
                s.io.space.assert_not_called()
                s.io.send.assert_not_called()

    @patch('effect.time.sleep')
    def test_ea_ex_3_replay(self,_):
        d=ROOT/'local/20261226-110125-088850'
        paths=[d/'14-stop.jpg',d/'13-select.jpg']
        if not all(f.exists() for f in paths+[d/'plan.json']):
            self.skipTest('需要 EA-EX-3 调香师选人截图')
        plan=json.loads((d/'plan.json').read_text('utf8'))
        a=compile_live(plan)[10]
        covered,clear=[cv.imread(str(f)) for f in paths]
        self.assertFalse(ready(covered,a.path[1]))
        # Simulate the same paused frame with the unobscured READY strip.
        sample=covered.copy()
        sample[665:733,1140:1350]=clear[665:733,1140:1350]
        io=Mock()
        io.grab.side_effect=[covered,sample]
        io.clear_ready_pointer.return_value=True
        s=Seeker(io,plan,Log())
        s.check_skill_ready(a)
        self.assertEqual((s.h.dp,s.h.tick,s.h.paused),(25,0,True))
        io.clear_ready_pointer.assert_called_once_with(a.path[1])
        io.send.assert_not_called()
