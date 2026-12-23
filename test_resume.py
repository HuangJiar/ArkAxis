import copy
import json
import unittest
from unittest.mock import Mock, patch
import numpy as np
from effect import execute_effects
from hud import Hud
from plan import compile_plan, first_step, resume_plan, RIGHTMOST
from ruler import fee_only
from test_axis import example, Log


class ResumeTests(unittest.TestCase):
    def axis(self):
        p = example()
        p.update(clock='time', sync='anchor', start_frame=183, initial_dp=90,
                 natural_at_start=6, pause_end=False, allow_ambiguous=True)
        p['actions'] = [
            [120, 'deploy', '月见夜', 2, 3, 'R'],
            dict(op='slow_point', tile=[2,3]),
            [dict(dp=13,tick=0), 'skill', '月见夜'],
            dict(op='子弹时间选点修改'),
            [dict(dp=13,pct=0), 'retreat', '月见夜'],
            [1400, 'deploy', '未绑定', 2, 3, 'R'],
            [dict(dp=18,tick=2), 'skill', 2, 3]]
        return p

    def test_inherit_and_stop(self):
        p = self.axis()
        p['cards'] = {}
        before = copy.deepcopy(p)
        q = json.loads(json.dumps(resume_plan(p,2)))
        self.assertEqual(p,before)
        self.assertTrue(fee_only(q))
        self.assertEqual(first_step(q),3)
        self.assertNotIn('initial_dp',q)
        self.assertTrue(q['pause_end'])
        self.assertTrue(q['allow_ambiguous'])
        steps = compile_plan(q)
        self.assertEqual([a.kind for a in steps],['skill','slow_point','retreat'])
        self.assertEqual(steps[0].tile,(2,3))
        self.assertEqual(steps[0].slow_tile,(2,3))
        self.assertEqual(steps[2].slow_point,RIGHTMOST)
        self.assertIn('第 6 步',q['_resume']['stop'])
        self.assertIn('F1400',q['_resume']['stop'])

    def test_boundary(self):
        p = self.axis()
        for i in [0,5]:
            with self.assertRaisesRegex(ValueError,'逻辑帧'):resume_plan(p,i)
        self.assertEqual(compile_plan(resume_plan(p,1))[0].kind,'slow_point')
        q = resume_plan(p,6)
        self.assertFalse(q['pause_end'])
        self.assertIsNone(q['_resume']['stop'])
        self.assertEqual(len(compile_plan(q)),1)
        with self.assertRaises(ValueError):resume_plan(p,-1)
        p['actions'].append(dict(op='slow_point'))
        with self.assertRaisesRegex(ValueError,'没有可执行'):resume_plan(p,7)

    def test_redeploy_and_step_numbers(self):
        p=self.axis()
        p['actions'][4]=[dict(dp=13,tick=1),'retreat',2,3]
        p['actions'][5]=[dict(dp=18,tick=1),'deploy','月见夜',2,3,'R']
        q=resume_plan(p,5)
        self.assertNotIn('月见夜',q['on_field'])
        self.assertIsNone(compile_plan(q)[0].cost)
        q['cards']={}
        with self.assertRaisesRegex(ValueError,'第 6 步'):compile_plan(q)

    @patch('effect.Reader.read')
    def test_stop_before_frame(self,read):
        read.return_value=Hud(13,0,True,True,1.)
        io=Mock()
        io.grab.return_value=np.zeros((540,960,3),np.uint8)
        log=Log()
        with patch('effect.Seeker.aim') as aim, patch('effect.Seeker.commit') as commit:
            execute_effects(io,resume_plan(self.axis(),2),log)
        self.assertEqual([c.args[0] for c in commit.call_args_list],[3,5])
        self.assertEqual(aim.call_count,2)
        io.space.assert_not_called()
        self.assertIn('F1400',log.lines[-1])
        self.assertIn('保持暂停',log.lines[-1])

    @patch('effect.Reader.read')
    def test_late_and_panel(self,read):
        io=Mock()
        io.grab.return_value=np.zeros((540,960,3),np.uint8)
        read.return_value=Hud(13,1,True,True,1.)
        with self.assertRaisesRegex(ValueError,'已过'):
            execute_effects(io,resume_plan(self.axis(),2),Log())
        with patch('effect.selected',return_value=True),self.assertRaisesRegex(ValueError,'选中面板'):
            execute_effects(io,resume_plan(self.axis(),2),Log())
        io.begin_action.assert_not_called()
        io.space.assert_not_called()

    def test_editor_buttons(self):
        import tkinter as tk
        import tempfile
        from pathlib import Path
        import studio
        root=tk.Tk()
        root.withdraw()
        self.addCleanup(root.destroy)
        with patch('studio.history',return_value={}),patch.object(studio.Studio,'remember'):
            app=studio.Studio(root)
        app.plan=self.axis()
        app.plan['actions']=app.plan['actions'][:5]
        app.plan.update(clock='bar', sync='opening')
        app.plan['actions'].append([1400,'skill',2,3])
        before=copy.deepcopy(app.plan)
        app.refresh(False)
        app.tree.selection_set('2')
        top=app.title.master
        buttons={w.cget('text'):w for w in top.winfo_children() if isinstance(w,studio.ttk.Button)}
        with tempfile.TemporaryDirectory() as tmp, patch('studio.LOCAL',Path(tmp)), \
                patch('studio.ctypes.windll.shell32.ShellExecuteW',return_value=42) as launch, \
                patch('studio.messagebox.askokcancel',return_value=True) as confirm, \
                patch('studio.messagebox.showerror') as error,patch.object(root,'after'):
            buttons['从选中操作执行'].invoke()
            error.assert_not_called()
            self.assertIn('第 6 步',confirm.call_args.args[1])
            run=next(Path(tmp).glob('plan-*.json'))
            q=json.loads(run.read_text('utf8'))
            self.assertEqual(q['actions'],before['actions'][2:5])
            run.unlink()
            buttons['从头执行'].invoke()
            error.assert_not_called()
            full=json.loads(next(Path(tmp).glob('plan-*.json')).read_text('utf8'))
            self.assertEqual(full,before)
            self.assertEqual(app.plan,before)
            self.assertEqual(launch.call_count,2)
            app.tree.selection_set('5')
            buttons['从选中操作执行'].invoke()
            error.assert_called_once()
            self.assertEqual(launch.call_count,2)
