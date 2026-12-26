import json
import unittest
from unittest.mock import Mock, patch

import cv2 as cv

from effect import Seeker, pointing
from hud import Reader, Hud
from plan import ROOT, compile_live
from test_axis import Log


class DialTests(unittest.TestCase):
    def test_only_cost_during_direction_selection(self):
        s=Seeker.__new__(Seeker)
        s.io=Mock()
        s.reader=Mock()
        sample=Hud(16,4,True,1)
        s.h=sample
        s.reader.read_cost.side_effect=[16,15,None,None,None]
        s.snapshot(dial=True)
        self.assertIs(s.h,sample)
        with self.assertRaisesRegex(RuntimeError,'费用改变'):
            s.snapshot(dial=True)
        with self.assertRaisesRegex(RuntimeError,'费用不可读'):
            s.snapshot(dial=True)
        s.reader.read.assert_not_called()

    @patch('effect.time.sleep')
    def test_3_8_top_right_dial(self,_):
        d=ROOT/'local/20261226-095739-694118'
        files=[d/'release-184.jpg',d/'01-stop.jpg',
               ROOT/'local/20261226-100108-236536/01-after.jpg']
        if not all(f.exists() for f in [*files,d/'plan.json']):
            self.skipTest('需要 3-8 右上方向盘的本机演习记录')
        plan=json.loads((d/'plan.json').read_text('utf8'))
        for size in ((1920,1080),(1280,720)):
            before,dial,after=[cv.resize(cv.imread(str(f)),size,interpolation=cv.INTER_AREA)
                               for f in files]
            self.assertTrue(pointing(dial,after_drag=True))
            if size==(1920,1080):
                self.assertFalse(Reader.is_paused(dial))
            for visible in (True,False):
                with self.subTest(size=size,dial=visible):
                    io=Mock()
                    io.grab.side_effect=[before,dial if visible else before,after]
                    s=Seeker(io,plan,Log())
                    s.stroke=Mock()
                    a=compile_live(plan)[0]
                    with patch.object(Reader,'is_paused',side_effect=AssertionError('方向盘期间不读暂停')):
                        if visible:
                            s.aim(a)
                        else:
                            with self.assertRaisesRegex(RuntimeError,'未确认方向盘'):
                                s.aim(a)
                    s.stroke.assert_called_once()
                    if visible:
                        s.commit(1,a)
                        self.assertEqual(s.stroke.call_count,2)
                        self.assertEqual((s.h.dp,s.h.tick,s.h.paused),(13,4,True))
                    io.space.assert_not_called()
