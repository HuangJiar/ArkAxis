from pathlib import Path
import zipfile,json
ROOT=Path(__file__).resolve().parent
FILES=['bridge.py','cards.py','card_manager.py','effect.py','hud.py','paths.py','pc.py','plan.py',
       'portraits.py','ruler.py','runner.py','settings_ui.py','studio.py',
       'digits.npy','cooldown.py','cooldown.npy','requirements.txt','启动.cmd','使用说明.txt','安装指南.html',
       'plans/practice.json','config/maa_option.json']
def package():
    target=ROOT/'dist'/'ArkAxis.zip'
    target.parent.mkdir(exist_ok=True)
    with zipfile.ZipFile(target.with_suffix('.tmp'),'w',zipfile.ZIP_DEFLATED) as z:
        for name in FILES:z.write(ROOT/name,'ArkAxis/'+name)
        z.writestr('ArkAxis/config/paths.json',json.dumps(dict(maa='',game_data='',arklab=''),indent=2))
    target.with_suffix('.tmp').replace(target)
    target.with_name('ArkAxis-安装指南.html').write_bytes((ROOT/'安装指南.html').read_bytes())
    print(target,target.stat().st_size)
if __name__=='__main__':package()
