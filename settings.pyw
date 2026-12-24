"""Windows Route Guard settings. Only the local thread index and our own settings."""
from route_policy import EFFORTS, MODES, SETTINGS, read_rules, save_rules, set_row, birth_ms, resolve_rule, scope_key
from pathlib import Path
from contextlib import closing
from datetime import datetime
from copy import deepcopy
import ctypes
import json
import os
import re
import sqlite3
import time
import tkinter as tk
from tkinter import messagebox, ttk
from tkinter.font import Font

INK = "#192E35"
MUTED = "#536872"
PAPER = "#FFFFFF"
FAINT = "#F3F6F8"
LINE = "#DFE6E9"
TEAL = "#006C60"
MINT = "#DDF5EC"
AMBER = "#945509"
MODES_ZH = dict(zip(MODES, ("关闭", "仅监测", "仅音频", "仅指纹", "音频 + 指纹")))
SOURCES = {"all": "全局", "new": "新对话", "default": "内置"}
PROFILES = {"all": "全局默认", "new": "新对话"}
EDITION = "个人版"
VERSION = "1.9.0"


def history(home):
    """No rollout paths, messages, previews, account metadata or credentials."""
    uri = (home / "state_5.sqlite").as_uri() + "?mode=ro"
    with closing(sqlite3.connect(uri, uri=True, timeout=.4)) as db:
        cols = {r[1] for r in db.execute("PRAGMA table_info(threads)")}
        if not {"id", "title", "updated_at"} <= cols:
            raise ValueError("会话索引版本不兼容")
        title = "coalesce(nullif(name,''),title)" if "name" in cols else "title"
        items = ["id", f"substr({title},1,120)", "updated_at"]
        items.extend(c if c in cols else "NULL" for c in ("cwd", "archived", "model", "reasoning_effort"))
        where = ["agent_path IS NULL"] if "agent_path" in cols else []
        # Some desktop builds leave has_user_event at zero even on active chats.
        if "source" in cols:
            where.append("instr(lower(coalesce(source,'')), 'subagent')=0")
        sql = "SELECT " + ",".join(items) + " FROM threads"
        if where:
            sql += " WHERE " + " AND ".join(where)
        rows = {}
        for sid, title, ts, cwd, archived, model, effort in db.execute(sql + " ORDER BY updated_at DESC"):
            if not isinstance(sid, str) or not re.fullmatch(r"[a-fA-F0-9-]{32,36}", sid):
                continue
            rows[scope_key(sid)] = dict(sid=sid, title=" ".join((title or "未命名会话").split()),
                updated=datetime.fromtimestamp(ts).strftime("%m/%d"), folder=Path(cwd or "").name,
                archived=archived, model=model or "未知", effort=effort or "未知", born=birth_ms(sid, home))
        return rows


def commit(path, data, last, original):
    final = deepcopy(data)
    if final["rules"].get("new"):
        final["since"] = original["since"] or int(time.time() * 1000)
    raw = save_rules(path, final, last)
    return final, raw


def button(parent, name, cmd, bg=PAPER, fg=TEAL, **kw):
    return tk.Button(parent, text=name, command=cmd, font=BODY, cursor="hand2",
        bd=0, relief="flat", highlightthickness=0, bg=bg, fg=fg,
        activebackground=MINT, activeforeground=TEAL, padx=12, pady=6, **kw)


def label(parent, name, color=INK, font=None, **kw):
    return tk.Label(parent, text=name, fg=color, bg=parent["bg"], anchor="w",
                    font=font or BODY, bd=0, **kw)


def shorten(s, font, limit):
    if font.measure(s) <= limit:
        return s
    while s and font.measure(s + "…") > limit:
        s = s[:-1]
    return s + "…"


class Panel:
    def __init__(self, root, app, home):
        global BODY, SMALL, STRONG, TITLE
        self.root, self.path, self.home = root, app / SETTINGS, home
        self.scope, self.rows, self.widgets = "all", {}, {}
        self.data, self.last = read_rules(self.path)
        self.original = deepcopy(self.data)
        root.title("Route Guard  ·  检测设置")
        root.configure(bg=FAINT)
        w, h = root.winfo_screenwidth(), root.winfo_screenheight()
        self.scale = k = min(1.5, max(.83, min(w / 1280, (h - 70) / 755)))
        self.px = px = lambda n: round(k * n)
        root.geometry(f"{px(1080)}x{px(728)}+{max(0,(w-px(1080))//2)}+{max(0,(h-px(728))//2-20)}")
        root.minsize(px(1000), px(675))
        def font(sz, bold=False):
            return Font(root, family="Microsoft YaHei UI", size=-px(sz), weight="bold" if bold else "normal")
        BODY, SMALL, STRONG, TITLE = font(14), font(12), font(14, True), font(21, True)
        root.option_add("*TCombobox*Listbox.font", BODY)
        st = ttk.Style(root)
        st.theme_use("clam")
        st.configure("TCombobox", fieldbackground=PAPER, foreground=INK, font=BODY, padding=px(4),
                     bordercolor=LINE, arrowcolor=TEAL, arrowsize=px(13), lightcolor=PAPER, darkcolor=PAPER)
        st.map("TCombobox", fieldbackground=[("readonly", PAPER)], foreground=[("readonly", INK)],
               selectbackground=[("readonly", PAPER)], selectforeground=[("readonly", INK)])
        st.configure("Treeview", rowheight=px(46), font=SMALL, borderwidth=0, foreground=INK,
                     fieldbackground=PAPER, background=PAPER)
        st.map("Treeview", background=[("selected", MINT)], foreground=[("selected", TEAL)])
        st.configure("Vertical.TScrollbar", arrowsize=px(11), borderwidth=0, troughcolor=FAINT)
        top = tk.Frame(root, bg=PAPER, height=px(68))
        top.pack(fill="x")
        top.pack_propagate(False)
        logo = tk.Canvas(top, height=px(40), width=px(36), bg=PAPER, highlightthickness=0)
        logo.pack(side="left", padx=(px(24),px(10)))
        logo.create_polygon(*map(px,(18,2,34,8,33,23,28,31,18,38,8,31,3,23,2,8)), fill=TEAL)
        logo.create_line(*map(px,(10,18,16,24,26,13)), fill=PAPER, width=px(3), capstyle="round")
        label(top, "Route Guard", font=TITLE).pack(side="left")
        label(top, "  /  检测设置", MUTED).pack(side="left")
        label(top, EDITION+"  "+VERSION, TEAL, SMALL, padx=px(9), pady=px(4)).pack(side="left",padx=px(7))
        self.master = button(top, "", self.toggle)
        self.master.pack(side="right", padx=px(24))
        label(top, "检测总开关", MUTED, SMALL).pack(side="right")
        tk.Frame(root, bg=LINE,height=1).pack(fill="x")
        foot = tk.Frame(root, bg=PAPER, height=px(62))
        foot.pack(side="bottom", fill="x")
        foot.pack_propagate(False)
        self.save_btn = button(foot, "  保存设置  ", self.save, TEAL, PAPER)
        self.save_btn.pack(side="right", padx=(px(8),px(24)))
        button(foot, "重新载入", self.reload, FAINT, MUTED).pack(side="right")
        self.status = label(foot, "", MUTED)
        self.status.pack(side="left", padx=px(24))
        tk.Frame(root, bg=LINE,height=1).pack(side="bottom", fill="x")
        side = tk.Frame(root, bg=PAPER, width=px(295))
        side.pack(side="left", fill="y")
        side.pack_propagate(False)
        tk.Frame(root, bg=LINE,width=1).pack(side="left",fill="y")
        label(side, "适用范围", MUTED, SMALL).pack(anchor="w",padx=px(22),pady=(px(16),px(8)))
        self.tabs = {}
        for key, name in PROFILES.items():
            b = button(side, "   "+name, lambda s=key:self.navigate(s), anchor="w")
            b.pack(fill="x", padx=px(12),pady=1,ipady=px(2))
            self.tabs[key] = b
        strip = tk.Frame(side, bg=PAPER)
        strip.pack(fill="x", padx=px(22), pady=(px(14),px(6)))
        label(strip, "历史会话", MUTED, SMALL).pack(side="left")
        self.refresh_btn = button(strip, "刷新", self.refresh)
        self.refresh_btn.configure(font=SMALL, padx=0, pady=0)
        self.refresh_btn.pack(side="right")
        self.find = tk.StringVar()
        frame = tk.Frame(side, bg=FAINT, highlightbackground=LINE, highlightthickness=1)
        frame.pack(fill="x", padx=px(16))
        label(frame, "搜索", MUTED, SMALL).pack(side="left",padx=px(7))
        tk.Entry(frame, font=BODY, textvariable=self.find, relief="flat", bg=FAINT, fg=INK,
                 insertbackground=INK).pack(fill="x",ipady=px(7))
        self.archive = tk.BooleanVar()
        self.filtered = tk.BooleanVar()
        opts = tk.Frame(side,bg=PAPER)
        opts.pack(fill="x",padx=px(15),pady=px(4))
        for name, var in (("显示归档",self.archive),("仅已设置",self.filtered)):
            tk.Checkbutton(opts,text=name,variable=var,command=self.populate,bg=PAPER,activebackground=PAPER,
                           font=SMALL,fg=MUTED,bd=0,cursor="hand2").pack(side="left",padx=px(3))
        self.count = label(side,"",MUTED,SMALL)
        self.count.pack(side="bottom",fill="x",padx=px(18),pady=px(10))
        sc = ttk.Scrollbar(side,orient="vertical")
        sc.pack(side="right",fill="y")
        self.tree = ttk.Treeview(side,columns=("item",),show="",selectmode="browse",yscrollcommand=sc.set)
        self.tree.column("item",width=px(250),stretch=True)
        self.tree.pack(fill="both",expand=True,padx=(px(13),0))
        self.tree.tag_configure("custom", foreground=TEAL)
        self.tree.bind("<<TreeviewSelect>>", self.pick)
        sc.configure(command=self.tree.yview)
        self.find.trace_add("write",lambda *_:self.populate())
        main = tk.Frame(root, bg=FAINT)
        main.pack(fill="both",expand=True,padx=px(25),pady=px(18))
        heading = tk.Frame(main,bg=FAINT)
        heading.pack(fill="x")
        button(heading, "使用说明", self.help, FAINT).pack(side="right")
        self.title = label(heading, "", font=TITLE)
        self.title.pack(side="left")
        self.desc = label(main, "", MUTED, SMALL)
        self.desc.pack(fill="x",pady=(px(3),px(14)))
        bar = tk.Frame(main,bg=PAPER)
        bar.pack(fill="x")
        label(bar, "GPT-6.3 Astra", font=STRONG).pack(side="left",padx=px(16),pady=px(14))
        label(bar, "按当前回合的推理强度匹配",MUTED,SMALL).pack(side="left")
        self.reset = button(bar, "恢复默认", lambda:self.batch(None))
        self.reset.pack(side="right",padx=px(6))
        self.bulk = tk.Menubutton(bar,text="批量设置  ▾",fg=TEAL,bg=PAPER,font=BODY,cursor="hand2",
                                   activebackground=MINT,activeforeground=TEAL,bd=0,padx=px(8))
        menu = tk.Menu(self.bulk,tearoff=False,font=BODY)
        for key, name in MODES_ZH.items():
            menu.add_command(label="所有档位  ·  "+name,command=lambda m=key:self.batch(m))
        self.bulk.configure(menu=menu)
        self.bulk.pack(side="right")
        table = tk.Frame(main,bg=PAPER)
        table.pack(fill="both",expand=True)
        for i,(title,width) in enumerate(zip(("推理强度","检测方式","实际使用","重连复检","压缩复检"),(130,160,178,100,100))):
            table.columnconfigure(i,weight=1,minsize=px(width))
            head = label(table,title,MUTED,SMALL,padx=px(13),pady=px(8))
            head.configure(bg="#E8EEF1",anchor="center" if i>2 else "w")
            head.grid(row=0,column=i,sticky="nsew")
        for i,effort in enumerate(EFFORTS,1):
            table.rowconfigure(i,weight=1)
            label(table,effort.capitalize() if effort!="xhigh" else "XHigh",font=STRONG if i==1 else BODY,
                  padx=px(13)).grid(row=i,column=0,sticky="ew")
            box = ttk.Combobox(table,state="readonly",font=BODY,width=11,takefocus=True)
            box.grid(row=i,column=1,sticky="ew",padx=px(10),pady=1)
            box.bind("<<ComboboxSelected>>", lambda _,e=effort:self.select_mode(e))
            active = label(table,"",TEAL,SMALL,padx=px(12))
            active.grid(row=i,column=2,sticky="ew")
            controls = []
            for j in (1,2):
                check = button(table, "", lambda e=effort,n=j:self.flip(e,n))
                check.configure(font=SMALL, width=5, padx=px(4),pady=px(3))
                check.grid(row=i,column=j+2)
                controls.append(check)
            self.widgets[effort] = (box,active,*controls)
        self.hint = label(main,"",MUTED,SMALL,justify="left")
        self.hint.pack(fill="x",pady=(px(12),0))
        self.refresh()
        self.navigate("all")
        root.protocol("WM_DELETE_WINDOW", self.close)
        root.bind("<Control-s>",lambda _:self.save())
        root.bind("<F5>",lambda _:self.refresh())

    def refresh(self):
        try:
            self.rows = history(self.home)
            self.error = ""
        except (OSError,sqlite3.Error,TypeError,ValueError,OverflowError):
            self.error = "索引不可用，请刷新或检查 CODEX_HOME"
        self.populate()

    def populate(self):
        self.tree.delete(*self.tree.get_children())
        query = self.find.get().strip().casefold()
        for key, item in self.rows.items():
            custom = key in self.data["rules"]
            if (not custom and self.filtered.get()) or (item["archived"] and not self.archive.get()):
                continue
            if query not in " ".join((item["title"], item["folder"], item["sid"])).casefold():
                continue
            title = ("● " if custom else "") + ("[归档] " if item["archived"] else "") + item["title"]
            text = shorten(title,SMALL,self.px(236)) + "\n" + item["updated"]+"   "+item["sid"][-8:]+"   "+shorten(item["folder"],SMALL,self.px(110))
            self.tree.insert("", "end",iid=key,values=(text,),tags=("custom",) if custom else ())
        if self.tree.exists(self.scope):
            self.tree.selection_set(self.scope)
        self.count.configure(text=self.error or f"共 {len(self.tree.get_children())} 个会话    ●  已单独设置")

    def pick(self, _=None):
        selected = self.tree.selection()
        if selected and selected[0]!=self.scope:
            self.navigate(selected[0])

    def navigate(self, scope):
        self.scope = scope
        if scope in PROFILES:
            self.tree.selection_remove(*self.tree.selection())
        for k,b in self.tabs.items():
            b.configure(bg=MINT if scope==k else PAPER,fg=TEAL if scope==k else INK,
                        font=STRONG if scope==k else BODY)
        self.render()

    def preview(self, effort):
        born = self.rows.get(self.scope,{}).get("born",0)
        return resolve_rule(self.data,self.scope,born,effort)

    def render(self, saved=False):
        enabled = self.data["enabled"]
        self.master.configure(text="  已开启  ●  " if enabled else "  已暂停  ○  ",
                              bg=MINT if enabled else "#FCE9CC",fg=TEAL if enabled else AMBER)
        changed = self.original != self.data
        self.status.configure(text=("有未保存的更改    ·    Ctrl + S 保存" if changed else
            ("已保存    ·    下一回合生效" if saved else "设置只保存在本机    ·    保存后从下一回合生效")),
            fg=AMBER if changed else TEAL if saved else MUTED)
        self.save_btn.configure(state="normal" if changed else "disabled",
                                disabledforeground="#F2FFFF",bg=TEAL if changed else "#557C78")
        scope = self.scope
        if scope=="all":
            title, desc = "全局默认", "所有主会话的基础规则。优先使用单独设置，其次使用新对话规则。"
        elif scope=="new":
            t = self.data["since"]
            title = "新对话"
            desc = ("适用于 "+datetime.fromtimestamp(t/1000).strftime("%Y-%m-%d %H:%M:%S")+" 起创建的会话。"
                    if t else "首次保存后生效，只影响此后新建的会话。") + " 已有对话可在左侧单独设置。"
        else:
            item = self.rows.get(scope)
            title = item["title"] if item else "已选会话"
            desc = ("仅此会话   /   "+item["sid"][-8:]+"   /   "+item["folder"]+
                    "   /   上次使用 "+item["model"]+" · "+item["effort"]) if item else "会话索引暂不可用"
        self.title.configure(text=shorten(title,TITLE,self.px(552)))
        self.desc.configure(text=shorten(desc,SMALL,self.px(660)))
        self.reset.configure(text="恢复默认" if scope=="all" else "全部继承")
        for e,(box,label_,net,compact) in self.widgets.items():
            row, source = self.preview(e)
            mode = row[0]
            box.configure(values=(("内置默认" if scope=="all" else "继承上级"),*MODES_ZH.values()))
            box.current(MODES.index(mode)+1 if source==scope else 0)
            box.selection_clear()
            kind = "本会话" if source==scope and scope not in PROFILES else SOURCES.get(source,"本会话")
            label_.configure(text=MODES_ZH[mode]+" · "+kind if enabled else "总开关已暂停",
                             fg=TEAL if enabled and mode not in ("off","monitor") else MUTED)
            for i,ctl in enumerate((net,compact),1):
                can = mode in ("audio","fingerprint","both")
                ctl.configure(state="normal" if can else "disabled",cursor="hand2" if can else "",
                    text=("✓ 开" if row[i] else "关") if can else "—",
                    bg=(MINT if row[i] else FAINT) if can else PAPER,fg=TEAL if row[i] else MUTED)
        self.hint.configure(text=("音频会消耗额度，指纹需要三条数字样本。关闭档位后，关键标记也会跳过。\n"
            "仅监测保留异常拦截。子代理仍需主智能体手动标记。检测结果不能证明后端身份。"
            if enabled else "总开关已暂停。保存后所有新回合都会跳过检测，包括关键标记和子代理。\n"
            "可以继续编辑各档规则。重新开启总开关后，已保存的规则会恢复。"))

    def change(self):
        if self.scope=="new" and self.data["rules"].get("new"):
            self.data["since"] = self.original["since"]
        self.render()
        if self.scope not in PROFILES:
            y = self.tree.yview()[0]
            self.populate()
            self.tree.yview_moveto(y)

    def select_mode(self,e):
        n = self.widgets[e][0].current()
        row = self.preview(e)[0]
        if n:
            row[0] = MODES[n-1]
        set_row(self.data,self.scope,e,row if n else None)
        self.change()

    def flip(self,e,n):
        row = self.preview(e)[0]
        row[n] = not row[n]
        set_row(self.data,self.scope,e,row)
        self.change()

    def batch(self,mode):
        for e in EFFORTS:
            set_row(self.data,self.scope,e,[mode,True,True] if mode else None)
        self.change()

    def toggle(self):
        self.data["enabled"] = not self.data["enabled"]
        self.render()

    def save(self):
        if self.original == self.data:
            return True
        try:
            final, self.last = commit(self.path,self.data,self.last,self.original)
        except (OSError,sqlite3.Error,ValueError) as ex:
            messagebox.showerror("未保存",str(ex),parent=self.root)
            return False
        self.data = final
        self.original = deepcopy(final)
        self.render(saved=True)
        return True

    def reload(self):
        if self.original!=self.data and not messagebox.askyesno("重新载入","放弃所有未保存的修改？",parent=self.root):
            return
        try:
            self.data, self.last = read_rules(self.path)
        except (OSError,ValueError) as ex:
            messagebox.showerror("读取失败",str(ex),parent=self.root)
            return
        self.original = deepcopy(self.data)
        self.refresh()
        self.render()

    def close(self):
        if self.original!=self.data:
            choice = messagebox.askyesnocancel("退出设置","保存所有范围内的修改后退出？",parent=self.root)
            if choice is None or (choice and not self.save()):
                return
        self.root.destroy()

    def help(self):
        messagebox.showinfo("检测设置",
            "先选左侧范围，再按推理强度选检测。修改继承行的复检开关，会将该行转为独立设置。批量设置会重置复检选项。\n\n"
            "关闭会跳过本档检测。仅监测不主动发探测，保留可见异常拦截。仅音频使用独立合成音频请求。"
            "仅指纹在当前回合收集三条样本并在本地评分。双检依次执行两项。\n\n"
            "总开关和档位开启时，任务开头的【关键】指定音频，【关键】【指纹】指定双检。其他模型没有自动音频或指纹，"
            "关键标记要求 6.3，子代理也需要手动标记。\n\n"
            "重连和压缩复检沿用本轮方式。关闭复检会让旧检查继续有效。无法识别推理强度时只监测。"
            "保存不会修改 Codex 模型，也不会解除已经触发的熔断。",parent=self.root)


def main():
    if os.name=="nt":
        ctypes.windll.user32.SetProcessDPIAware()
    root = tk.Tk()
    root.withdraw()
    app = Path(os.environ["LOCALAPPDATA"]) / "CodexRouteGuard" / "desktop"
    try:
        record = json.loads((app/"install.json").read_bytes())
        if record.get("version")!=VERSION or (record.get("source")=="personal")!=(EDITION=="个人版"):
            raise ValueError("请先安装相应版本的 Route Guard，再重新打开面板。")
        home = Path(record.get("index_home") or os.getenv("CODEX_HOME") or Path.home()/".codex").resolve()
        Panel(root,app,home)
    except (KeyError,TypeError,ValueError,OSError,sqlite3.Error) as ex:
        messagebox.showerror("Route Guard · 无法载入设置",str(ex),parent=root)
        root.destroy()
        return
    root.deiconify()
    root.mainloop()


if __name__=="__main__":
    main()
