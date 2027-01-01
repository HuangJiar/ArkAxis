"""Local timeline editor. Editing and preview never send game input."""
import ctypes, copy, json, sys, os, datetime
import pc
import tkinter as tk
from tkinter import ttk, filedialog, messagebox
from pathlib import Path
import cv2 as cv
import numpy as np
from PIL import Image, ImageTk
import paths
from settings_ui import configure
if __name__=='__main__' and not (paths.RESOURCE/'Arknights-Tile-Pos').is_dir():
    if not configure():sys.exit(0)
    import importlib
    importlib.reload(paths)
from plan import ROOT, level, project, compile_plan, kind_alias, face_alias, DEPLOY_LEAD
from hud import Reader
from costbar import CostBar,CostBarError
from cards import encode, locate
import bridge
import portraits
import card_manager
from cooldown import timers,center,identify,reference
from plan import compile_live,uses_cd, unpack_action, deployment_mode, resume_plan, first_step
from ruler import hint,Ruler,label,matches,fee_only,stage_base,plan_cycle,validate_recovery
from recovery import MAX_CYCLE
import threading, queue, tempfile

INK='#192838'; MUTED='#597080'; TEAL='#007568'; PAPER='#f1f5f6'
OPS={'wait':'空操作','deploy':'部署','skill':'技能','retreat':'撤退'}
FACES=dict(zip('RLUDN','右左上下无'))
LOCAL=ROOT/'local'
LOCAL.mkdir(exist_ok=True)

def loadfile(f):
    return bridge.import_plan(json.loads(Path(f).read_text(encoding='utf-8-sig')))

def pretty(t):
    if isinstance(t,int):return 'F'+str(t)
    if 'seconds' in t:return f"{t['seconds']}s{t['tick']}"
    if 'cd' in t:return f"CD{t['cd']/10:.1f}"
    return str(t['dp'])+'+'+(str(t['pct'])+'%' if 'pct' in t else str(t.get('tick',0)))

def parse(s):
    s=s.strip().upper()
    if 'S' in s:
        import re
        match=re.fullmatch(r'([0-9]+)S([0-9]+)',s)
        if not match:raise ValueError('费用尺全局秒数和循环刻度示例 13s28')
        return dict(seconds=int(match[1]),tick=int(match[2]))
    if s.startswith('CD'):
        import re
        if not re.fullmatch(r'CD[0-9]{1,2}(?:[.][0-9])?',s):raise ValueError('再部署剩余秒数示例 CD59.1')
        return {'cd':round(float(s[2:])*10)}
    if '+' not in s:return int(s.removeprefix('F'))
    d,p=s.split('+')
    return {'dp':int(d),**({'pct':float(p[:-1])} if p.endswith('%') else {'tick':int(p)})}

def expand(a):
    out=copy.deepcopy(unpack_action(a))
    out.setdefault('name','')
    out['op']=kind_alias.get(out['op'],out['op'])
    out['face']=face_alias.get(out.get('face'),out.get('face','N'))
    return out

HISTORY=LOCAL/'studio-history.json'
DEFAULT_PLAN=ROOT/'plans'/'practice.json'

def history():
    try:
        data=json.loads(HISTORY.read_text(encoding='utf8'))
        return data if isinstance(data,dict) else {}
    except (OSError,ValueError):return {}

def folder(data,key,default):
    try:
        value=data.get(key)
        if isinstance(value,str) and value and Path(value).is_dir():return Path(value)
    except (OSError,ValueError):pass
    return default

def validate_editor_plan(plan):
    level(plan['stage'])
    if not isinstance(plan['actions'],list):raise ValueError('操作轴必须是列表')
    for raw in plan['actions']:
        a=expand(raw)
        if a['op'] not in ('slow_point','pulse'):pretty(a['at'])

def startup(path,data):
    file=path or data.get('last')
    if not file:return DEFAULT_PLAN,loadfile(DEFAULT_PLAN),None,''
    try:
        file=Path(file).resolve()
        plan=loadfile(file)
        rank=None
        if 'rows' in plan:
            rank=0 if path else data.get('rank',0)
            plan=bridge.report_plan(plan,rank,resolve=not bool(plan['rows'][rank].get('errors')))
        validate_editor_plan(plan)
        return file,plan,rank,''
    except Exception as exc:
        return DEFAULT_PLAN,loadfile(DEFAULT_PLAN),None,f'无法恢复 {file}，已打开示例轴。{exc}'

def safe(fn):
    def go(*a,**kw):
        try:return fn(*a,**kw)
        except Exception as e:messagebox.showerror('请检查',str(e),parent=a[0].root)
    return go

class Studio:
    def __init__(self,root,path=None):
        self.root=root
        self.zoom=max(.78,min(root.winfo_screenwidth()/1450,root.winfo_screenheight()/940,2))
        self.px=lambda n:round(n*self.zoom)
        root.title('方舟操作轴   /   生效帧'+('与 ArkLab' if bridge.lab_ready(bridge.LAB) else ''))
        root.configure(bg=PAPER)
        root.geometry(f'{self.px(1250)}x{self.px(770)}')
        root.minsize(self.px(1050),self.px(690))
        font=('Microsoft YaHei UI',-self.px(14))
        root.option_add('*Font',font)
        style=ttk.Style(root);style.theme_use('clam')
        style.configure('.',font=font,foreground=INK,background=PAPER)
        style.configure('TButton',background='white',borderwidth=0,padding=(self.px(13),self.px(7)),width=0)
        style.map('TButton',background=[('active','#d7eceb')])
        style.configure('Go.TButton',background=TEAL,foreground='white')
        style.map('Go.TButton',background=[('active','#005d52')])
        style.configure('Treeview',background='white',fieldbackground='white',rowheight=self.px(38),borderwidth=0)
        style.map('Treeview',background=[('selected','#c8efe5')],foreground=[('selected','#00483d')])
        style.configure('Treeview.Heading',background='#e4edf0',padding=(0,self.px(7)))
        self.history=history()
        self.path,self.plan,rank,notice=startup(path,self.history)
        self.dirty=False;self.image=None;self.source='未读取画面'
        self.ruler_snapshot=None
        self.steps=[];self.index=0;self.grid=tk.BooleanVar(value=True)
        self.auto=tk.BooleanVar(value=True)
        top=tk.Frame(root,bg=INK);top.pack(fill='x')
        tk.Label(top,text='方舟操作轴  ·  生效帧',font=(font[0],-self.px(20),'bold'),bg=INK,fg='white').pack(side='left',padx=self.px(18),pady=self.px(13))
        self.title=tk.Label(top,bg=INK,fg='#90dfca',font=font)
        def btn(f,t,fn,style='TButton',side='left'):
            ttk.Button(f,text=t,command=fn,style=style).pack(side=side,padx=self.px(3),pady=self.px(3))
        self.btn=btn
        btn(top,'从选中操作执行',lambda:self.live(True),'Go.TButton','right')
        btn(top,'从头执行',self.live,'Go.TButton','right')
        if bridge.lab_ready(bridge.LAB):btn(top,'ArkLab',self.lab,side='right')
        for label,fn in [('轴设置',self.options),('保存副本',self.save),('打开 JSON',self.open),('新建',self.new)]:
            btn(top,label,fn,side='right')
        self.title.pack(side='left',fill='x',expand=True)
        main=tk.Frame(root,bg=PAPER);main.pack(fill='both',expand=True,padx=self.px(14),pady=self.px(12))
        left=ttk.Frame(main);left.pack(side='left',fill='both',expand=True)
        right=ttk.Frame(main,width=self.px(492));right.pack(side='right',fill='y',padx=(self.px(14),0));right.pack_propagate(False)
        r=ttk.Frame(left);r.pack(fill='x')
        btn(r,'读取游戏',self.capture,'Go.TButton')
        btn(r,'打开截图',self.picture)
        btn(r,'按名绑定',self.bind_names)
        btn(r,'卡片管理',self.manage_cards)
        ttk.Checkbutton(r,text='显示格位',variable=self.grid,command=self.draw).pack(side='left',padx=8)
        ttk.Checkbutton(r,text='点头像时记住外观',variable=self.auto).pack(side='left')
        self.cv=tk.Canvas(left,bg='#111b25',highlightthickness=0,cursor='crosshair',width=1,height=1)
        self.cv.pack(fill='both',expand=True,pady=self.px(7))
        self.cv.bind('<Configure>',self.draw);self.cv.bind('<Button-1>',self.pick)
        self.cv.bind('<Button-3>',self.from_card)
        self.cv.bind('<Shift-Button-3>',self.set_slow_point)
        self.tile_menu=tk.Menu(self.cv,tearoff=False)
        self.pending_tile=None
        root.bind('<Escape>',lambda _:self.cancel_tile())
        self.desc=ttk.Label(left,text='');self.desc.pack(anchor='w')
        for t in ['右键格子添加部署、技能或撤退。左键修改目标，右键头像添加部署。','Shift + 右键格子插入子弹时间选点，Shift + 右键底栏恢复最右头像。']:
            ttk.Label(left,text=t,foreground=MUTED).pack(anchor='w',pady=self.px(3))
        bar=ttk.Frame(right);bar.pack(fill='x')
        for label,fn in [('＋ 添加',lambda:self.edit(True)),('空操作',lambda:self.wait_dialog(True)),('选点修改',lambda:self.slow_dialog(True)),('编辑',self.edit),('↑',lambda:self.move(-1)),('↓',lambda:self.move(1)),('删除',self.remove)]:
            btn(bar,label,fn)
        extra=ttk.Frame(right);extra.pack(fill='x')
        btn(extra,'过1帧',self.add_pulse)
        btn(extra,'再部署参照',self.choose_timer)
        ttk.Label(extra,text='时机示例 CD59.1',foreground=MUTED).pack(side='left')
        wrap=ttk.Frame(right);wrap.pack(fill='both',expand=True,pady=self.px(7))
        self.tree=ttk.Treeview(wrap,show='headings',columns=('n','t','op','name','xy','dir'),selectmode='browse')
        sb=ttk.Scrollbar(wrap,orient='vertical',command=self.tree.yview)
        self.tree.configure(yscrollcommand=sb.set)
        sb.pack(side='right',fill='y');self.tree.pack(fill='both',expand=True)
        self.tree.tag_configure('uncertain',foreground='#a34800',background='#fff1da')
        for k,n,w in zip(self.tree['columns'],['#','目标生效','操作','干员','格位','向'],[32,93,118,94,59,34]):
            self.tree.heading(k,text=n);self.tree.column(k,width=self.px(w),minwidth=20,anchor='center')
        self.tree.bind('<<TreeviewSelect>>',self.select);self.tree.bind('<Double-1>',lambda _:self.edit())
        self.detail=ttk.Label(right,wraplength=self.px(465),justify='left',foreground=TEAL)
        self.detail.pack(anchor='w',pady=self.px(6))
        ttk.Label(right,text='指定生效帧。△ 表示同显或无法直接辨帧。\nF8 启动，F10 急停。空格必须绑定暂停，游戏保持 1 倍速。',foreground=MUTED).pack(anchor='w')
        foot=ttk.Frame(root);foot.pack(fill='x',padx=self.px(14),pady=(0,self.px(10)))
        self.status=ttk.Label(foot,foreground=TEAL,wraplength=self.px(830));self.status.pack(side='left')
        btn(foot,'路径设置',lambda:configure(root),side='right')
        btn(foot,'使用说明',lambda:os.startfile(str(ROOT/'使用说明.txt')),side='right')
        btn(foot,'运行记录',lambda:os.startfile(str(LOCAL)),side='right')
        root.protocol('WM_DELETE_WINDOW',lambda: self.discard() and root.destroy())
        if self.path==DEFAULT_PLAN and (LOCAL/'pc.png').exists():self.setimage(LOCAL/'pc.png','首次测试截图 · 0-2')
        else:self.describe()
        self.refresh(False)
        if notice:self.status.config(text=notice)
        elif path:self.remember('open_dir',rank)
    def remember(self,key,rank=None):
        path=self.path.resolve()
        self.history.update(last=str(path),**{key:str(path.parent)})
        self.history.pop('rank',None)
        if rank is not None:self.history['rank']=rank
        temp=None
        try:
            with tempfile.NamedTemporaryFile(mode='w',encoding='utf8',dir=HISTORY.parent,delete=False) as out:
                temp=Path(out.name)
                json.dump(self.history,out,ensure_ascii=False,indent=2)
            temp.replace(HISTORY)
        except OSError as exc:
            self.status.config(text=f'文件操作已完成，但无法保存历史记录。{exc}')
            if temp:
                try:temp.unlink(missing_ok=True)
                except OSError:pass
    def discard(self):
        return not self.dirty or messagebox.askyesno('更换方案','有未另存的修改，放弃这些修改？')
    def refresh(self,dirty=True):
        self.pending_tile=None
        self.dirty|=dirty
        meter='  ·  外部费用尺' if self.plan.get('external_ruler') and not uses_cd(self.plan) else ''
        self.title.config(text=f'{self.plan["stage"]}    /    {self.path.name}'+meter+('  *' if self.dirty else ''))
        self.tree.delete(*self.tree.get_children())
        self.steps=[]
        if self.plan['actions']:
            try:self.steps=compile_plan(self.plan,False)
            except Exception as e:self.status.config(text='请修正  '+str(e))
        else:self.status.config(text='先添加操作，再绑定卡位。')
        if self.steps:
            pending=list(dict.fromkeys(s.name for s in self.steps if s.kind=='deploy' and s.path[0] is None and s.name not in self.plan.get('portraits',{})))
            unresolved=[n for n in pending if not portraits.known(n)]
            self.status.config(text=('需要绑定卡位   '+'、'.join(unresolved)) if unresolved else f'共 {len(self.steps)} 步    ·    编辑模式，未发送输入')
            if pending and not unresolved:self.status.config(text='部署时按名定位   '+'、'.join(pending))
            if any(s.kind=='deploy' for s in self.steps):
                self.status.config(text=self.status.cget('text')+'  ·  '+deployment_mode(self.plan))
        for i,raw in enumerate(self.plan['actions']):
            a=expand(raw)
            tile=self.steps[i].tile if self.steps else a.get('tile',[])
            if a['op']=='slow_point':
                self.tree.insert('','end',iid=str(i),values=(i+1,'从下步起','子弹时间选点修改',
                    '场上干员' if tile else '底栏最右头像',','.join(map(str,tile or [])),''))
                continue
            if a['op']=='pulse':
                self.tree.insert('','end',iid=str(i),values=(i+1,'立即','过1帧','T × 1','',''))
                continue
            warning=self.warning(i)
            self.tree.insert('','end',iid=str(i),tags=('uncertain',) if warning else (),values=(i+1,('△ ' if warning else '')+pretty(a['at']),('部署·不确认' if a.get('skip_deploy_check') else '撤退·不确认' if a.get('skip_retreat_check') else OPS.get(a['op'],a['op']))+(' · 后逐帧' if a.get('step_after') else ' · 后减速' if a.get('slow_after') else ''),a['name'],','.join(map(str,tile)),FACES.get(a['face']) if a['op']=='deploy' else ''))
        self.index=max(0,min(self.index,len(self.plan['actions'])-1))
        if self.plan['actions']:
            self.tree.selection_set(str(self.index));self.tree.see(str(self.index))
        self.draw()
    def select(self,event):
        if self.tree.selection():self.index=int(self.tree.selection()[0]);self.draw()
    def warning(self,i):
        if not self.steps:return ''
        try:
            if self.steps[i].cd is not None:return '再部署倒计时，约 3 帧同显'
            return hint(self.plan,self.steps[i])
        except Exception as e:return str(e)
    def draw(self,event=None):
        c=self.cv;c.delete('all')
        w,h=c.winfo_width(),c.winfo_height()
        if min(w,h)<10:return
        W=min(w,int(h*16/9)); H=round(W*9/16);x0=(w-W)//2;y0=(h-H)//2
        self.box=(x0,y0,W,H)
        def point(p):return x0+W*p[0],y0+H*p[1]
        if self.image is not None:
            self.photo=ImageTk.PhotoImage(Image.fromarray(cv.cvtColor(cv.resize(self.image,(W,H),interpolation=cv.INTER_AREA),cv.COLOR_BGR2RGB)))
            c.create_image(x0,y0,anchor='nw',image=self.photo)
        else:c.create_rectangle(x0,y0,x0+W,y0+H,fill='#243346',outline='')
        self.detail.config(text='')
        self.points=[]
        try:m=level(self.plan['stage'])
        except Exception as e:self.status.config(text=str(e));return
        for y,row in enumerate(m['tiles']):
            for x,t in enumerate(row):
                if not t['buildableType']:continue
                a,b=point(project(m,x,y,False))
                self.points.append((a,b,x,y))
                if self.grid.get():
                    tag=c.create_text(a,b,text=f'{x},{y}',font=('Consolas',-self.px(12),'bold'),fill='white')
                    bb=c.bbox(tag)
                    bg=c.create_rectangle(bb,fill='#23384b',outline='')
                    c.tag_lower(bg,tag)
        if not self.steps or self.index>=len(self.steps):return
        s=self.steps[self.index];r=self.px(17)
        if s.kind=='pulse':
            self.detail.config(text='过1帧 · 使用 '+s.slow_label+' 进入子弹时间，只按一次 T，不核验推进帧数。')
            return
        if s.kind=='wait':
            self.detail.config(text=f'空操作 · {s.when} · 只等待读数，不操作干员。相同读数按同帧处理。')
            return
        if s.kind=='slow_point':
            a,b=point(s.slow_point)
            c.create_oval(a-r,b-r,a+r,b+r,outline='#5dfbd0',width=3)
            self.detail.config(text='子弹时间选点 → '+s.slow_label+'，持续到下次修改。仅用于实操。')
            return
        a,b=point(project(m,*s.tile,False))
        c.create_oval(a-r,b-r,a+r,b+r,outline='#ffd765',width=3)
        msg=f'{s.target}  ·  生效 {s.when}  ·  '+'选人提前量 '+str(s.slow_lead)+' 帧'
        if self.plan.get('clock')!='time':msg+='  ·  '+('逐帧 ' if s.step_before else '全程减速 ' if s.slow_before else '减速 ')+s.slow_label
        warning=self.warning(self.index)
        if warning:msg+='\n△ '+warning
        if s.kind=='deploy':
            if s.skip_retreat_check:msg+='\n已跳过撤退确认 · 未返费也会继续'
            if s.skip_deploy_check:msg+='\n已删除部署确认 · 未扣费也会继续'
            dx,dy={'R':(1,0),'L':(-1,0),'U':(0,-1),'D':(0,1),'N':(0,0)}[s.face]
            c.create_line(a,b,a+r*2.5*dx,b+r*2.5*dy,arrow='last',width=3,fill='#ffd765')
            p=s.path[0]
            if not p and portraits.known(s.name):
                msg+='\n按名部署 · 执行时在底栏查找当前外观'
                if self.image is not None:
                    try:
                        pos,score=portraits.resolve(self.image,s.name)
                        msg+=f' · 匹配 {score:.0%}'
                        x,y=point(pos)
                        c.create_rectangle(x-r,y-r,x+r,y+r,outline='#5dfbd0',width=3)
                    except (ValueError,RuntimeError):msg+=' · 本图未唯一匹配'
            elif p:
                if s.name in self.plan.get('portraits',{}):
                    msg+='\n已记住头像，部署时重新定位'
                    if self.image is not None:
                        try:p,score=locate(self.image,self.plan['portraits'][s.name]);msg+=f' · 匹配 {score:.0%}'
                        except RuntimeError:msg+=' · 本图未匹配';p=None
                else:msg+='\n固定卡位，部署前请核对手牌顺序'
                if p:
                    x,y=point(p);c.create_rectangle(x-r,y-r,x+r,y+r,outline='#5dfbd0',width=3)
            else:msg+='\n请点底栏中对应干员的脸部'
        self.detail.config(text=msg)
    @safe
    def manage_cards(self):
        self.cancel_tile()
        card_manager.Manager(self)
    @safe
    def bind_names(self):
        if self.image is None:raise ValueError('请先读取游戏或打开截图')
        pending=[]
        for raw in self.plan['actions']:
            a=expand(raw)
            n=a['name']
            if (a['op']=='deploy' and 'card' not in a and 'slot' not in a
                and n not in self.plan.get('cards',{}) and n not in self.plan.get('portraits',{})):
                pending.append(n)
        if not pending:raise ValueError('没有需要绑定的部署步骤')
        hits=portraits.suggest(self.image,pending)
        if not hits:raise ValueError('没有找到可靠匹配，请左键点头像手动绑定')
        lines=[f'{n}   横坐标 {p[0]:.1%}   匹配 {score:.0%}' for n,(p,_,score) in hits.items()]
        missing=set(pending)-hits.keys()
        if missing:lines.append('需手动绑定  '+'、'.join(sorted(missing)))
        if not messagebox.askokcancel('核对底栏头像后绑定','\n'.join(lines),parent=self.root):return
        for n,(point,chip,_) in hits.items():
            self.plan.setdefault('cards',{})[n]=point
            self.plan.setdefault('portraits',{})[n]=chip
        self.refresh()
    def put_slow(self,tile=None,add=True):
        item={'op':'slow_point'}
        if tile is not None:
            project(level(self.plan['stage']),*tile,False)
            item['tile']=list(tile)
        actions=self.plan['actions']
        if add:
            self.index=min(len(actions),self.index+1)
            actions.insert(self.index,item)
        else:actions[self.index]=item
        self.refresh()
    @safe
    def choose_timer(self):
        self.cancel_tile()
        ref=self.plan.get('cd_reference')
        if self.image is None:
            if ref and messagebox.askyesno('再部署参照','尚未读取画面。要恢复默认的最右侧冷却卡吗？',parent=self.root):
                self.plan.pop('cd_reference')
                self.refresh()
                self.describe()
                return
            if not ref:raise ValueError('先读取游戏或打开有红色冷却卡的截图')
            return
        im=self.image
        seen=timers(im)
        w=tk.Toplevel(self.root)
        w.title('再部署计时参照')
        w.transient(self.root)
        w.configure(bg=PAPER,padx=self.px(14),pady=self.px(12))
        w.resizable(False,False)
        w.bind('<Escape>',lambda _:w.destroy())
        ttk.Label(w,text='点击下方红色冷却卡。名称仅用于标注，执行时按冷却卡外观识别。').pack(anchor='w')
        width=self.px(864)
        height=self.px(97)
        c=tk.Canvas(w,width=width,height=height,bg=INK,highlightthickness=0,cursor='crosshair')
        c.pack(pady=self.px(10))
        band=im[round(.8*im.shape[0]):]
        c.pic=ImageTk.PhotoImage(Image.fromarray(cv.cvtColor(band,cv.COLOR_BGR2RGB)).resize((width,height)))
        c.create_image(0,0,image=c.pic,anchor='nw')
        row=ttk.Frame(w)
        row.pack(fill='x')
        ttk.Label(row,text='干员名（可留空）').pack(side='left')
        label=tk.StringVar(w,value=ref['name'] if ref else '')
        ttk.Combobox(row,textvariable=label,values=card_manager.names(self.plan),width=18).pack(side='left')
        status=ttk.Label(row,foreground=TEAL)
        status.pack(side='left',padx=self.px(12))
        choice=identify(im,seen,ref) if ref else None
        def mark():
            c.delete('mark')
            for x,v in seen:
                mid=center(x,v)*width/1920
                dx=width*59/1920
                c.create_rectangle(mid-dx,height*.19,mid+dx,height-4,outline='#50ffbe' if choice==(x,v) else '#ffc964',
                                   width=3 if choice==(x,v) else 1,tags='mark')
            status.config(text=f'已选 CD{choice[1]/10:.1f}' if choice else
                          '请点击带框的冷却卡' if seen else '未识别到冷却卡，请更换截图')
        def click(event):
            nonlocal choice
            hits=[item for item in seen if abs(center(*item)-event.x*1920/width)<=62 and event.y>=height*.15]
            if len(hits)!=1:
                status.config(text='请点击红色倒计时数字中心')
                return
            if choice!=hits[0]:label.set('')
            choice=hits[0]
            mark()
        def save(reset=False):
            if reset:
                self.plan.pop('cd_reference',None)
            else:
                if not choice:
                    status.config(text='请先选中一张冷却卡')
                    return
                try:
                    data=reference(im,choice,label.get())
                    if identify(im,seen,data)!=choice:raise ValueError('本图无法唯一识别，请换一张截图')
                except ValueError as exc:
                    messagebox.showerror('无法绑定',str(exc),parent=w)
                    return
                self.plan['cd_reference']=data
            w.destroy()
            self.refresh()
            self.describe()
        mark()
        c.bind('<Button-1>',click)
        buttons=ttk.Frame(w)
        buttons.pack(fill='x',pady=self.px(8))
        self.btn(buttons,'恢复默认（最右侧）',lambda:save(True))
        self.btn(buttons,'确认参照',save,'Go.TButton','right')
        self.btn(buttons,'取消',w.destroy,side='right')
        w.grab_set()

    def add_pulse(self):
        self.cancel_tile()
        actions=self.plan['actions']
        self.index=min(len(actions),self.index+1)
        actions.insert(self.index,dict(op='pulse'))
        self.refresh()

    def wait_dialog(self,add=False):
        actions=self.plan['actions']
        a={} if add else expand(actions[self.index])
        def apply(t,lead,hold):
            item=dict(op='wait',at=parse(t),lead=int(lead),**hold)
            compile_plan(dict(self.plan,actions=[item]),False)
            if add:
                self.index=min(len(actions),self.index+1)
                actions.insert(self.index,item)
            else:actions[self.index]=item
        self.dialog('空操作'+(' · 插在当前行之后' if add else ''),
            [('时机  3+0 / F120 / 13s28',pretty(a.get('at',dict(dp=3,tick=0)))),
             ('选人提前量  0 自动，9～60',a.get('lead',self.plan.get('lead',0)))],apply,after=a)
    def slow_dialog(self,add=False):
        tile=None if add else self.plan['actions'][self.index].get('tile')
        x,y=tile or ('','')
        choices=['底栏最右头像','场上干员']
        def apply(mode,x,y):
            self.put_slow([int(x),int(y)] if mode==choices[1] else None,add)
        self.dialog('子弹时间选点修改'+(' · 插在当前行之后' if add else ''),
            [('选点',choices[bool(tile)],choices),('场上列号',x),('场上行号',y)],apply)
    @safe
    def set_slow_point(self,e):
        x,y,w,h=self.box
        if not (x<e.x<x+w and y<e.y<y+h):return
        if (e.y-y)/h>.815:self.put_slow()
        else:
            tile=self.nearest_tile(e)
            if tile:self.put_slow(tile)
        return 'break'
    def nearest_tile(self,e):
        if not self.points:return None
        dist,col,row=min((np.hypot(u-e.x,v-e.y),col,row) for u,v,col,row in self.points)
        if dist<=self.box[2]*.055:return [col,row]
    def cancel_tile(self):
        if self.pending_tile is not None:
            self.pending_tile=None
            self.refresh(False)
    def tile_actions(self,tile):
        self.tile_menu.delete(0,'end')
        for kind,label in OPS.items():
            if kind=='wait':continue
            self.tile_menu.add_command(label=f'{label}  ({tile[0]}, {tile[1]})',
                command=lambda k=kind:self.edit(True,target_tile=tile,target_kind=k))
        self.tile_menu.add_command(label='子弹时间选点修改',command=lambda:self.put_slow(tile))
    @safe
    def from_card(self,e):
        self.cancel_tile()
        x,y,w,h=self.box
        point=[round((e.x-x)/w,5),round((e.y-y)/h,5)]
        if not (0<point[0]<1 and 0<point[1]<1):return
        if point[1]<=.815:
            tile=self.nearest_tile(e)
            if tile:
                self.tile_actions(tile)
                try:self.tile_menu.tk_popup(e.x_root,e.y_root)
                finally:self.tile_menu.grab_release()
            return
        if self.image is None:raise ValueError('请先读取游戏或打开截图')
        chip=portraits.signature(self.image,point)
        self.edit(True,(point,chip,portraits.identify(self.image,point)))
    @safe
    def pick(self,e):
        if self.pending_tile is not None:
            tile=self.nearest_tile(e)
            if tile:
                finish=self.pending_tile
                self.pending_tile=None
                finish(*tile)
                self.refresh()
            return
        if not self.plan['actions']:return
        a=expand(self.plan['actions'][self.index])
        x0,y0,w,h=self.box
        x,y=(e.x-x0)/w,(e.y-y0)/h
        if not (0<x<1 and 0<y<1):return
        if a['op'] in ('wait','pulse'):return
        if a['op']=='slow_point':
            tile=None if y>.815 else self.nearest_tile(e)
            if tile or y>.815:self.put_slow(tile,False)
            return
        if y>.815:
            if a['op']!='deploy':return
            if self.image is None:raise ValueError('请先读取游戏或打开底栏截图')
            name=a['name'];p=[round(x,5),round(y,5)]
            if self.auto.get():
                data=encode(self.image,p)
                locate(self.image,data)
                self.plan.setdefault('portraits',{})[name]=data
                self.plan.setdefault('cards',{})[name]=p
                a.pop('slot',None);a.pop('card',None)
            else:
                self.plan.get('portraits',{}).pop(name,None)
                a['card']=p;a.pop('slot',None)
        else:
            tile=self.nearest_tile(e)
            if not tile:return
            a.update(tile=tile);a.pop('drop',None)
            if a['op']!='deploy':
                a.pop('select',None);a.pop('name',None)
        self.plan['actions'][self.index]=a;self.refresh()
    def setimage(self,path,label):
        im=cv.imdecode(np.fromfile(str(path),np.uint8),cv.IMREAD_COLOR)
        if im is None or abs(im.shape[1]/im.shape[0]-16/9)>.005:raise ValueError('请选择无边框 16:9 截图')
        self.ruler_snapshot=None
        self.image=im;self.source=label;self.describe()
    def describe(self,*,live=False):
        if self.image is None:
            ref=self.plan.get('cd_reference')
            self.desc.config(text='请先读取游戏或打开一张暂停截图'+(' · 再部署参照 '+ref['name'] if ref else ''))
            return
        cycle=plan_cycle(self.plan)
        reader=Reader(cycle if 2<=cycle<=MAX_CYCLE and not uses_cd(self.plan) and self.plan.get('clock')!='time' else 30)
        reader.ignore_bar=bool(self.plan.get('external_ruler') and not uses_cd(self.plan))
        h=reader.read(self.image)
        if reader.ignore_bar and h:
            if live:
                try:
                    with CostBar() as meter:self.ruler_snapshot=meter.read(h,self.image.shape)
                except CostBarError as exc:self.ruler_snapshot=str(exc)
            sample=self.ruler_snapshot
            if not sample or isinstance(sample,str):
                note=sample or '截图无循环帧，请重新读取游戏'
                return self.desc.config(text=f'{self.source} · {h.dp} 费 · {note}')
            h=sample
        text=self.source+'   ·   '+(str(h) if h else '未识别费用条')
        seen=timers(self.image)
        ref=self.plan.get('cd_reference')
        if ref:
            match=identify(self.image,seen,ref)
            text+=' · 参照 '+ref['name']+(f' CD{match[1]/10:.1f}' if match else '（未匹配）')
        elif seen:text+=f' · 右侧冷却 CD{seen[-1][1]/10:.1f}'
        if uses_cd(self.plan):return self.desc.config(text=text)
        if h and self.plan.get('clock')!='time':
            try:
                clock=Ruler(self.plan,h)
                if clock.external:text+=f'  ·  {h.external.elapsed//30}s{h.tick}'
                if not clock.external:text+=f'  ·  {clock.cycle} 帧/费'
                if clock.fee_only:return self.desc.config(text=text+'  ·  纯费用轴')
                f=clock.frames
                text+='  ·  '+label(f)+(' 同显' if len(f)>1 else '（推算）')
            except CostBarError as exc:text+='  ·  '+str(exc)
            except Exception:text+='  ·  无法标定'
        elif h:text+='  ·  估时'
        self.desc.config(text=text)
    @safe
    def capture(self):
        client=pc.Client(self.plan.get('capture','FramePool'))
        self.image=client.grab();self.source='游戏快照 '+datetime.datetime.now().strftime('%H:%M:%S')
        self.ruler_snapshot=None
        self.describe(live=True);self.draw()
    @safe
    def picture(self,parent=None):
        f=filedialog.askopenfilename(parent=parent or self.root,filetypes=[('截图','*.png *.jpg *.jpeg *.bmp')])
        if f:self.setimage(f,'本地截图');self.draw()
    @safe
    def open(self):
        if not self.discard():return
        f=filedialog.askopenfilename(initialdir=folder(self.history,'open_dir',bridge.plans_dir()),filetypes=[('操作轴','*.json')])
        if not f:return
        plan=loadfile(f)
        rank=None
        if 'rows' in plan:
            from tkinter.simpledialog import askinteger
            n=askinteger('导入 ArkLab 结果','按结果排名选择方案（1 为首选）',initialvalue=1,minvalue=1,maxvalue=len(plan['rows']),parent=self.root)
            if n is None:return
            rank=n-1
            plan=bridge.report_plan(plan,rank,self.plan,resolve=not bool(plan['rows'][n-1].get('errors')))
        validate_editor_plan(plan)
        self.path=Path(f);self.plan=plan;self.index=0;self.dirty=False
        self.image=None;self.describe();self.refresh(False)
        self.remember('open_dir',rank)
    @safe
    def save(self):
        if self.pending_tile:raise ValueError('请先点地图完成部署，或按 Esc 取消')
        p=filedialog.asksaveasfilename(initialdir=folder(self.history,'save_dir',self.path.parent),initialfile=self.path.stem+'-副本.json',defaultextension='.json',filetypes=[('操作轴','*.json')])
        if p:
            Path(p).write_text(json.dumps(self.plan,ensure_ascii=False,indent=2),encoding='utf8')
            self.path=Path(p);self.dirty=False;self.refresh(False)
            self.remember('save_dir')
    def move(self,d):
        a=self.plan['actions'];i=self.index;j=i+d
        if 0<=j<len(a):a[i],a[j]=a[j],a[i];self.index=j;self.refresh()
    def remove(self):
        if self.plan['actions'] and messagebox.askyesno('删除动作','从当前草稿移除该操作？'):
            self.plan['actions'].pop(self.index);self.refresh()
    def dialog(self,title,fields,apply,*,after=None,deploy_check=False):
        self.cancel_tile()
        w=tk.Toplevel(self.root);w.configure(bg=PAPER);w.title(title);w.transient(self.root);w.grab_set()
        w.geometry(f'+{self.root.winfo_rootx()+self.px(250)}+{self.root.winfo_rooty()+self.px(80)}')
        values=[]
        action_var=None
        for i,field in enumerate(fields):
            k,v,*choices=field
            if isinstance(v,bool):
                t=tk.BooleanVar(w,value=v);values.append(t)
                ttk.Checkbutton(w,text=k,variable=t).grid(row=i,column=0,columnspan=2,
                    sticky='w',padx=self.px(14),pady=self.px(4))
                continue
            ttk.Label(w,text=k).grid(row=i,column=0,padx=self.px(14),pady=self.px(8),sticky='w')
            t=tk.StringVar(value=str(v));values.append(t)
            widget=ttk.Combobox(w,values=choices[0],state='normal' if len(choices)>1 and choices[1] else 'readonly',textvariable=t,width=22) if choices else ttk.Entry(w,textvariable=t,width=24)
            widget.grid(row=i,column=1,padx=self.px(15))
            if k=='动作':action_var=t
        row=len(fields)
        if deploy_check:
            skip=tk.BooleanVar(w,value=after.get('skip_deploy_check',False))
            check=ttk.Checkbutton(w,text='删除部署确认',variable=skip)
            check.grid(row=row,column=0,sticky='w',padx=self.px(14),pady=self.px(4))
            row+=1
            if action_var is not None:
                def update_check(*_):
                    if action_var.get()=='部署':check.grid()
                    else:check.grid_remove()
                action_var.trace_add('write',update_check)
                update_check()
        retreat_check=after is not None and action_var is not None
        if retreat_check:
            skip_retreat=tk.BooleanVar(w,value=after.get('skip_retreat_check',False))
            retreat_box=ttk.Checkbutton(w,text='跳过撤退确认',variable=skip_retreat)
            retreat_box.grid(row=row,column=0,sticky='w',padx=self.px(14),pady=self.px(4))
            row+=1
            def update_retreat(*_):
                if action_var.get()=='撤退':retreat_box.grid()
                else:retreat_box.grid_remove()
            action_var.trace_add('write',update_retreat)
            update_retreat()
        if after is not None:
            mode=tk.StringVar(w,value='step' if after.get('step_after') else 'slow' if after.get('slow_after') else '')
            ttk.Label(w,text='此操作后：').grid(row=row,column=0,sticky='w',padx=self.px(14))
            for offset,(text,value) in enumerate([('保持子弹时间','slow'),('逐帧过时间','step')],1):
                ttk.Checkbutton(w,text=text,variable=mode,onvalue=value,offvalue='').grid(
                    row=row+offset,column=0,sticky='w',padx=self.px(14),pady=self.px(4))
        def confirm(e=None):
            args=[t.get() if isinstance(t,tk.BooleanVar) else t.get().strip() for t in values]
            if after is not None:
                flags=dict(slow_after=mode.get()=='slow',step_after=mode.get()=='step')
                if deploy_check and skip.get() and (action_var is None or action_var.get()=='部署'):
                    flags['skip_deploy_check']=True
                if retreat_check and action_var.get()=='撤退' and skip_retreat.get():
                    flags['skip_retreat_check']=True
                args.append(flags)
            try:apply(*args)
            except Exception as ex:messagebox.showerror('请检查',str(ex),parent=w);return
            w.destroy()
            if self.pending_tile is not None:
                self.status.config(text='请左键点击地图上的部署格，按 Esc 取消。')
                self.cv.focus_set()
                return
            self.refresh();self.describe()
        w.bind('<Return>',confirm);w.bind('<Escape>',lambda _:w.destroy())
        ttk.Button(w,text='确定',style='Go.TButton',command=confirm).grid(row=len(fields),column=1,rowspan=3 if after is not None else 1,pady=self.px(14))
    def edit(self,add=False,binding=None,target_tile=None,target_kind='skill',card_name=''):
        self.cancel_tile()
        if not add and not self.plan['actions']:return
        a=expand(self.plan['actions'][self.index]) if not add else dict(at=0,op='deploy',name='',face='R')
        if a['op']=='slow_point':return self.slow_dialog()
        if a['op']=='pulse':return
        if a['op']=='wait':return self.wait_dialog()
        if card_name:a['name']=card_name
        if binding:a['name']=binding[2]
        options=card_manager.names(self.plan)
        if target_tile is not None:a.update(op=target_kind,tile=target_tile)
        x,y=a.get('tile',('',''))
        def apply(t,op,n,x,y,face,cost,lead,hold):
            if op=='空操作' and not (binding or card_name):
                item=dict(op='wait',at=parse(t),lead=int(lead),**hold)
                compile_plan(dict(self.plan,actions=[item]),False)
                if add:self.index=len(self.plan['actions']);self.plan['actions'].append(item)
                else:self.plan['actions'][self.index]=item
                return
            if (binding or card_name) and op!='部署':raise ValueError('从头像添加只支持部署')
            if not n and op=='部署':
                used={expand(item)['name'] for item in self.plan['actions']}|set(self.plan.get('cards',{}))
                n=next(f'@卡片{i}' for i in range(1,len(used)+2) if f'@卡片{i}' not in used)
            b=copy.deepcopy(a)
            b.pop('skip_deploy_check',None)
            b.pop('skip_retreat_check',None)
            b.update(at=parse(t),op=kind_alias[op],name=n,lead=int(lead),**hold)
            if x or y:b['tile']=[int(x),int(y)]
            elif op=='部署' and add:
                if cost:int(cost)
                self.pending_tile=lambda col,row:apply(t,op,n,str(col),str(row),face,cost,lead,hold)
                return
            elif op=='部署':raise ValueError('请输入列号和行号')
            elif not n:raise ValueError('请填写目标列号和行号')
            else:b.pop('tile',None)
            if not n:b.pop('name',None)
            if op!='部署':
                for key in ('card','slot','count','drop','face','cost'):b.pop(key,None)
            if op=='部署':
                b['face']=face_alias[face]
                if cost:b['cost']=int(cost)
                else:b.pop('cost',None)
            if b.get('tile')!=a.get('tile') or b['op']!=a['op']:
                for key in ('drop','select'):b.pop(key,None)
            if b['op']!=a['op']:b.pop('button',None)
            old=a['name']
            if not add and op=='部署' and old.startswith('@卡片') and n!=old and n not in options:
                card_manager.rename(self.plan,old,n)
            elif n!=old:
                for key in ('card','slot','count'):b.pop(key,None)
            if binding and (n not in options or messagebox.askyesno(
                    '更新头像',f'重新绑定「{n}」所有同名部署的头像？选择否将沿用已有卡片。',parent=self.root)):
                self.plan.setdefault('cards',{})[n]=binding[0]
                self.plan.setdefault('portraits',{})[n]=binding[1]
            if add:self.index=len(self.plan['actions']);self.plan['actions'].append(b)
            else:self.plan['actions'][self.index]=b
        if target_tile is not None and target_kind=='deploy':
            self.dialog(f'部署到 ({x}, {y})',[
                ('时机  F120 / 16+6 / 13s28',pretty(a['at'])),('选择卡片或输入名称，可留空','',options,True),
                ('朝向（箱子选无）','右',list(FACES.values())),('部署费用  可留空','')],
                lambda t,n,face,cost,hold:apply(t,'部署',n,str(x),str(y),face,cost,'0',hold),after=a,deploy_check=True)
            return
        if target_tile is not None or (not add and not a['name'] and a['op']!='deploy'):
            self.dialog('按格位操作',[
                ('时机  F120 / 16+6 / 13s28',pretty(a['at'])),('动作',OPS[a['op']],['技能','撤退']),
                ('列 x  从左起 0',x),('行 y  从上起 0',y),
                ('选人提前量  0 自动，9～60',a.get('lead',self.plan.get('lead',0)))],
                lambda t,op,x,y,lead,hold:apply(t,op,'',x,y,'无','',lead,hold),after=a)
            return
        self.dialog('添加操作' if add else '编辑操作',[
            ('时机  F120 / 16+6 / 13s28 或 16+20%',pretty(a['at'])),('动作',OPS[a['op']],list(OPS.values())),
            ('选择卡片或输入名称，可留空',a['name'],options,True),('列 x  新部署留空可点地图' if add else '列 x  从左起 0',x),('行 y  从上起 0',y),('朝向（箱子选无）',FACES[a['face']],list(FACES.values())),
            ('部署费用  可留空',a.get('cost','')),('选人提前量  0 自动，9～60',a.get('lead',self.plan.get('lead',0)))],apply,after=a,deploy_check=True)
    def new(self):
        if self.discard():self.options(True)
    def options(self,new=False):
        p={} if new else self.plan
        modes={'opening':'开局费用推算','anchor':'已知绝对帧','relative':'相对暂停点'}
        def apply(stage,mode,external,period,sync,start,base,natural,initial,early,late,pause,allow,team):
            level(stage)
            if external and mode=='估时':raise ValueError('接入费用尺时请将计时切换为「费用尺」')
            data=dict(stage=stage,clock='bar' if mode=='费用尺' else 'time',start_frame=int(start),sync=next(k for k,v in modes.items() if v==sync),late=int(late),pause_end=pause=='是',allow_ambiguous=allow=='是',team=team)
            data['external_ruler']=external
            if period:
                data['cycle']=int(period)
                if not 2<=data['cycle']<=MAX_CYCLE:raise ValueError(f'回费周期请填 2～{MAX_CYCLE} 的整数，或留空自动识别')
            if not 0<=data['late']<=10:raise ValueError('容差 0～10')
            data['deploy_lead']=int(early)
            if not 1<=data['deploy_lead']<=10:raise ValueError('部署提前量 1～10 帧')
            if base:
                data['stage_initial_dp']=int(base)
                if not 0<=int(base)<=99:raise ValueError('关卡初始费用应为 0～99')
            if natural:data['natural_at_start']=int(natural)
            if initial:data['initial_dp']=int(initial)
            self.image=None if new or stage!=self.plan['stage'] else self.image
            if new:self.plan=dict(actions=[]);self.path=ROOT/'plans'/'新轴.json';self.index=0
            self.plan.pop('cycle',None)
            self.plan.pop('stage_initial_dp',None)
            self.plan.pop('initial_dp',None);self.plan.pop('natural_at_start',None);self.plan.update(data)
        yn=['是','否']
        self.dialog('新建操作轴' if new else '轴设置',[
          ('关卡编号或 stageId',p.get('stage','0-2')),('计时','估时' if p.get('clock')=='time' else '费用尺',['费用尺','估时']),
          ('接入费用尺（自动读取当期帧数，0 起算）',p.get('external_ruler') is True),
          ('画面回费帧数/费（留空自动）',p.get('cycle') if p.get('cycle') not in (None,30) else ''),
          ('同步方式',modes[p.get('sync','opening')],list(modes.values())),('标定帧 / 相对起点',p.get('start_frame',0)),
          ('关卡初始费用（纯费用轴免填）',p.get('stage_initial_dp','')),
          ('已自然回复费用数  可留空',p.get('natural_at_start','')),('检查起点费用  可留空',p.get('initial_dp','')),
          ('部署提前暂停  1～10 帧',p.get('deploy_lead',DEPLOY_LEAD)),
          ('最大迟到帧  0～10',p.get('late',0)),('结束后暂停',yn[not p.get('pause_end',True)],yn),
          ('允许同显时确认',yn[not p.get('allow_ambiguous',False)],yn),('ArkLab 队伍规则',p.get('team','114'),['114','3'])],apply)
    @safe
    def lab(self):
        if self.pending_tile:raise ValueError('请先点地图完成部署，或按 Esc 取消')
        plan=copy.deepcopy(self.plan)
        payload=bridge.export_plan(plan)
        rows=[i for i,a in enumerate(plan['actions'],1) if expand(a)['op']!='slow_point']
        w=tk.Toplevel(self.root);w.title('ArkLab  ·  离线预演')
        w.configure(bg=PAPER);w.transient(self.root);w.grab_set()
        w.geometry(f'+{self.root.winfo_rootx()+self.px(130)}+{self.root.winfo_rooty()+self.px(90)}')
        pad=self.px(14)
        ttk.Label(w,text=f'{plan["stage"]}   /   {payload["team"]} 队伍规则   /   从开局模拟   /   种子 0',foreground=TEAL).pack(anchor='w',padx=pad,pady=pad)
        box=tk.Text(w,width=69,height=16,wrap='word',relief='flat',padx=pad,pady=pad,fg=INK)
        box.pack(padx=pad)
        def show(msg):
            box.configure(state='normal');box.delete('1.0','end');box.insert('end',msg);box.configure(state='disabled')
        show('仅使用本机 ArkLab，预演不会连接游戏。使用原方案中的干员属性，缺失项由 ArkLab 按队伍规则估算。\n\n'+'\n'.join(str(a) for a in payload['actions']))
        row=ttk.Frame(w);row.pack(fill='x',pady=pad,padx=pad)
        def export():
            target=filedialog.asksaveasfilename(parent=w,initialdir=bridge.plans_dir(),initialfile=Path(self.path).stem+'-轴.json',defaultextension='.json')
            if target:bridge.save(payload,Path(target))
        done=queue.Queue()
        def job():
            try:done.put(bridge.preview(plan))
            except Exception as e:done.put(e)
        def receive():
            if not w.winfo_exists():return
            if done.empty():w.after(180,receive);return
            result=done.get()
            if isinstance(result,Exception):
                show('预演失败\n'+str(result));runbutton.configure(state='normal');return
            path,report=result;res=report['rows'][0]
            lines=[f"无漏怪胜利 {res['wins']}/{res['trials']}    漏怪 {res['leaks']}    结算 F{res['end']}",'']
            if res['errors']:lines+=['未能全部执行  '+str(res['errors'])]
            for f,i,dp,tick in res.get('inputs',[]):
                item=payload['actions'][i]
                note='    △ 费用尺不可用' if tick<0 else ''
                if tick==0 and len(matches(f,plan_cycle(plan)))>1:note='    △ 同显 '+label(matches(f,plan_cycle(plan)))
                lines.append(f"{rows[i]}. {item[2]} {OPS[item[1]]}    F{f}    确认前 {dp} + {tick if tick>=0 else '不可读'}{note}")
            lines+=['','结果目录  '+path.name,*report.get('warnings',[])]
            show('\n'.join(lines))
            self.btn(row,'打开回放',lambda:os.startfile(str(path/'replay.html')))
            self.btn(row,'结果文件',lambda:os.startfile(str(path)))
            def apply():
                try:self.plan=bridge.resolved(self.plan,report)
                except ValueError as e:messagebox.showerror('无法回填',str(e),parent=w);return
                self.refresh();w.destroy()
            if not res['errors']:self.btn(row,'回填生效帧',apply,'Go.TButton')
        def start():
            runbutton.configure(state='disabled')
            show('ArkLab 正在计算。首次编译可能需要约半分钟。')
            threading.Thread(target=job,daemon=True).start();w.after(150,receive)
        runbutton=ttk.Button(row,text='本机预演',command=start,style='Go.TButton')
        runbutton.pack(side='left')
        self.btn(row,'导出轴',export)
    @safe
    def live(self,from_selected=False):
        if self.pending_tile:raise ValueError('请先点地图完成部署，或按 Esc 取消')
        plan=self.plan
        if from_selected:
            chosen=self.tree.selection()
            if not chosen:raise ValueError('请先在右侧选中要续打的操作')
            plan=resume_plan(plan,int(chosen[0]))
        steps=compile_live(plan)
        if from_selected:
            first=first_step(plan)
            target=next(a for a in steps if a.kind!='slow_point')
            title=target.target if target.kind in ('wait','pulse') else f'{target.target} {OPS[target.kind]}'
            summary=(f'续打第 {first}～{first+len(steps)-1} 步（含选中行）'
                     f'\n首个操作：{title} · {target.when}'
                     f'\n子弹时间选点：{target.slow_label}。请先退出选中面板，核对场上状态。')
            if plan['_resume']['stop']:summary+='\n'+plan['_resume']['stop']+'，保持暂停。'
        else:
            summary=deployment_mode(plan)+'\n可在关内暂停，或停在编队界面并启用 AFA 开局暂停。\n在编队界面按 F8 会点击「开始行动」，请先核对关卡和编队。'
            summary+='\n编队启动沿用游戏所选模式，正式战斗可能消耗理智。'
        cd=uses_cd(plan)
        if cd:
            if not from_selected:summary=deployment_mode(plan)
            ref=plan.get('cd_reference')
            summary+='\n请在关内暂停。再部署参照为 '+(ref['name'] if ref else '最右侧红色冷却卡')
        elif plan.get('clock')!='time':
            stage_base(plan)
            cycle=validate_recovery(plan)
            if plan.get('external_ruler'):
                summary+='\n费用尺自动读取当期帧数。进关前选择匹配的校准档，只运行一份费用尺。'
                if cycle!=30:summary+=f' 预计 {cycle} 帧/费。'
            else:summary+=f'\n按画面费用条计时，{cycle} 帧/费。'
        if not cd and not plan.get('external_ruler') and plan.get('clock')!='time' and plan.get('sync')!='relative' and not plan.get('allow_ambiguous',False):
            for i,a in enumerate(steps,1):
                if a.frame is not None and len(matches(a.frame,cycle))>1:
                    raise ValueError(f'第 {i} 步费用条同显 {label(matches(a.frame,cycle))}，无法唯一确认。请调整时机，或在轴设置中允许同显时确认。')
        automatic=list(dict.fromkeys(a.name for a in steps if a.kind=='deploy' and a.path[0] is None))
        if automatic:summary+='\n部署时按名匹配：'+'、'.join(automatic)+'。无法唯一匹配时停止。'
        if any(a.kind=='pulse' for a in steps):
            summary+='\n过1帧只按一次 T，不能保证恰好推进一帧。'
            if not plan.get('allow_ambiguous',False) and any((a.dp is not None or a.seconds is not None) and a.tick==0 for a in steps):
                summary+='\n当前未允许同显，0 格同显时会停止。可在轴设置中开启。'
        if not messagebox.askokcancel('核对执行计划',f'{plan["stage"]}   {len(steps)} 步'+
          '\n'+summary+
          '\n请启动 AFA，W 绑定暂停选中，T 和 R 分别绑定 165 ms、30 ms 过帧。请勿移动鼠标。'+
          ('\n再部署计时试用，0.1 秒约 3 帧。' if cd else '\n估时模式，不能验证生效帧。' if plan.get('clock')=='time' else '\n按游戏费用和费用尺循环帧确认，连接中断会停止。' if plan.get('external_ruler') else '\n纯费用轴，按当前费用和条内刻度确认。' if fee_only(plan) else '\n目标为暂停确认帧。开局推算要求还没有额外回费或扣费。')+
          '\n请核对关卡和编队，保持 1 倍速。\n请先停止其他自动操作。不会替你选择关卡。\n\n确认管理员提示后切回游戏，按 F8 才会恢复执行。\nF10 急停，检测到战斗运行中会自动暂停。'):return
        runpath=LOCAL/datetime.datetime.now().strftime('plan-%Y%m%d-%H%M%S-%f.json')
        runpath.write_text(json.dumps(plan,ensure_ascii=False,indent=2),encoding='utf8')
        rc=ctypes.windll.shell32.ShellExecuteW(None,'runas',str(Path(sys.executable).with_name('python.exe')),f'-X utf8 runner.py "local/{runpath.name}" --live',str(ROOT),1)
        if rc<=32:raise RuntimeError('未取得管理员授权，未启动')
        self.status.config(text='请看执行窗口。切回游戏按 F8 开始，F10 急停。')
        self.root.after(1500,lambda:self.poll(runpath))
    def poll(self,path):
        logs=[f for f in LOCAL.glob('*/run.log') if f.stat().st_mtime>path.stat().st_mtime]
        if logs:
            line=max(logs,key=lambda p:p.stat().st_mtime).read_text(encoding='utf8',errors='ignore').strip().splitlines()
            if line:
                self.status.config(text=line[-1])
                if '已发完' in line[-1] or '停止：' in line[-1]:return
        if datetime.datetime.now().timestamp()-path.stat().st_mtime<7200:self.root.after(1000,lambda:self.poll(path))

if __name__=='__main__':
    root=tk.Tk()
    app=Studio(root,sys.argv[1] if len(sys.argv)>1 else None)
    root.mainloop()
