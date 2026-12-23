import unittest
from unittest.mock import Mock,patch
import cv2
import bridge, portraits
from cards import locate
from effect import Seeker
from plan import ROOT,compile_plan
from studio import loadfile
from test_axis import example

class Precision(unittest.TestCase):
    @unittest.skipUnless((ROOT/'local/20261222-220809-057160/02-after.jpg').exists(),'需要 UR-8 实机截图')
    @patch('effect.time.sleep')
    def test_ur8_four_inputs_same_frame(self,_):
        import time
        from test_axis import Log
        d=ROOT/'local/20261222-220552-176487'
        e=ROOT/'local/20261222-220809-057160'
        p=loadfile(d/'plan.json')
        p.update(sync='anchor',start_frame=1352,initial_dp=31)
        files=[d/'release-1352.jpg',d/'03-select.jpg',d/'03-after.jpg',
               d/'04-select.jpg',d/'04-after.jpg',d/'04-after.jpg',e/'00-start.jpg',
               e/'01-select.jpg',e/'01-select.jpg',e/'01-after.jpg',e/'02-before.jpg',
               e/'02-select.jpg',e/'02-select.jpg',e/'02-after.jpg']
        io=Mock()
        io.grab.side_effect=[cv2.imread(str(f)) for f in files]
        io.afa_select.side_effect=lambda point:time.monotonic()
        s=Seeker(io,p,Log())
        s.stroke=Mock()
        for i,a in enumerate(compile_plan(p)[2:],3):
            s.aim(a)
            s.commit(i,a)
        self.assertEqual(io.afa_select.call_count,2)
        self.assertEqual([x['confirmation'] for x in s.data],[[1352]]*4)
        self.assertEqual([x['observed_dp'] for x in s.data],[[31,1],[16,1],[0,1],[0,1]])
        self.assertTrue(all(x['accepted'] for x in s.data))
        self.assertEqual(s.h.dp,8)

    def test_per_deployment_lead(self):
        p=example()
        p['deploy_lead']=2
        p['actions'][0]=dict(at=32,op='deploy',name='月见夜',tile=[2,3],face='R',deploy_lead=3)
        self.assertEqual([s.deploy_lead for s in compile_plan(p)],[3,2,2])
        p['actions'][0]['deploy_lead']=0
        with self.assertRaises(ValueError):compile_plan(p)

    @patch('effect.time.sleep')
    @patch('effect.pointing',return_value=False)
    @patch('effect.ready',return_value=True)
    def test_same_frame_gate(self,*_):
        for op in ['skill','retreat']:
            a=compile_plan(dict(stage='UR-8',actions=[[1352,op,8,5]]))[0]
            for end in [1352,1353]:
                s=Seeker.__new__(Seeker)
                s.plan={}
                s.estimated=False
                s.h=Mock(paused=True,dp=0)
                s.io=Mock()
                s.stroke=Mock()
                s.r=Mock(frames=(1352,))
                s.r.distance.return_value=0
                s.im=None
                s.log=Mock()
                s.state=Mock(return_value='paused')
                s.snapshot=lambda:setattr(s.r,'frames',(end if s.io.afa_select.called else 1352,))
                with patch('effect.selected',side_effect=[True,False,False,True]):
                    if end==1352:s.aim(a)
                    else:
                        with self.assertRaisesRegex(RuntimeError,'同帧选人期间'):s.aim(a)
                s.io.afa_select.assert_called_once_with(a.path[0])
                s.stroke.assert_not_called()

    def test_tile_only(self):
        actions=[{'at':1400,'op':'skill','tile':[2,3]},[1500,'retreat',2,3]]
        p=dict(stage='0-2',actions=actions)
        steps=compile_plan(p)
        self.assertEqual([s.path for s in steps],[s.path for s in compile_plan(example())[1:]])
        with self.assertRaisesRegex(ValueError,'部署记录'):bridge.export_plan(p)
        with self.assertRaises(ValueError):compile_plan(dict(stage='0-2',actions=[{'at':1,'op':'skill'}]))

    def test_tile_reuse(self):
        p=example()
        p['actions'][1:]=[[1400,'技能',[2,3]],[1500,'retreat',2,3],
                          [1600,'deploy','玫兰莎',2,3,'R'],[1800,'skill',2,3]]
        self.assertEqual([a[2] for a in bridge.export_plan(p)['actions']],['月见夜']*3+['玫兰莎']*2)
        self.assertEqual(p['actions'][-1],[1800,'skill',2,3])

    def test_last_frame(self):
        s=Seeker.__new__(Seeker)
        s.io=Mock()
        s.h=Mock(paused=True)
        s.snapshot=Mock()
        s.log=Mock()
        s.state=Mock(return_value='F145')
        with patch('effect.time.monotonic',side_effect=[1,1.019]), patch('effect.time.sleep') as sleep:
            s.step(False,1)
        self.assertAlmostEqual(sleep.call_args_list[0].args[0],.003)

    def test_overshoot(self):
        s=Seeker.__new__(Seeker)
        s.plan=example()
        s.plan['actions'][0][0]=145
        s.h=Mock(paused=True)
        s.estimated=False
        s.r=Mock(frames=(146,))
        s.r.distance.return_value=-1
        s.state=Mock(return_value='F146')
        s.approach=Mock()
        s.bind=Mock()
        s.log=Mock()
        with self.assertRaisesRegex(RuntimeError,'错过目标'):
            s.aim(compile_plan(s.plan)[0])
        s.approach.assert_called_once_with(compile_plan(s.plan)[0],5)
        s.bind.assert_not_called()

    def test_anonymous(self):
        plan=example()
        plan['actions']=plan['actions'][:1]
        plan['actions'][0][2]='@卡片1'
        plan['cards']['@卡片1']=[.58,.924]
        self.assertTrue(compile_plan(plan))
        with self.assertRaisesRegex(ValueError,'真实干员名'):bridge.export_plan(plan)

    @unittest.skipUnless((ROOT/'local/ur1-paused.png').is_file(),'需要 UR-1 演习截图')
    def test_bidirectional(self):
        im=cv2.imread(str(ROOT/'local/ur1-paused.png'))
        plan=loadfile(ROOT/'plans/ur1-practice.json')
        hits=portraits.suggest(im,[*plan['cards'],'不存在'])
        self.assertEqual(set(hits),set(plan['cards']))
        for name,point in plan['cards'].items():
            self.assertEqual(portraits.identify(im,point),name)
            self.assertAlmostEqual(hits[name][0][0],point[0],delta=.004)
        after=cv2.imread(str(ROOT/'local/20261222-205703-808064/04-after.jpg'))
        self.assertAlmostEqual(locate(after,hits['梓兰'][1])[0][0],.954,delta=.004)
