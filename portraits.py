"""Offline editor suggestions only. Live input still uses a verified HUD chip."""
from functools import lru_cache
import json
import base64
import cv2 as cv
import numpy as np
from cards import strip, encode, locate
from plan import ROOT, TILES

@lru_cache(maxsize=1)
def catalog():
    resource=TILES.parent
    data=resource/'battle_data.json'
    book=ROOT/'config/portraits.json'
    templates={}
    if data.is_file():
        for key,entry in json.loads(data.read_text(encoding='utf-8-sig'))['chars'].items():
            file=resource/'template/avatar'/(key+'.png')
            if file.is_file():
                templates.setdefault(entry['name'],[]).append(file)
    if book.is_file():
        for name,chip in json.loads(book.read_text(encoding='utf-8-sig')).items():
            templates.setdefault(name,[]).append(chip)
    return templates

@lru_cache(maxsize=600)
def template(source):
    if isinstance(source,str):
        chip=np.frombuffer(base64.b64decode(source,validate=True),np.uint8).reshape(18,24)
        return cv.resize(chip,(48,36))
    im=cv.imdecode(np.fromfile(source,np.uint8),cv.IMREAD_GRAYSCALE)
    if im is None:return None
    return cv.resize(im,(89,89),interpolation=cv.INTER_AREA)[33:77,17:72]

def scores(band,name):
    # 16:9 PC HUD at 100% UI. Only consider face centres near the bottom.
    result=np.full(960,-1,np.float32)
    for source in catalog().get(name,()):
        model=template(source)
        if model is None:continue
        h,w=model.shape
        roi=band[64-h//2:77+h//2]
        row=cv.matchTemplate(roi,model,cv.TM_CCOEFF_NORMED).max(axis=0)
        region=result[w//2:w//2+len(row)]
        np.maximum(region,row,out=region)
    return result

def identify(im,point):
    x=round(point[0]*960)
    band=strip(im)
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
