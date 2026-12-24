import unittest
from unittest.mock import Mock,patch
import cv2
import numpy as np
import pc
from hud import battle_pause_state
from paths import ROOT
from runner import pause_on_stop,watch_stop
from test_axis import Log


def frame(running):
    im=np.zeros((720,1280,3),np.uint8)
    icon=im[38:69,1184:1231]
    if running:
        icon[:,9:16]=240
        icon[:,30:37]=240
    else:
        cv2.fillConvexPoly(icon,np.array([[8,0],[8,30],[42,15]]),(240,240,240))
    return im


class StopTests(unittest.TestCase):
    def setUp(self):
        self.io=Mock(settle_until=0)
        self.log=Log()

    @patch('runner.time.sleep')
    def test_pause_once(self,_):
        self.io.grab.side_effect=[frame(True),frame(True),frame(True),frame(False)]
        pause_on_stop(self.io,self.log)
        self.io.press.assert_called_once_with(32,.035)
        self.io.release.assert_called_once()
        self.assertIn('自动暂停并确认',self.log.lines[-1])

    @patch('runner.time.sleep')
    def test_no_toggle(self,_):
        for im in [frame(False),np.zeros_like(frame(True)),InterruptedError('失焦')]:
            self.io.grab.side_effect=[im]*6
            pause_on_stop(self.io,self.log)
            self.io.press.assert_not_called()

    @patch('runner.time.sleep')
    def test_no_retry(self,_):
        self.io.grab.return_value=frame(True)
        pause_on_stop(self.io,self.log)
        self.io.press.assert_called_once()
        self.assertIn('未确认暂停',self.log.lines[-1])

    @patch('pc.key',return_value=True)
    def test_held(self,_):
        io=pc.Client.__new__(pc.Client)
        io.cancel=lambda:False
        with self.assertRaises(pc.EmergencyStop):io.check(True)
        io.stopping=True
        io.h=123
        with patch('pc.gui.IsWindow',return_value=False):
            with self.assertRaisesRegex(RuntimeError,'窗口消失'):io.check(True)

    @patch('pc.key',return_value=True)
    def test_latched(self,_):
        done=Mock()
        done.wait.return_value=False
        pressed=Mock()
        watch_stop(done,pressed)
        pressed.set.assert_called_once()

    def test_recordings(self):
        d=ROOT/'local/20261219-143543-480330'
        if not d.exists():self.skipTest('需要运行截图')
        for file,expected in [('00-start.jpg',True),('01-after.jpg',False),('01-select.jpg',False)]:
            im=cv2.imread(str(d/file))
            self.assertIs(battle_pause_state(im),expected)
