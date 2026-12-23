import tkinter as tk
from tkinter import ttk, filedialog, messagebox
import json
from paths import CONFIG,read_config,resolve,resource,gamedata,lab_ready

def validate(data):
    res=resource(resolve(data['maa']))
    if not res or not (res/'Arknights-Tile-Pos').is_dir() or not any((res/'Arknights-Tile-Pos').glob('*.json')):
        raise ValueError('请选择含 resource/Arknights-Tile-Pos 的 MAA 安装目录，也可直接选 resource。')
    game=gamedata(resolve(data['game_data']))
    if game and not (game/'levels').is_dir():
        raise ValueError('找不到游戏数据的 levels 目录。不需要时请留空。')
    lab=resolve(data['arklab'])
    if lab and not lab_ready(lab):
        raise ValueError('ArkLab 目录需要 battle.py 和 .venv/Scripts/python.exe。不使用时请留空。')

def configure(parent=None):
    window=tk.Toplevel(parent) if parent else tk.Tk()
    window.title('ArkAxis · 路径设置')
    window.resizable(False,False)
    saved=False
    values={}
    current=read_config()
    ttk.Label(window,text='只需选择 MAA 安装目录。其余两项可以留空。').grid(row=0,column=0,columnspan=3,padx=16,pady=14,sticky='w')
    def browse(key):
        folder=filedialog.askdirectory(parent=window,mustexist=True)
        if folder:values[key].set(folder)
    for i,(key,label) in enumerate([('maa','MAA 目录'),('game_data','游戏数据（可选）'),('arklab','ArkLab（可选）')],1):
        var=tk.StringVar(window,value=current.get(key,''))
        values[key]=var
        ttk.Label(window,text=label).grid(row=i,column=0,padx=14,pady=8,sticky='w')
        ttk.Entry(window,textvariable=var,width=48).grid(row=i,column=1)
        ttk.Button(window,text='浏览',command=lambda k=key:browse(k)).grid(row=i,column=2,padx=12)
    def save():
        nonlocal saved
        data={k:v.get().strip() for k,v in values.items()}
        try:
            validate(data)
            CONFIG.parent.mkdir(exist_ok=True)
            tmp=CONFIG.with_suffix('.json.tmp')
            tmp.write_text(json.dumps(data,ensure_ascii=False,indent=2),encoding='utf8')
            tmp.replace(CONFIG)
        except (ValueError,OSError,RuntimeError) as exc:
            messagebox.showerror('路径设置',str(exc),parent=window)
            return
        saved=True
        window.destroy()
    ttk.Label(window,text='游戏数据留空时按普通关卡处理。ArkLab 留空时隐藏预演按钮。').grid(row=4,column=0,columnspan=3,padx=16,sticky='w',pady=8)
    ttk.Button(window,text='保存，下次启动生效' if parent else '保存并启动',command=save).grid(row=5,column=0,columnspan=3,pady=14)
    if parent:
        window.transient(parent)
        window.grab_set()
        parent.wait_window(window)
    else:window.mainloop()
    return saved
