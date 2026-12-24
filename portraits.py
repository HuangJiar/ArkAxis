"""Match named deployments with MAA resources and local HUD samples."""
from functools import lru_cache
import json
import base64
import cv2 as cv
import numpy as np
from cards import strip, encode, locate
from plan import ROOT, TILES

BOOK=ROOT/'config/portraits.json'
BUNDLED=ROOT/'assets/avatars/index.npz'
LOCAL_INDEX=ROOT/'local/avatars/index.npz'
INDEX=LOCAL_INDEX if LOCAL_INDEX.is_file() and (
    not BUNDLED.is_file() or LOCAL_INDEX.stat().st_mtime>BUNDLED.stat().st_mtime) else BUNDLED


@lru_cache(maxsize=1)
def extracted():
    if not INDEX.is_file():return [],[],[]
    with np.load(INDEX,allow_pickle=False) as data:
        return data['names'].tolist(),data['ids'].tolist(),data['chips']


def library():
    if not BOOK.is_file():return {}
    data=json.loads(BOOK.read_text(encoding='utf-8-sig'))
    return {name:([value] if isinstance(value,str) else value) for name,value in data.items()}


def save_library(book):
    BOOK.parent.mkdir(parents=True,exist_ok=True)
    tmp=BOOK.with_suffix('.json.tmp')
    tmp.write_text(json.dumps(book,ensure_ascii=False,indent=2),encoding='utf8')
    tmp.replace(BOOK)
    catalog.cache_clear()


def remember(name,chip):
    name=name.strip()
    if not name or name.startswith('@卡片'):raise ValueError('请填写轴中使用的干员、召唤物或装置名称')
    if len(base64.b64decode(chip,validate=True))!=432:raise ValueError('头像数据无效')
    book=library()
    chips=book.setdefault(name,[])
    if chip in chips:return False
    chips.append(chip)
    save_library(book)
    return True


def forget(name,chip):
    book=library()
    book[name].remove(chip)
    if not book[name]:del book[name]
    save_library(book)


def lookup(name):
    book=catalog()
    if name in book:return name
    if f'“{name}”' in book:return f'“{name}”'
    return {'箱子':'障碍物','障碍物':'箱子'}.get(name,name)


def known(name):
    return bool(catalog().get(lookup(name)))


@lru_cache(maxsize=1)
def catalog():
    resource=TILES.parent
    data=resource/'battle_data.json'
    templates={}
    if data.is_file():
        for key,entry in json.loads(data.read_text(encoding='utf-8-sig'))['chars'].items():
            file=resource/'template/avatar'/(key+'.png')
            if file.is_file():
                templates.setdefault(entry['name'],[]).append(file)
    names,_,_=extracted()
    for idx,name in enumerate(names):
        templates.setdefault(name,[]).append(idx)
    for name,chips in library().items():
        templates.setdefault(name,[]).extend(chips)
    return templates

@lru_cache(maxsize=4096)
def template(source):
    if isinstance(source,int):return extracted()[2][source]
    if isinstance(source,str):
        chip=np.frombuffer(base64.b64decode(source,validate=True),np.uint8).reshape(18,24)
        return cv.resize(chip,(48,36))
    im=cv.imdecode(np.fromfile(source,np.uint8),cv.IMREAD_GRAYSCALE)
    if im is None:return None
    return cv.resize(im,(89,89),interpolation=cv.INTER_AREA)[33:77,17:72]

def scores(band,name):
    # 16:9 PC HUD at 100% UI. Only consider face centres near the bottom.
    result=np.full(band.shape[1],-1,np.float32)
    for source in catalog().get(lookup(name),()):
        model=template(source)
        if model is None:continue
        h,w=model.shape
        low,high=(67,74) if isinstance(source,int) else (64,77)
        roi=band[low-h//2:high+h//2]
        row=cv.matchTemplate(roi,model,cv.TM_CCOEFF_NORMED).max(axis=0)
        region=result[w//2:w//2+len(row)]
        np.maximum(region,row,out=region)
    return result

def identify(im,point):
    x=round(point[0]*960)
    band=strip(im)
    left=max(0,x-54)
    band=band[:,left:x+55]
    x-=left
    hits=sorted(((float(scores(band,n)[max(0,x-27):x+28].max()),n)
                 for n in catalog()),reverse=True)
    if not hits or hits[0][0]<.86 or len(hits)>1 and hits[0][0]-hits[1][0]<.065:
        return ''
    return hits[0][1]

def signature(im,point):
    chip=encode(im,point)
    actual,_=locate(im,chip)
    if abs(actual[0]-point[0])>.035:raise ValueError('定位到另一张卡，请重新绑定')
    return chip

def suggest(im,names):
    band=strip(im)
    found={}
    for name in dict.fromkeys(names):
        row=scores(band,name)
        x=int(row.argmax())
        score=float(row[x])
        row[max(0,x-40):x+41]=-1
        if score<.86 or score-float(row.max())<.09:continue
        point=[round(x/960,5),.924]
        try:chip=signature(im,point)
        except (RuntimeError,ValueError):continue
        found[name]=(point,chip,score)
    return {n:v for n,v in found.items() if not any(
        m!=n and abs(v[0][0]-u[0][0])<.05 for m,u in found.items())}


def resolve(im,name):
    # Every known appearance competes at the current card positions.
    # Collapse multiple appearances of the same card, not distinct cards.
    band=strip(im)
    matches=[]
    for source in catalog().get(lookup(name),()):
        if isinstance(source,str):
            try:point,score=locate(im,source)
            except RuntimeError:continue
            if score>=.84:matches.append((score,point))
        else:
            model=template(source)
            if model is None:continue
            h,w=model.shape
            low,high=(67,74) if isinstance(source,int) else (64,77)
            top=low-h//2
            result=cv.matchTemplate(band[top:high+h//2],model,cv.TM_CCOEFF_NORMED)
            for _ in range(2):
                _,score,_,(x,y)=cv.minMaxLoc(result)
                if score<.77:break
                matches.append((score,((x+w/2)/960,(432+top+y+h/2)/540)))
                result[:,max(0,x-40):x+41]=-1
    matches.sort(reverse=True)
    if not matches or matches[0][0]<.86:
        raise RuntimeError(f'按名部署「{name}」未匹配，请在卡片管理中收录当前皮肤或手动绑定')
    score,point=matches[0]
    if any(abs(point[0]-p[0])>.045 and score-v<.09 for v,p in matches[1:]):
        raise RuntimeError(f'按名部署「{name}」匹配到多张卡片，无法唯一定位')
    signature(im,point)
    return point,score
