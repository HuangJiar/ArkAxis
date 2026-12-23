import unittest
from unittest.mock import patch
from hud import Hud
from plan import compile_plan,level
from ruler import Ruler,economy,fee_only,stage_base

def hud(dp,tick):
    return Hud(dp,tick,True,True,1)

class PortableFeeTests(unittest.TestCase):
    def setUp(self):
        self.game=patch('ruler.GAME',None)
        self.game.start()
        economy.cache_clear()
        self.addCleanup(self.game.stop)
        self.addCleanup(economy.cache_clear)
        self.plan=dict(stage='H7-1',actions=[
            {'op':'slow_point','tile':[4,2]},
            [{'dp':6,'tick':2},'skill',4,2],
            [{'dp':1,'tick':2},'retreat',4,2]])

    def test_no_base_with_cost_jumps(self):
        self.assertEqual(level('H7-1')['stageId'],'hard_07-01')
        self.assertEqual(economy('H7-1'),(None,30,99))
        self.assertTrue(fee_only(self.plan))
        _,skill,retreat=compile_plan(self.plan)
        r=Ruler(self.plan,hud(5,29))
        self.assertEqual(r.distance(skill),3)
        r.observe(hud(6,0))
        r.observe(hud(6,2))
        self.assertEqual(r.distance(skill),0)
        before=r.frames
        r.observe(hud(1,2))
        self.assertEqual(r.frames,before)
        self.assertEqual(r.distance(retreat),0)
        r.observe(hud(5,2))
        self.assertEqual(r.distance(skill),30)

    def test_zero_and_late(self):
        r=Ruler(self.plan,hud(0,0))
        self.assertEqual(len(r.frames),2)
        r.observe(hud(1,3))
        self.assertEqual(r.distance(compile_plan(self.plan)[2]),-1)
        with self.assertRaises(RuntimeError):r.observe(hud(1,2))

    def test_mixed(self):
        self.plan['actions'].append([90,'skill',4,2])
        self.assertFalse(fee_only(self.plan))
        with self.assertRaisesRegex(ValueError,'初始费用'):stage_base(self.plan)
        for extra in (dict(stage_initial_dp=10),dict(natural_at_start=1),dict(sync='anchor',start_frame=32)):
            r=Ruler(dict(self.plan,**extra),hud(11,1))
            self.assertEqual(r.frames,(32,))
