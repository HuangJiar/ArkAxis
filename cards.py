"""Use a small normalized portrait signature supplied by the user's own HUD."""
import base64
import cv2 as cv
import numpy as np

def strip(im):
    return cv.cvtColor(cv.resize(im[round(.8*im.shape[0]):],(960,108),interpolation=cv.INTER_AREA),cv.COLOR_BGR2GRAY)

def encode(im,p):
    x,y=round(p[0]*960),round(p[1]*540)-432
    chip=strip(im)[max(0,y-18):y+18,max(0,x-24):x+24]
    if chip.shape!=(36,48) or chip.std()<9:raise ValueError('请点底栏头像的脸部中心，避开边缘和费用数字')
    return base64.b64encode(cv.resize(chip,(24,18),interpolation=cv.INTER_AREA).tobytes()).decode()

def locate(im,data):
    model=np.frombuffer(base64.b64decode(data,validate=True),np.uint8).reshape(18,24)
    band=strip(im)
    best=None
    for scale in (1,.94,1.07,.86,1.15,.79,1.24):
        w,h=round(48*scale),round(36*scale)
        scores=cv.matchTemplate(band,cv.resize(model,(w,h)),cv.TM_CCOEFF_NORMED)
        _,score,_,(x,y)=cv.minMaxLoc(scores)
        if best is None or score>best[0]:
            scores[:,max(0,x-40):x+41]=-1
            best=(score,((x+w/2)/960,(y+h/2+432)/540),float(scores.max()))
    score,point,second=best
    if score<.73 or score-second<.09:
        raise RuntimeError(f'底栏头像匹配不明确，最高 {score:.2f}，次高 {second:.2f}，已停止')
    return point,score

def ready(im,button):
    x,y=button
    h,w=im.shape[:2]
    region=im[int((y+.065)*h):int((y+.155)*h),int((x-.06)*w):int((x+.06)*w)]
    if not region.size:return False
    b,g,r=cv.split(region)
    return bool(((r>165)&(g>190)&(b<140)).mean()>.13)
