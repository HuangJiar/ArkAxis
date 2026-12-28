from pathlib import Path
import zipfile,json
ROOT=Path(__file__).resolve().parent
FILES=['bridge.py','cards.py','card_manager.py','costbar.py','effect.py','hud.py','paths.py','pc.py','plan.py',
       'portraits.py','recovery.py','ruler.py','runner.py','settings_ui.py','studio.py',
       'digits.npy','cooldown.py','cooldown.npy','requirements.txt','启动.cmd','使用说明.txt','安装指南.html',
       'plans/practice.json','config/maa_option.json']
def avatar_files():
    base=ROOT/'assets'/'avatars'
    manifest=base/'manifest.json'
    rows=json.loads(manifest.read_text('utf8'))
    yield manifest
    yield base/'index.npz'
    for row in rows:
        name=row['file']
        if Path(name).name!=name or not name.endswith('.png') or not row['name'].strip():
            raise ValueError(f'无效头像记录 {name}')
        yield base/name


def package():
    target=ROOT/'dist'/'ArkAxis.zip'
    target.parent.mkdir(exist_ok=True)
    with zipfile.ZipFile(target.with_suffix('.tmp'),'w',zipfile.ZIP_DEFLATED) as z:
        for name in FILES:z.write(ROOT/name,'ArkAxis/'+name)
        for asset in avatar_files():
            z.write(asset,'ArkAxis/'+asset.relative_to(ROOT).as_posix(),compress_type=zipfile.ZIP_STORED)
        z.writestr('ArkAxis/config/paths.json',json.dumps(dict(maa='',game_data='',arklab=''),indent=2))
    target.with_suffix('.tmp').replace(target)
    target.with_name('ArkAxis-安装指南.html').write_bytes((ROOT/'安装指南.html').read_bytes())
    print(target,target.stat().st_size)
if __name__=='__main__':package()
