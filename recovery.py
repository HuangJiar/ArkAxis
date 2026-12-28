"""Fixed-rate natural DP recovery. A cycle starts on the frame that awards DP.

The game's fp24 clock and the visible bar have different origins. Keep them
separate: the last few pixels are not a linear 0..N-1 ruler on slow stages.
"""
from dataclasses import dataclass
from functools import lru_cache
from math import ceil, floor

UNIT=1<<24
STEP=UNIT//30
EPS=167
MAX_CYCLE=180


def scale(width,height):
    return min(width/1920,height/1080)


def geometry(k):
    # Game HUD at UI 100%, measured from the right edge of the client area.
    right=round(k)
    left=round(181*k)
    return left,right,180*k*1.03892


def native_tick(pixels,cycle,k):
    if pixels<2:return 0
    left,right,length=geometry(k)
    if pixels>=left-right:return cycle-1
    steps=round((pixels-1+length-(left-right))*cycle/length)
    return max(1,min(cycle-1,steps-1))


@dataclass(frozen=True)
class Recovery:
    required:int
    step:int=STEP
    k:float=1.

    @property
    def nominal(self):
        return round(self.required*30/UNIT) if self.step==STEP else round(self.required/self.step)

    def first(self,earned):
        return (earned*self.required-EPS+self.step-1)//self.step

    def empty_span(self,acc=0):
        # First step whose rounded bright width reaches 2 px. acc is the
        # residual at the beginning of this natural cycle, not spendable DP.
        left,right,length=geometry(self.k)
        threshold=self.required*(length-(left-right)+.5)/length
        return max(1,ceil((threshold-acc)/self.step))

    def phase(self,f,external):
        if not 0<=f<=500000:raise ValueError('费用尺范围限于开局后 50 万帧')
        earned=(f*self.step+EPS)//self.required
        start=self.first(earned)
        tick=f-start
        acc=start*self.step-earned*self.required
        if external:return earned,0 if tick<self.empty_span(acc) else tick
        left,right,length=geometry(self.k)
        ratio=max(0,acc+tick*self.step)/self.required
        pixels=floor(length*(ratio-1)+left-right+.5)+1
        return earned,native_tick(pixels,self.nominal,self.k)

    def candidates(self,earned,mark,external):
        start=self.first(earned)
        end=self.first(earned+1)
        if mark==0 and external:
            acc=start*self.step-earned*self.required
            return tuple(range(start,min(end,start+self.empty_span(acc))))
        return tuple(i for i in range(start,end) if self.phase(i,external)[1]==mark)

    def matches(self,f,external):
        earned,mark=self.phase(f,external)
        return self.candidates(earned,mark,external)


@lru_cache(maxsize=64)
def recovery(cycle,k=1.):
    return Recovery(round(cycle*UNIT/30),STEP,k)
