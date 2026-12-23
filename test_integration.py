"""Offline checks for the installed ArkLab and the live input safeguards."""
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import bridge
from effect import Seeker
from plan import ROOT, compile_plan
from studio import expand
from test_axis import Log, Mock, example


class GuardTests(unittest.TestCase):
    def test_live_options_before_input(self):
        for key,value in [('practice',None),('practice',0),('allow_ambiguous','false'),
                          ('check_ready',[]),('pause_end',1),('late',-1),('lead',5)]:
            with self.subTest(key=key,value=value), self.assertRaises(ValueError):
                compile_plan({**example(),key:value})
        self.assertTrue(compile_plan(dict(example(),practice=False)))

    def test_redeployment_cost(self):
        plan=example()
        again=dict(expand(plan['actions'][0]),at=4200)
        plan['actions'].append(again)
        self.assertEqual([a.cost for a in compile_plan(plan)],[14,None,None,None])
        again['cost']=21
        self.assertEqual(compile_plan(plan)[-1].cost,21)
        self.assertEqual(bridge.export_plan(plan)['units']['月见夜']['observed']['cost'],14)

    def test_wrong_selection(self):
        plan=example()
        plan['actions'][1]=dict(expand(plan['actions'][1]),tile=[3,3])
        with self.assertRaisesRegex(ValueError,'格位'):
            bridge.export_plan(plan)

    def test_relative_cost_does_not_become_absolute(self):
        plan=example()
        plan['actions']=plan['actions'][:1]
        with self.assertRaisesRegex(ValueError,'相对轴'):
            bridge.export_plan(dict(plan,sync='relative'))

    def test_timeout_units(self):
        plan=dict(example(),timeout=10)
        self.assertNotIn('timeout',bridge.export_plan(plan))
        exported=bridge.export_plan(dict(plan,sim_timeout=600))
        self.assertEqual(exported['timeout'],600)
        imported=bridge.import_plan(exported)
        self.assertNotIn('timeout',imported)
        self.assertEqual(bridge.export_plan(imported),exported)

    def test_stale_or_duplicate_records(self):
        plan=example()
        data=bridge.export_plan(plan)
        row=dict(actions=data['actions'],inputs=[[187,0,16,6],[1400,1,42,19],[1500,2,45,29]])
        report=dict(data,rows=[row])
        with self.assertRaisesRegex(ValueError,'重新模拟'):
            bridge.resolved(dict(plan,team='114'),report)
        row['inputs'][1][1]=0
        with self.assertRaisesRegex(ValueError,'序号'):
            bridge.resolved(plan,report)

    @unittest.skipUnless((ROOT/'local/20261219-143543-480330/00-start.jpg').is_file(),'需要本机截图')
    def test_resume_capture_gap(self):
        io=Mock('00-start','00-start')
        s=Seeker(io,example(),Log())
        io.space=lambda _:None
        with patch('effect.time.monotonic',side_effect=[1.,2.]):
            with self.assertRaisesRegex(RuntimeError,'采样中断'):
                s.toggle(False)


class ArkLabTests(unittest.TestCase):
    @unittest.skipUnless((ROOT/'local/20261222-205703-808064/effects.json').exists(),'需要 UR-1 演习记录')
    def test_ur1_live_deployments(self):
        import cv2
        from hud import Reader
        from ruler import display
        folder=ROOT/'local/20261222-205703-808064'
        plan=json.loads((folder/'plan.json').read_text(encoding='utf8'))
        records=json.loads((folder/'effects.json').read_text(encoding='utf8'))
        reader=Reader()
        self.assertEqual(len(records),5)
        spent=0
        for i,(a,r) in enumerate(zip(compile_plan(plan),records,strict=True),1):
            before,after=[reader.read(cv2.imread(str(folder/f'{i:02}-{k}.jpg'))) for k in ('select','after')]
            self.assertTrue(before.paused and after.paused and r['verified'])
            frame,=r['confirmation']
            self.assertTrue(0<=frame-a.frame<=plan['late'])
            paid,tick=display(frame)
            self.assertEqual((before.dp,before.tick),(10+paid-spent,tick))
            self.assertEqual((after.dp,after.tick),(before.dp-a.cost,tick))
            spent+=a.cost

    def test_installed_preview(self):
        if not bridge.lab_ready(bridge.LAB):self.skipTest("未配置 ArkLab")
        plan=example()
        with tempfile.TemporaryDirectory(prefix='操作轴 test ') as folder, patch.object(bridge,'ROOT',Path(folder)):
            path,report=bridge.preview(plan)
            self.assertTrue((path/'replay.html').stat().st_size>1000)
            self.assertEqual(json.loads((path/'axis.json').read_text(encoding='utf8')),plan)
            self.assertFalse(report['rows'][0]['errors'])
            resolved=bridge.resolved(plan,report)
            self.assertEqual([a.frame for a in compile_plan(resolved)],[187,1400,1500])
            for key in ('portraits','cards'):
                self.assertEqual(resolved[key],plan[key])
