import tempfile,unittest,shutil
from pathlib import Path
from unittest.mock import patch
import studio

class History(unittest.TestCase):
    def test_restart(self):
        with tempfile.TemporaryDirectory() as tmp,patch.object(studio,'HISTORY',Path(tmp)/'history.json'),patch('studio.messagebox.showerror',side_effect=AssertionError):
            root=studio.tk.Tk()
            root.withdraw()
            try:
                src=Path(tmp)/'输入'/'轴.json'
                dest=Path(tmp)/'另存'/'副本.json'
                src.parent.mkdir()
                dest.parent.mkdir()
                shutil.copyfile(studio.DEFAULT_PLAN,src)
                app=studio.Studio(root)
                with patch('studio.filedialog.askopenfilename',return_value=str(src)):app.open()
                self.assertEqual(studio.Studio(root).path,src)
                with patch('studio.filedialog.asksaveasfilename',return_value=str(dest)):app.save()
                reopened=studio.Studio(root)
                self.assertEqual(reopened.path,dest)
                with patch('studio.filedialog.askopenfilename',return_value='') as op:reopened.open()
                with patch('studio.filedialog.asksaveasfilename',return_value='') as save:reopened.save()
                self.assertEqual(op.call_args.kwargs['initialdir'],src.parent)
                self.assertEqual(save.call_args.kwargs['initialdir'],dest.parent)
                self.assertEqual(studio.history()['last'],str(dest))
                dest.unlink()
                self.assertEqual(studio.Studio(root).path,studio.DEFAULT_PLAN)
                studio.HISTORY.write_text('{')
                self.assertEqual(studio.history(),{})
            finally:root.destroy()
