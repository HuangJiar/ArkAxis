import copy
import json
import unittest
from unittest.mock import patch
from types import SimpleNamespace
import numpy as np
import tkinter as tk
from tkinter import ttk
import studio
from card_manager import Manager, collect, names, remove, rename, references
from cards import locate


def screenshot(seed, x):
    im = np.zeros((540,960,3), np.uint8)
    # Use blocks large enough to survive the same downsampling as the HUD.
    art = np.random.default_rng(seed).integers(0,256,(18,24,1),dtype=np.uint8)
    im[478:514,x-24:x+24] = art.repeat(2,0).repeat(2,1)
    return im


class CardTests(unittest.TestCase):
    def test_multiple_screens(self):
        p = dict(actions=[])
        collect(p,'召唤师',screenshot(1,800),[800/960,496/540])
        collect(p,'水獭',screenshot(2,850),[850/960,496/540])
        saved = json.loads(json.dumps(p))
        self.assertEqual(names(saved),['召唤师','水獭'])
        self.assertFalse(saved['actions'])
        point,_ = locate(screenshot(2,620),saved['portraits']['水獭'])
        self.assertAlmostEqual(point[0],620/960,places=3)
        with self.assertRaises(ValueError):
            collect(p,'水獭',screenshot(1,800),[800/960,496/540])
        with self.assertRaises(ValueError):
            collect(p,'水獭',screenshot(1,800),[.2,.92],replace=True)
        self.assertEqual(p,saved)
        collect(p,'水獭',screenshot(1,800),[800/960,496/540],replace=True)
        self.assertEqual(p['portraits']['召唤师'],p['portraits']['水獭'])
        remove(p,'水獭')
        self.assertEqual(names(p),['召唤师'])

    def test_rename_old_plan(self):
        p = dict(actions=[[1,'deploy','A',1,2,'N'],dict(at=2,op='retreat',name='A'),
                          [3,'skill',1,2],dict(op='slow_point')],
                 cards={'A':[.9,.9]},units={'A':{},'B':{}},on_field={'A':[2,1]})
        before = copy.deepcopy(p)
        with self.assertRaises(ValueError):rename(p,'A','B')
        with self.assertRaises(ValueError):remove(p,'A')
        self.assertEqual(before,p)
        rename(p,'A','箱子')
        self.assertEqual(references(p,'箱子'),[0,1])
        for key in ('on_field','cards','units'):
            self.assertIn('箱子',p[key])
        self.assertEqual(before['actions'][2:],p['actions'][2:])

    def test_box_replay(self):
        d = studio.ROOT/'local/20261223-215957-237048'
        if not (d/'20-select.jpg').exists():
            self.skipTest('需要 H7-1 回放')
        p = json.loads((d/'plan.json').read_text(encoding='utf8'))
        name = '@卡片12'
        first = studio.cv.imread(str(d/'00-start.jpg'))
        later = studio.cv.imread(str(d/'20-select.jpg'))
        collect(p,name,first,p['cards'][name],replace=True)
        rename(p,name,'测试箱子')
        a = studio.compile_plan(json.loads(json.dumps(p)))[19]
        self.assertEqual((a.name,a.face),('测试箱子','N'))
        point,score = locate(later,p['portraits'][a.name])
        self.assertGreater(score,.73)
        self.assertAlmostEqual(point[0],.948,places=2)

    def test_manager_to_deploy(self):
        root = tk.Tk()
        root.withdraw()
        self.addCleanup(root.destroy)
        with patch('studio.history',return_value={}),patch.object(studio.Studio,'remember'):
            app = studio.Studio(root)
        app.plan = dict(stage='0-2',actions=[])
        app.image = screenshot(1,800)
        app.source = '测试'
        manager = Manager(app)
        with patch('card_manager.simpledialog.askstring',return_value='召唤物'):
            manager.pick(SimpleNamespace(x=app.px(720),y=app.px(58)))
        self.assertEqual(manager.current(),'召唤物')
        self.assertTrue(app.dirty)
        self.assertEqual(app.plan['actions'],[])
        manager.deploy()
        dialog = next(w for w in root.winfo_children() if isinstance(w,tk.Toplevel))
        combo = dialog.grid_slaves(row=2,column=1)[0]
        self.assertIsInstance(combo,ttk.Combobox)
        self.assertEqual(combo.get(),'召唤物')
        self.assertIn('召唤物',combo['values'])
        dialog.grid_slaves(row=8,column=1)[0].invoke()
        self.assertIsNotNone(app.pending_tile)
        app.pending_tile(2,3)
        self.assertEqual(app.plan['actions'][0]['name'],'召唤物')
        self.assertEqual(app.plan['actions'][0]['tile'],[2,3])
