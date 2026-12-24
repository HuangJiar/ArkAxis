"""Read red cooldown cards in tenths. No extrapolation between observations."""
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


class Cooldown:
    fee_only=False
    offset=0
    def __init__(self,im):
        seen=timers(im)
        if not seen:raise ValueError('未识别到红色再部署倒计时，请在干员冷却期间暂停')
        self.x,self.left=seen[-1]
        if len([v for _,v in seen if abs(self.left-v)<=5])!=1:
            raise ValueError('存在过于接近的冷却时间，无法唯一追踪')
        self.start=self.left
        if self.left<=0:raise ValueError('再部署倒计时已结束')

    @property
    def frames(self):
        return ((self.start-self.left)*3,)

    def distance(self,a):
        return (self.left-a.cd)*3

    def update(self,im):
        candidates=[(x,v) for x,v in timers(im) if 0<=self.left-v<=5 and v>0]
        if len(candidates)!=1:return False
        self.x,self.left=candidates[0]
        return True
