import unittest
from unittest.mock import Mock
import cv2 as cv
import numpy as np
from effect import selected, pointing
from hud import Reader
from paths import ROOT
from pc import center_target
from runner import prepare_battle


class SmallScreen(unittest.TestCase):
    def test_window(self):
        rect=(50,50,1350,826)
        origin=(60,96)
        size=(1280,720)
        self.assertEqual(center_target((0,0,1280,720),rect,origin,size),(-10,-46))
        self.assertEqual(center_target((-1920,0,0,1080),rect,origin,size),(-1610,152))

    def test_soft_divider(self):
        im=np.zeros((720,1280,3),np.uint8)
        im[330:336,:245]=(85,60,35)
        im[330:336,:180]=(120,65,30)
        self.assertTrue(selected(im))
        im[331:336]=0
        self.assertFalse(selected(im))
        im[327:363,:245]=(85,60,35)
        im[327:363,:180]=(120,65,30)
        self.assertFalse(selected(im))

    def test_bad_layout(self):
        io=Mock()
        im=np.zeros((720,1280,3),np.uint8)
        im[39:68,1198:1218]=255
        io.grab.return_value=im
        with self.assertRaisesRegex(RuntimeError,'费用区.*1280×720.*100%'):
            prepare_battle(io,{},Mock())
        io.send.assert_not_called()

    def test_replay(self):
        reader=Reader()
        for name in ('20261224-000352-684591/01-before.jpg',
                     '20261220-000453-417664/08-after.jpg',
                     '20261223-215957-237048/20-select.jpg'):
            f=ROOT/'local'/name
            if not f.exists():self.skipTest('需要本地演习记录')
            src=cv.imread(str(f))
            small=cv.resize(src,(1280,720),interpolation=cv.INTER_AREA)
            a,b=reader.read(src),reader.read(small)
            self.assertEqual((a.dp,a.tick,a.paused),(b.dp,b.tick,b.paused))
            self.assertEqual(selected(src),selected(small))
            self.assertEqual(pointing(src),pointing(small))
