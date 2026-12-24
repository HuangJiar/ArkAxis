"""Read red cooldown cards in tenths. No extrapolation between observations."""
import base64
from pathlib import Path
import cv2 as cv
import numpy as np

GLYPHS=np.load(Path(__file__).with_name('cooldown.npy'),allow_pickle=False)


def timers(im):
    h,w=im.shape[:2]
    band=cv.resize(im[round(h*950/1080):round(h*1030/1080)],(1920,80),interpolation=cv.INTER_LINEAR)
    found={}
    for threshold in (130,76):
        mask=(band[:,:,1]>threshold).astype('uint8')
        boxes=cv.connectedComponentsWithStats(mask)[2][1:].tolist()
        digits={}
        for x,y,width,height,area in boxes:
            if not (10<=width<=21 and 22<=height<=30 and 18<=y<=40):continue
            chip=cv.resize(mask[y:y+height,x:x+width].astype('float32'),(14,22),interpolation=cv.INTER_AREA)
            errors=((GLYPHS-chip)**2).mean(axis=(1,2))
            k,l=errors.argsort()[:2]
            if errors[k]<.14 and errors[l]-errors[k]>.012:
                digits[x+width//2]=(y+height,int(k))
        for x,y,width,height,area in boxes:
            if x<60 or not (3<=width<=8 and 3<=height<=8 and 48<=y+height<=66):continue
            dot=x+width//2
            red=band[y-15:y+4,max(0,dot-26):dot+26].astype('int16')
            if (red[:,:,2]-red[:,:,1]>19).mean()<.32:continue
            def digit(offset):
                return next((k for pos,(base,k) in digits.items()
                             if abs(pos-dot-offset)<=3 and abs(base-y-height)<=3),None)
            ones,frac=digit(-15),digit(15)
            if ones is None or frac is None:continue
            tens=digit(-35)
            # A two-digit timer centers its decimal further right. Do not
            # silently turn an unreadable tens glyph into a one-digit timer.
            if tens is None and mask[y-17:y+3,dot-41:dot-28].mean()>.17:continue
            if digit(-55) is not None:continue
            value=(tens or 0)*100+ones*10+frac
            if not any(abs(dot-p)<5 for p in found):found[dot]=value
    return sorted(found.items())


def center(dot,value):
    # The decimal shifts by half a digit when the tens place disappears.
    return dot-(10 if value>=100 else 0)


def appearance(im,dot,value):
    h,w=im.shape[:2]
    cx=center(dot,value)
    strip=cv.resize(im[round(875*h/1080):],(1920,205),interpolation=cv.INTER_AREA)
    x=max(0,cx-22)
    region=strip[:,x:cx+23,1]
    # Find the decimal again to account for the vertical offset of moving cards.
    cy=122
    for threshold in (130,76):
        boxes=cv.connectedComponentsWithStats((region>threshold).astype('uint8'))[2][1:]
        hits=[int(y+height-13) for xx,y,width,height,_ in boxes
              if 3<=width<=8 and 3<=height<=8 and abs(xx+x+width//2-dot)<=2 and 120<=y+height<=145]
        if hits:
            cy=hits[0]
            break
    if cx<62 or cx+62>1920:return None
    # Ignore the changing ring, text, card borders and deployment cost.
    red=strip[:,:,2]
    crop=red[cy-52:cy+64,cx-62:cx+62]
    if crop.shape!=(116,124):return None
    yy,xx=np.mgrid[-52:64,-62:62]
    valid=(xx**2+yy**2>55**2)
    smooth=cv.GaussianBlur(crop,(5,5),1.2)
    data=smooth[2::3,2::3][valid[2::3,2::3]]
    if data.std()<1.5:return None
    return data


def reference(im,choice,name):
    chip=appearance(im,*choice)
    if chip is None:raise ValueError('冷却卡外观不清晰，请换用普通暂停截图')
    return dict(name=name.strip() or '指定干员',chip=base64.b64encode(chip.tobytes()).decode())


def scores(im,seen,ref):
    model=np.frombuffer(base64.b64decode(ref['chip'],validate=True),np.uint8)
    result=[]
    for item in seen:
        data=appearance(im,*item)
        if data is None:continue
        if data.size!=model.size:raise ValueError('再部署参照数据无效，请重新指定')
        score=float(cv.matchTemplate(data,model,cv.TM_CCOEFF_NORMED)[0,0])
        result.append((score,item))
    return sorted(result,reverse=True)


def identify(im,seen,ref):
    ranked=scores(im,seen,ref)
    if not ranked or ranked[0][0]<.65:return None
    if len(ranked)>1 and ranked[0][0]-ranked[1][0]<.075:return None
    return ranked[0][1]


class Cooldown:
    fee_only=False
    offset=0
    def __init__(self,im,ref=None):
        self.ref=ref
        seen=timers(im)
        if not seen:raise ValueError('未识别到红色再部署倒计时，请在干员冷却期间暂停')
        chosen=seen[-1] if ref is None else identify(im,seen,ref)
        if chosen is None:raise ValueError('未唯一识别指定的再部署参照，请核对冷却卡和外观')
        self.x,self.left=chosen
        if ref is None and len([v for _,v in seen if abs(self.left-v)<=5])!=1:
            raise ValueError('存在过于接近的冷却时间，无法唯一追踪')
        self.start=self.left
        if self.left<=0:raise ValueError('再部署倒计时已结束')

    @property
    def frames(self):
        return ((self.start-self.left)*3,)

    def distance(self,a):
        return (self.left-a.cd)*3

    def update(self,im):
        seen=timers(im)
        if self.ref is not None:
            chosen=identify(im,seen,self.ref)
            if chosen is None:return False
            seen=[chosen]
        candidates=[(x,v) for x,v in seen if 0<=self.left-v<=5 and v>0]
        if len(candidates)!=1:return False
        self.x,self.left=candidates[0]
        return True
