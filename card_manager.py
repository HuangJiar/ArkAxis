"""Per-plan card collection. Only compact signatures and points go into JSON."""
import base64
import tkinter as tk
from tkinter import ttk, messagebox, simpledialog
from PIL import Image, ImageTk
import cv2 as cv
from plan import unpack_action
from cards import locate
import portraits
from portraits import signature


def names(plan):
    return list(dict.fromkeys([*plan.get('portraits', {}), *plan.get('cards', {})]))


def references(plan, name):
    return [i for i, raw in enumerate(plan['actions'])
            if unpack_action(raw).get('name') == name]


def rename(plan, old, new):
    new = new.strip()
    if old == new:
        return
    keys = ('cards', 'portraits', 'units', 'on_field')
    if not new or any(new in plan.get(k, {}) for k in keys) or references(plan, new):
        raise ValueError('名称不能为空，也不能与已有卡片、干员或操作重名')
    indices = references(plan, old)
    for i in indices:
        action = plan['actions'][i]
        action[2 if isinstance(action, list) else 'name'] = new
    for k in keys:
        mapping = plan.get(k, {})
        if old in mapping:
            mapping[new] = mapping.pop(old)


def remove(plan, name):
    if references(plan, name):
        raise ValueError('操作轴仍在使用这张卡片，请先修改或删除相关操作。')
    for key in ('cards', 'portraits'):
        plan.get(key, {}).pop(name, None)


def collect(plan, name, image, point, *, replace=False):
    name = name.strip()
    if not name:
        raise ValueError('请填写卡片名称')
    if name in names(plan) and not replace:
        raise ValueError('已存在同名卡片，请选中后使用「重新采集」。')
    chip = signature(image, point)
    plan.setdefault('cards', {})[name] = list(point)
    plan.setdefault('portraits', {})[name] = chip


class Manager:
    def __init__(self, app):
        self.app = app
        self.plan = app.plan
        self.px = px = app.px
        self.target = None
        w = self.window = tk.Toplevel(app.root)
        w.title('卡片管理 · 当前操作轴')
        w.transient(app.root)
        w.configure(bg='#f1f5f6', padx=px(16), pady=px(12))
        w.resizable(False, False)
        w.bind('<Escape>', lambda _: self.cancel())
        bar = ttk.Frame(w)
        bar.pack(fill='x')
        app.btn(bar, '读取游戏', lambda: self.source(app.capture))
        app.btn(bar, '打开截图', lambda: self.source(lambda: app.picture(w)))
        self.hint = ttk.Label(bar, foreground='#007568')
        self.hint.pack(side='left', padx=px(8))
        self.canvas = tk.Canvas(w, width=px(864), height=px(97), bg='#192838',
                                highlightthickness=0, cursor='crosshair')
        self.canvas.pack(pady=px(9))
        self.canvas.bind('<Button-1>', self.pick)
        panel = ttk.Frame(w)
        panel.pack(fill='x')
        tree = self.tree = ttk.Treeview(panel, columns=('type','refs'), height=7,
                                         selectmode='browse')
        for col, title, width in zip(('#0','type','refs'), ('卡片名称','定位方式','引用步骤'), (315,150,310)):
            tree.heading(col, text=title)
            tree.column(col, width=px(width), stretch=True)
        sb = ttk.Scrollbar(panel, command=tree.yview)
        tree.configure(yscrollcommand=sb.set)
        sb.pack(side='right', fill='y')
        tree.pack(fill='both', expand=True)
        tree.bind('<<TreeviewSelect>>', lambda _: self.preview())
        tree.bind('<Double-1>', lambda _: self.deploy())
        self.detail = ttk.Label(w, foreground='#597080')
        self.detail.pack(anchor='w', pady=px(9))
        controls = ttk.Frame(w)
        controls.pack(fill='x')
        for title, fn in [('添加部署',self.deploy),('重新采集',self.retake),
                          ('重命名',self.edit_name),('删除未用卡片',self.delete)]:
            app.btn(controls, title, fn, 'Go.TButton' if title=='添加部署' else 'TButton')
        app.btn(controls,'本机头像库',self.shared)
        app.btn(controls, '完成', w.destroy, side='right')
        ttk.Label(w, text='卡片保存在当前操作轴中。关闭窗口后用「保存副本」写入 JSON。切换截图不会清空卡片。').pack(anchor='w', pady=px(6))
        self.reload()
        w.grab_set()

    def shared(self):
        w=tk.Toplevel(self.window)
        w.title('本机头像库 · 跨操作轴复用')
        w.transient(self.window)
        w.configure(bg='#f1f5f6',padx=self.px(12),pady=self.px(10))
        w.grab_set()
        current=self.current()
        chip=self.plan.get('portraits',{}).get(current)
        ttk.Label(w,text=f'本机游戏头像 {len(portraits.extracted()[0])} 张。下表为额外收录的外观。').pack(anchor='w')
        ttk.Label(w,text='同一名称可收录多个皮肤。请使用 ArkLab 操作轴里的名称。').pack(anchor='w')
        tree=ttk.Treeview(w,show='tree',height=7,selectmode='browse')
        tree.column('#0',width=self.px(430))
        tree.pack(fill='both',expand=True,pady=self.px(8))
        entries=[]
        images=[]
        def reload():
            tree.delete(*tree.get_children())
            entries.clear()
            images.clear()
            for n,chips in portraits.library().items():
                for number,data in enumerate(chips,1):
                    pic=Image.frombytes('L',(24,18),base64.b64decode(data))
                    images.append(ImageTk.PhotoImage(pic.resize((self.px(40),self.px(30)))))
                    tree.insert('','end',iid=str(len(entries)),image=images[-1],text=f'  {n} · 外观 {number}')
                    entries.append((n,data))
        def add():
            if not chip:
                messagebox.showinfo('请选择卡片','先在卡片管理里采集并选中一张带头像的卡片。',parent=w)
                return
            name=simpledialog.askstring('收录外观',f'将「{current}」的头像收录到以下名称',
                initialvalue='' if current.startswith('@卡片') else current,parent=w)
            if name is None:return
            try:
                if not portraits.remember(name,chip):
                    messagebox.showinfo('已收录','此名称下已有相同外观。',parent=w)
                reload()
            except (OSError,ValueError) as e:messagebox.showerror('收录失败',str(e),parent=w)
        def remove_one():
            if not tree.selection():return
            name,data=entries[int(tree.selection()[0])]
            if not messagebox.askyesno('移除外观',f'从本机库移除「{name}」的选中外观？不会修改已有操作轴。',parent=w):return
            try:
                portraits.forget(name,data)
                reload()
            except (OSError,ValueError) as e:messagebox.showerror('移除失败',str(e),parent=w)
        def close():
            w.destroy()
            self.window.grab_set()
            self.app.refresh(False)
        reload()
        bar=ttk.Frame(w)
        bar.pack(fill='x')
        self.app.btn(bar,'收录当前卡片',add,'Go.TButton')
        self.app.btn(bar,'移除选中外观',remove_one)
        self.app.btn(bar,'完成',close,side='right')
        w.protocol('WM_DELETE_WINDOW',close)
        w.bind('<Escape>',lambda _:close())

    def current(self):
        selected = self.tree.selection()
        return self.items[int(selected[0])] if selected else None

    def reload(self, focus=None):
        self.target = None
        self.tree.delete(*self.tree.get_children())
        self.items = names(self.plan)
        self.icons = []
        for i, name in enumerate(self.items):
            chip = self.plan.get('portraits', {}).get(name)
            opts = {}
            if chip:
                pic = Image.frombytes('L', (24,18), base64.b64decode(chip))
                self.icons.append(ImageTk.PhotoImage(pic.resize((self.px(40), self.px(30)))))
                opts['image'] = self.icons[-1]
            refs = '、'.join(str(j+1) for j in references(self.plan, name))
            self.tree.insert('', 'end', iid=str(i), text=name,
                             values=('头像匹配' if chip else '固定卡位', refs or '未使用'), **opts)
        if self.items:
            row = str(self.items.index(focus) if focus in self.items else 0)
            self.tree.selection_set(row)
            self.tree.see(row)
        self.preview()

    def source(self, read):
        read()
        self.preview()

    def preview(self):
        image = self.app.image
        cvw = self.canvas
        cvw.delete('all')
        self.hint.config(text=f'请点击「{self.target}」的新头像，Esc 取消' if self.target else '点击下方头像采集新卡片，可先采集再安排部署。')
        name = self.current()
        info = '双击卡片添加部署，或在部署编辑框中选择卡片。'
        if image is None:
            cvw.create_text(self.px(432), self.px(48), fill='white', text='读取游戏或打开 16:9 截图，显示待部署区')
        else:
            band = image[round(.8*image.shape[0]):]
            pic = Image.fromarray(cv.cvtColor(band, cv.COLOR_BGR2RGB))
            self.photo = ImageTk.PhotoImage(pic.resize((self.px(864), self.px(97))))
            cvw.create_image(0,0,anchor='nw', image=self.photo)
            chip = self.plan.get('portraits', {}).get(name)
            if chip:
                try:
                    (x,y),score = locate(image,chip)
                    x,y = x*self.px(864), (y-.8)*5*self.px(97)
                    cvw.create_rectangle(x-self.px(22),y-self.px(16),x+self.px(22),y+self.px(16),outline='#5dfbd0',width=2)
                    info = f'当前截图匹配 {score:.0%}，部署时会重新定位。'
                except RuntimeError:
                    info = '当前截图没有唯一匹配。中途出现的单位可以在出现后再核对。'
            elif name:
                info = '固定卡位不会随手牌移动。可用「重新采集」改为头像匹配。'
        self.detail.config(text=info)

    def cancel(self):
        if self.target:
            self.target = None
            self.preview()
        else:
            self.window.destroy()

    def retake(self):
        self.target = self.current()
        self.preview()

    def pick(self, event):
        if self.app.image is None:
            return
        point = [round(event.x/self.px(864),5), round(.8+.2*event.y/self.px(97),5)]
        name = self.target or simpledialog.askstring('采集卡片', '卡片名称，例如机械水獭、箱子', parent=self.window)
        if not name:
            return
        name = name.strip()
        if not name:
            return
        if self.target or (name not in names(self.plan) and references(self.plan,name)):
            if not messagebox.askyesno('更新绑定', f'将头像绑定到「{name}」，所有同名部署都会使用新头像。继续吗？', parent=self.window):
                return
        try:
            collect(self.plan, name, self.app.image, point, replace=bool(self.target))
        except (ValueError, RuntimeError) as exc:
            messagebox.showerror('采集失败', str(exc), parent=self.window)
            return
        self.changed(name)

    def changed(self, name=None):
        self.app.refresh()
        self.reload(name)

    def edit_name(self):
        old = self.current()
        if not old:
            return
        new = simpledialog.askstring('重命名', '将同步修改同名操作和干员配置', initialvalue=old, parent=self.window)
        if new is None or new.strip()==old:
            return
        try:
            rename(self.plan, old, new)
        except ValueError as exc:
            messagebox.showerror('重命名失败', str(exc), parent=self.window)
            return
        self.changed(new.strip())

    def delete(self):
        name = self.current()
        if not name:
            return
        if references(self.plan, name):
            messagebox.showinfo('卡片仍在使用', '请先修改或删除引用这张卡片的操作。', parent=self.window)
        elif messagebox.askyesno('删除卡片', f'移除「{name}」的头像和卡位？', parent=self.window):
            remove(self.plan, name)
            self.changed()

    def deploy(self):
        name = self.current()
        if name and not self.target:
            self.window.destroy()
            self.app.edit(True, card_name=name)
