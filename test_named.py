import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
import cv2 as cv
import numpy as np
from cards import encode
from effect import Seeker
from plan import compile_live, ROOT
import portraits
from studio import loadfile
from test_axis import Log
from paths import LAB


class NamedDeployments(unittest.TestCase):
    def plan(self,name):
        return dict(stage='0-2',actions=[[120,'deploy',name,2,3,'R']])

    def test_manual_wins(self):
        p=dict(self.plan('杜宾'),cards={'杜宾':[.7,.9]})
        a=compile_live(p)[0]
        s=Seeker.__new__(Seeker)
        s.plan=p
        with patch('portraits.resolve') as finder:
            s.bind(a)
            finder.assert_not_called()
        self.assertEqual(tuple(a.path[0]),(.7,.9))
        with self.assertRaisesRegex(ValueError,'缺少头像'):
            compile_live(self.plan('@卡片65535'))

    def test_local_variants(self):
        with tempfile.TemporaryDirectory() as folder,patch.object(portraits,'BOOK',Path(folder)/'portraits.json'):
            self.addCleanup(portraits.catalog.cache_clear)
            ims=[]
            for i in (0,1):
                im=np.zeros((540,960,3),np.uint8)
                im[481:517,776:824]=np.random.default_rng(i).integers(0,255,(18,24,1),dtype=np.uint8).repeat(2,0).repeat(2,1)
                ims.append(im)
            first,second=[encode(im,(800/960,499/540)) for im in ims]
            portraits.BOOK.write_text(json.dumps({'临时召唤物':first}),'utf8')
            self.assertTrue(portraits.remember('临时召唤物',second))
            self.assertFalse(portraits.remember('临时召唤物',first))
            for im in ims:
                self.assertAlmostEqual(portraits.resolve(im,'临时召唤物')[0][0],800/960,places=2)
            both=ims[0].copy()
            both[481:517,376:424]=ims[1][481:517,776:824]
            with self.assertRaisesRegex(RuntimeError,'多张'):portraits.resolve(both,'临时召唤物')
            portraits.forget('临时召唤物',first)
            self.assertEqual(portraits.library()['临时召唤物'],[second])

    @unittest.skipUnless(portraits.INDEX.exists(),'需要本地提取头像')
    def test_real_export_and_full_hand(self):
        f=ROOT/'local/20261224-000352-684591/01-before.jpg'
        if not f.exists() or not LAB or not (LAB/'plans/0-2.json').exists():self.skipTest('需要 ArkLab 和满编截图')
        s=Seeker.__new__(Seeker)
        s.log=Log()
        s.im=cv.imread(str(f))
        s.plan=loadfile(LAB/'plans/0-2.json')
        if s.plan['actions'][0][2]!='杜宾':self.skipTest('本机方案已更换')
        a=compile_live(s.plan)[0]
        self.assertIsNone(a.path[0])
        s.bind(a)
        self.assertAlmostEqual(a.path[0][0],7.5/14,places=2)
        names='骋风 深海色 桃金娘 红豆 清道夫 讯使 豆苗 杜宾 断罪者 缠丸 芳汀 艾丝黛尔 冬时 箱子'.split()
        for im in (s.im,cv.resize(s.im,(1280,720),interpolation=cv.INTER_AREA)):
            for i,name in enumerate(names):
                with self.subTest(size=im.shape,name=name):
                    point,score=portraits.resolve(im,name)
                    self.assertAlmostEqual(point[0],(i+.5)/14,places=2)
                    self.assertGreater(score,.86)
            with self.assertRaises(RuntimeError):portraits.resolve(im,'机械水獭')

    @unittest.skipUnless(portraits.INDEX.exists(),'需要本地提取头像')
    def test_token_skins(self):
        files=list(portraits.INDEX.parent.glob('token_10004_otter_motter*.png'))
        self.assertGreaterEqual(len(files),2)
        for f in files:
            sprite=cv.imdecode(np.fromfile(f,np.uint8),cv.IMREAD_UNCHANGED)
            sprite=cv.resize(sprite,(178,178))
            alpha=sprite[:,:,3:4]/255
            im=np.full((1080,1920,3),35,np.uint8)
            im[896:1074,1742:1920]=sprite[:,:,:3]*alpha+35*(1-alpha)
            point,score=portraits.resolve(im,'机械水獭')
            self.assertAlmostEqual(point[0],.954,places=2)
            self.assertGreater(score,.90)
