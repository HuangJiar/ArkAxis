"""Optional local importer. Run with the configured ArkLab Python environment."""
import argparse
import json
from pathlib import Path
import re
import sys
import cv2 as cv
import numpy as np
from paths import ROOT, RESOURCE, GAME, LAB


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('game',type=Path,help='PC game installation folder containing Arknights_Data')
    args=parser.parse_args()
    if not LAB or not (LAB/'extract_skel.py').is_file():
        raise ValueError('请先配置带有 extract_skel.py 的 ArkLab')
    sys.path.insert(0,str(LAB))
    from extract_skel import CompressionHelper,CompressionFlags,decode_ak
    import UnityPy
    packs=args.game/'Arknights_Data/StreamingAssets/AB/Windows/spritepack'
    files=sorted(packs.glob('ui_char_avatar_*.ab'))
    if not files:raise FileNotFoundError(packs)
    chars=json.loads((RESOURCE/'battle_data.json').read_text(encoding='utf-8-sig'))['chars']
    names={key:v['name'] for key,v in chars.items()}
    if GAME and (GAME/'excel/character_table.json').exists():
        data=json.loads((GAME/'excel/character_table.json').read_text(encoding='utf-8-sig'))
        names.update({key:v['name'] for key,v in data.items() if v.get('name')})
    dest=ROOT/'local/avatars'
    dest.mkdir(exist_ok=True,parents=True)
    items={}
    unmatched=[]
    CompressionHelper.DECOMPRESSION_MAP[CompressionFlags.LZHAM]=decode_ak
    for file in files:
        env=UnityPy.load(file.read_bytes())
        for obj in env.objects:
            if obj.type.name!='Texture2D':continue
            key=obj.peek_name()
            if not key or not re.fullmatch(r'[\w.#\-]+',key):continue
            stem=key
            while stem not in names and '_' in stem:
                stem=stem.rsplit('_',1)[0]
            im=obj.read().image.convert('RGBA')
            im.save(dest/(key+'.png'),compress_level=1)
            if stem not in names:
                unmatched.append(key)
                continue
            rgba=np.asarray(im)
            gray=cv.cvtColor(rgba,cv.COLOR_RGBA2GRAY)
            chip=cv.resize(gray,(89,89),interpolation=cv.INTER_AREA)[33:77,17:72]
            items[key]=(names[stem],stem,chip)
        print(file.name,len(items),flush=True)
    if not items:raise ValueError('没有找到可用头像')
    tmp=dest/'index.tmp.npz'
    np.savez_compressed(tmp,keys=list(items),names=[v[0] for v in items.values()],
                        ids=[v[1] for v in items.values()],chips=np.stack([v[2] for v in items.values()]))
    tmp.replace(dest/'index.npz')
    (dest/'unmatched.json').write_text(json.dumps(unmatched,ensure_ascii=False),encoding='utf8')
    print(len(items),'indexed;',len(unmatched),'unmatched')


if __name__=='__main__':main()
