import unittest
from unittest.mock import Mock,patch
import cv2
import numpy as np
from cooldown import timers,Cooldown
from effect import execute_effects,Seeker
from plan import ROOT,compile_plan,resume_plan
from studio import parse,pretty
from hud import Hud
from test_axis import Log


def axis(*actions):
    return dict(stage='0-2',actions=list(actions),allow_ambiguous=True)


def wait(t):
    return dict(op='wait',at=parse(t))


class ExtraTiming(unittest.TestCase):
    def test_parse(self):
        self.assertEqual(pretty(parse('CD59.1')),'CD59.1')
        p=axis(wait('2+0'),dict(op='过1帧'),wait('2+0'))
        self.assertEqual(compile_plan(resume_plan(p,1))[0].kind,'pulse')
        p=axis(wait('5+0'),wait('CD60'),wait('CD59.1'))
        with self.assertRaisesRegex(ValueError,'单独执行'):compile_plan(p)
        self.assertEqual(compile_plan(resume_plan(p,1))[1].cd,591)
        with self.assertRaises(ValueError):compile_plan(axis(wait('CD59.1'),wait('CD60')))
        with self.assertRaises(ValueError):parse('CD59.11')

    @patch('effect.time.sleep')
    @patch('effect.selected',return_value=True)
    @patch('effect.pointing',return_value=False)
    @patch('effect.Reader.read',return_value=Hud(11,0,True,1))
    def test_single_T_no_postcheck(self,read,*_):
        io=Mock()
        execute_effects(io,axis(wait('11+0'),{'op':'pulse'}),Log())
        io.press.assert_called_once_with(ord('T'),.040)
        self.assertEqual(read.call_count,1)
        io.space.assert_not_called()

    @patch('effect.time.sleep')
    @patch('effect.pointing',return_value=False)
    @patch('effect.Reader.read',return_value=Hud(11,0,True,1))
    def test_pulse_then_same_display(self,*_):
        io=Mock()
        p=axis(dict(op='slow_point',tile=[2,3]),wait('11+0'),dict(op='pulse'),wait('11+0'))
        with patch('effect.selected',side_effect=[False,True,False]),patch.object(Seeker,'afa_tap') as select:
            execute_effects(io,p,Log())
            self.assertEqual(select.call_args.args[0],compile_plan(p)[0].slow_point)
        io.press.assert_called_once_with(ord('T'),.040)
        io.space.assert_not_called()

    @patch('cooldown.timers')
    def test_ambiguous(self,read):
        read.return_value=[(100,600),(200,602)]
        with self.assertRaises(ValueError):Cooldown(None)
        read.return_value=[(300,600)]
        clock=Cooldown(None)
        for bad in [[],[(100,598),(200,597)],[(200,601)],[(200,390)]]:
            read.return_value=bad
            self.assertFalse(clock.update(None))
            self.assertEqual(clock.left,600)
        read.return_value=[(120,598)]
        self.assertTrue(clock.update(None))
        self.assertEqual(clock.left,598)

    def shot(self,name):
        f=ROOT/'local/20261219-150948-804932'/name
        if not f.exists():self.skipTest('需要本地冷却截图')
        return cv2.imread(str(f))

    def test_real_cooldowns(self):
        for name,values in [('02-after.jpg',[600,647]),('03-select.jpg',[591,639])]:
            im=self.shot(name)
            for w in (1280,1600,1920,2560):
                self.assertEqual([v for x,v in timers(cv2.resize(im,(w,w*9//16)))],values)

    @patch('effect.Reader.read',return_value=Hud(99,0,True,1))
    @patch('ruler.economy',return_value=(0,0,99))
    def test_cap_and_no_regen(self,*_):
        io=Mock()
        io.grab.return_value=self.shot('02-after.jpg')
        p=axis(wait('CD64.7'),wait('CD64.7'))
        execute_effects(io,p,Log())
        io.space.assert_not_called()
        io.press.assert_not_called()
        io.send.assert_not_called()

    @patch('effect.time.sleep')
    @patch('effect.pointing',return_value=False)
    @patch('effect.Reader.read',return_value=Hud(99,0,True,1))
    def test_cd_progress_no_dp_change(self,*_):
        io=Mock()
        io.grab.return_value=self.shot('02-after.jpg')
        p=axis(wait('CD64.6'))
        with patch('cooldown.timers',side_effect=lambda im:[(1129,646 if io.press.called else 647)]), \
             patch.object(Seeker,'afa_tap') as tap,patch('effect.selected',side_effect=lambda im:tap.called), \
             patch.object(Seeker,'clear_slow_panel') as clear:
            execute_effects(io,p,Log())
        io.press.assert_called_once_with(ord('R'),.040)
        clear.assert_called_once()
        io.space.assert_not_called()

    def test_editor(self):
        import tkinter as tk
        import studio
        root=tk.Tk()
        root.withdraw()
        self.addCleanup(root.destroy)
        with patch('studio.history',return_value={}):
            app=studio.Studio(root)
        app.plan=axis(wait('11+0'),wait('11+0'))
        app.index=0
        app.add_pulse()
        self.assertEqual(app.steps[1].kind,'pulse')
        self.assertIn('过1帧',app.tree.item('1','values'))
        app.plan=axis(wait('CD64.7'))
        app.refresh()
        self.assertIn('CD64.7',app.tree.item('0','values')[1])

    def test_no_bar(self):
        from hud import Reader
        reader=Reader()
        im=self.shot('02-after.jpg')
        im[811:821,1740:1920]=0
        im[811:821,1840:1900]=255
        reader.ignore_bar=True
        self.assertEqual(reader.read(im).dp,47)
        self.assertEqual(reader.read(im).tick,0)
