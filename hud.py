"""Measure DP by outline features and track the phase separately from spending."""
import math
from dataclasses import dataclass
from pathlib import Path
import numpy as np
import cv2 as cv

def area(im, x,y,w,h):
    sy,sx = im.shape[0]/1440,im.shape[1]/2560
    return im[round(y*sy):round((y+h)*sy),round(x*sx):round((x+w)*sx)]

def parts(gray):
    lo,hi = np.percentile(gray, [30,97])
    if hi-lo<58: return []
    mask = (gray > (lo+.62*(hi-lo))).astype('uint8')
    n,labels,boxes,_=cv.connectedComponentsWithStats(mask)
    out=[]
    for k,(x,y,w,h,m) in enumerate(boxes[1:],1):
        if 49<=h<=74 and 13<=w<=65 and m>=220:
            chip=(labels[y:y+h,x:x+w]==k).astype('float32')
            out.append((x, cv.resize(chip,(12,16),interpolation=cv.INTER_AREA).flatten()))
    return [v for x,v in sorted(out,key=lambda p:p[0])]

def patch(im):
    return cv.cvtColor(cv.resize(area(im,2318,983,242,111),(242,111)),cv.COLOR_BGR2GRAY)

def features(im):
    return parts(patch(im)[:91,84:])

MODEL=Path(__file__).with_name('digits.npy')

@dataclass(frozen=True)
class Hud:
    dp:int
    tick:int
    paused:bool
    practice:bool
    confidence:float
    def __str__(self):
        return f'{self.dp} 费 + {self.tick} 格 · {"暂停" if self.paused else "运行"} · {"演习" if self.practice else "未确认演习"}'

class Reader:
    def __init__(self, cycle=30):
        self.cycle=cycle
        self.samples=np.load(MODEL,allow_pickle=False)
    def read(self,im):
        g=patch(im)
        # The hollow C-shaped diamond must also be visible, including in slow motion.
        white=float(np.median(g[43:58,22:31]))
        black=float(np.percentile(g[34:68,20:65],15))
        if white-black<55:return None
        shapes=parts(g[:91,84:])
        if not 1<=len(shapes)<=2:return None
        cost=0
        conf=1.
        for feature in shapes:
            errors=np.mean(np.square(self.samples-feature),axis=1)
            k=int(errors.argmin())
            if errors[k]>.080:return None
            conf=min(conf,1-float(errors[k]))
            cost=cost*10+k
        # Median over three rows of the bar rejects compressed video edge noise.
        row=np.median(g[100:105,:],axis=0)
        filled=row>black+(white-black)*.72
        # 0..29 are 30 positions including both ends. A full bar is 29, not 30.
        phase=round(float(filled.mean())*(self.cycle-1))
        if cost<99 and np.count_nonzero(filled!=(np.arange(len(row))<filled.sum()))>12:return None
        paused=self.is_paused(im)
        red=area(im,900,105,155,32).astype('int16')
        practice=bool(((red[:,:,2]-red[:,:,1])>34).mean()>.61)
        return Hud(cost,min(phase,self.cycle-1),paused,practice,round(conf,3))
    @staticmethod
    def is_paused(im):
        # Two bars when running, solid triangle when paused.
        a=area(im,2369,77,93,60)[:,:,1]
        w=a.shape[1]
        lo,hi=np.percentile(a,[10,90])
        return bool(hi-lo>25 and (a[:,w//3:2*w//3]>(lo*.4+hi*.6)).mean()>.45)
