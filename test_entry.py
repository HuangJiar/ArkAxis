import unittest
from unittest.mock import Mock,patch
import cv2 as cv
import numpy as np
from paths import RESOURCE,ROOT
from runner import prepare_battle,squad_button
from hud import Hud
from test_axis import Log


def squad(kind):
    f=RESOURCE/'template/Battle/StartButton'/f'BattleStart{kind}.png'
    if not f.exists():raise unittest.SkipTest('需要 MAA 编队按钮模板')
    t=cv.imdecode(np.fromfile(str(f),np.uint8),cv.IMREAD_COLOR)
    im=np.zeros((720,1280,3),np.uint8)
    h,w=t.shape[:2]
    im[366:366+h,1038:1038+w]=t
    return im


@patch('runner.time.sleep')
class EntryTests(unittest.TestCase):
    def test_replay(self,_):
        files=[ROOT/'local/entry-squad.png',ROOT/'local/20261224-000352-684591/00-start.jpg']
        if not all(f.exists() for f in files):self.skipTest('需要本地编队和关内截图')
        start,paused=[cv.imread(str(f)) for f in files]
        for size in [(1280,720),(1920,1080),(2560,1440)]:
            exercise,point=squad_button(cv.resize(start,size))
            self.assertTrue(exercise)
            self.assertAlmostEqual(point[0],.862,places=2)
        io=Mock()
        io.grab.side_effect=[start,start,np.zeros_like(start),paused,paused]
        prepare_battle(io,{},Log())
        self.assertEqual([c.args[0] for c in io.send.call_args_list],['down','up'])
        self.assertEqual(io.grab.call_count,5)
        io.space.assert_not_called()
        io.end_action.assert_called_once()

    def test_refuse(self,_):
        for plan,frame in [
                           ({'_resume':{'first':2}},squad('Exercise')),
                           ({},np.zeros((720,1280,3),np.uint8))]:
            io=Mock()
            io.grab.return_value=frame
            with self.assertRaises(RuntimeError):prepare_battle(io,plan,Log())
            io.send.assert_not_called()

    @patch('runner.Reader.read',return_value=Hud(10,1,True,False,1.))
    def test_direct_start_still_checks_practice(self,*_):
        io=Mock()
        with self.assertRaisesRegex(RuntimeError,'演习标志'):prepare_battle(io,{},Log())
        io.send.assert_not_called()

    def test_changed(self,_):
        io=Mock()
        io.grab.side_effect=[squad('Exercise'),squad('Normal')]
        with self.assertRaisesRegex(RuntimeError,'发生变化'):prepare_battle(io,{},Log())
        io.send.assert_not_called()
        io.end_action.assert_called_once()

    @patch('runner.Reader.read',return_value=Hud(10,1,True,True,1.))
    def test_already_paused(self,*_):
        io=Mock()
        prepare_battle(io,{},Log())
        prepare_battle(io,{'_resume':{'first':2}},Log())
        io.send.assert_not_called()

    @patch('runner.Reader.read')
    def test_loading(self,read,_):
        io=Mock()
        io.grab.return_value=squad('Normal')
        paused=Hud(10,1,True,False,1.)
        read.side_effect=[None,None,Hud(10,0,False,False,1.),paused,paused]
        plan={'practice':True}
        effective=prepare_battle(io,plan,Log())
        self.assertFalse(effective['practice'])
        self.assertTrue(plan['practice'])
        self.assertEqual(io.send.call_count,2)
        io.space.assert_not_called()

    def test_timeout_no_retry(self,_):
        io=Mock()
        io.grab.return_value=squad('Exercise')
        with patch('runner.time.monotonic',side_effect=[0,0,91]):
            with self.assertRaisesRegex(RuntimeError,'未再次点击'):prepare_battle(io,{},Log())
        self.assertEqual(io.send.call_count,2)
