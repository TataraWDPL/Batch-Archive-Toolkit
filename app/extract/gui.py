# -*- coding: utf-8 -*-
"""
app/extract/gui.py — 批量解压整理 图形界面
==========================================
由 main.pyw(工具箱) 或 launcher.bat 启动; 也可直接 python app/extract/gui.py。

功能:
  - 工作区: 解压结果与检索索引都放里面, 可在顶栏切换
  - 解压整理: 源/输出目录选择, 统一密码(可显示/隐藏), 并行线程, 进度+日志+停止
  - 压缩包列表: 扫描源目录, 逐个显示状态; 支持 校验密码 / 预览(先解到临时目录看图片)
  - 检索预览: 对已解压结果建立索引并搜索(按文件夹名/文件名), 可打开文件夹或预览图片
  - 断点续跑: 已整理完成的包自动跳过

自检: python app/extract/gui.py --selftest
"""
import argparse
import json
import os
import queue
import shutil
import sys
import threading
import traceback
import tkinter as tk
from tkinter import filedialog, messagebox, ttk

sys.dont_write_bytecode = True      # 不在程序目录里留 __pycache__

ROOT_DIR = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
if ROOT_DIR not in sys.path:
    sys.path.insert(0, ROOT_DIR)

from app.extract import core as uc                                # noqa: E402
from core import common, config                                   # noqa: E402

SETTINGS_NAME = "unpack_settings.json"
# 旧版本放在程序目录旁的配置; 首次运行会搬到用户数据目录(见 core.common.load_settings)
LEGACY_SETTINGS_FILE = os.path.join(ROOT_DIR, "工具设置.json")
WORKSPACE_CONFIG_NAME = ".工具配置.json"
WORKSPACE_SUBDIRS = config.UNPACK_SUBDIRS
PREVIEW_THUMB_LIMIT = 60


# ---------------------------------------------------------------- 配置存取
def load_settings():
    return common.load_settings(SETTINGS_NAME, legacy_path=LEGACY_SETTINGS_FILE)


def save_settings(workspace):
    common.save_settings(SETTINGS_NAME, {"workspace": workspace})


def load_ws_config(workspace):
    p = os.path.join(workspace, WORKSPACE_CONFIG_NAME)
    try:
        with open(p, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return {}


def save_ws_config(workspace, cfg):
    p = os.path.join(workspace, WORKSPACE_CONFIG_NAME)
    with open(p, "w", encoding="utf-8") as f:
        json.dump(cfg, f, ensure_ascii=False, indent=1)


def create_workspace(parent, name):
    """创建并初始化工作区, 返回工作区路径。"""
    ws = os.path.join(parent, name)
    os.makedirs(ws, exist_ok=True)
    for sub in WORKSPACE_SUBDIRS:
        os.makedirs(os.path.join(ws, sub), exist_ok=True)
    save_ws_config(ws, {"version": 1, "created_by": "批量解压整理工具"})
    return ws


# ---------------------------------------------------------------- 工作区对话框
class WorkspaceDialog(tk.Toplevel):
    """首次启动: 创建工作区文件夹(命名+位置)。"""

    def __init__(self, master, default_parent):
        super().__init__(master)
        self.result = None
        self.title("创建工作区(首次启动)")
        self.resizable(False, False)
        self.transient(master)
        self.grab_set()

        frm = ttk.Frame(self, padding=14)
        frm.pack(fill="both", expand=True)
        ttk.Label(
            frm,
            text="第一次使用, 请先创建一个「工作区」文件夹。\n"
                 "解压整理的结果和检索索引都会放在工作区里面。",
            justify="left").pack(anchor="w")

        row = ttk.Frame(frm)
        row.pack(fill="x", pady=(10, 2))
        ttk.Label(row, text="位置:").pack(side="left")
        self.parent_var = tk.StringVar(value=default_parent)
        ttk.Entry(row, textvariable=self.parent_var).pack(
            side="left", fill="x", expand=True, padx=4)
        ttk.Button(row, text="浏览…",
                   command=self._pick).pack(side="left")

        row = ttk.Frame(frm)
        row.pack(fill="x", pady=2)
        ttk.Label(row, text="名称:").pack(side="left")
        self.name_var = tk.StringVar(value="解压工作区")
        ttk.Entry(row, textvariable=self.name_var).pack(
            side="left", fill="x", expand=True, padx=4)
        ttk.Label(row, text="  (创建后自动生成 已解压整理/ 与 检索索引/ 子文件夹)").pack(side="left")

        btns = ttk.Frame(frm)
        btns.pack(fill="x", pady=(12, 0))
        ttk.Button(btns, text="创建并进入",
                   command=self._ok).pack(side="right")
        ttk.Button(btns, text="取消",
                   command=self.destroy).pack(side="right", padx=4)

        self.bind("<Return>", lambda e: self._ok())
        self._center(master)

    def _center(self, master):
        self.update_idletasks()
        x = master.winfo_rootx() + (master.winfo_width() - self.winfo_width()) // 2
        y = master.winfo_rooty() + (master.winfo_height() - self.winfo_height()) // 2
        self.geometry(f"+{max(0, x)}+{max(0, y)}")

    def _pick(self):
        d = filedialog.askdirectory(title="选择工作区所在位置")
        if d:
            self.parent_var.set(d)

    def _ok(self):
        parent = self.parent_var.get().strip()
        name = self.name_var.get().strip()
        if not os.path.isdir(parent):
            messagebox.showerror("错误", f"位置目录不存在:\n{parent}", parent=self)
            return
        if not name:
            messagebox.showwarning("提示", "请填写工作区名称", parent=self)
            return
        try:
            ws = create_workspace(parent, name)
        except OSError as e:
            messagebox.showerror("错误", f"创建工作区失败:\n{e}", parent=self)
            return
        self.result = ws
        self.destroy()


# ---------------------------------------------------------------- 预览窗口
class PreviewWindow(tk.Toplevel):
    """图片预览: 缩略图网格 + 文件清单, 点击缩略图看大图。"""

    def __init__(self, master, folder, title="预览", cleanup_dir=None):
        super().__init__(master)
        self.folder = folder
        self.cleanup_dir = cleanup_dir
        self.thumbs = []          # 保持 PhotoImage 引用
        self.title(title)
        self.geometry("860x620")
        self.minsize(640, 420)

        top = ttk.Frame(self, padding=8)
        top.pack(fill="x")
        ttk.Label(top, text="目录: " + folder, anchor="w").pack(side="left", fill="x", expand=True)
        ttk.Button(top, text="在资源管理器中打开",
                   command=lambda: os.startfile(folder)).pack(side="right")

        paned = ttk.Panedwindow(self, orient="horizontal")
        paned.pack(fill="both", expand=True, padx=8, pady=(0, 8))

        # 左: 文件清单
        left = ttk.Frame(paned)
        ttk.Label(left, text="文件清单").pack(anchor="w")
        tree = ttk.Treeview(left, columns=("size", "kind"), show="tree", height=12)
        tree.heading("#0", text="文件")
        tree.heading("size", text="大小")
        tree.heading("kind", text="类型")
        tree.column("size", width=90, anchor="e")
        tree.column("kind", width=60, anchor="center")
        tree.pack(fill="both", expand=True)
        paned.add(left, weight=1)

        # 右: 缩略图
        right = ttk.Frame(paned)
        ttk.Label(right, text=f"缩略图(最多显示 {PREVIEW_THUMB_LIMIT} 张, 点击看大图)").pack(anchor="w")
        canvas = tk.Canvas(right, highlightthickness=0)
        vsb = ttk.Scrollbar(right, orient="vertical", command=canvas.yview)
        canvas.configure(yscrollcommand=vsb.set)
        canvas.pack(side="left", fill="both", expand=True)
        vsb.pack(side="right", fill="y")
        grid = ttk.Frame(canvas)
        canvas.create_window((0, 0), window=grid, anchor="nw")
        grid.bind("<Configure>",
                  lambda e: canvas.configure(scrollregion=canvas.bbox("all")))
        paned.add(right, weight=2)

        # 填充
        self.images = []
        self._populate(tree, grid)

        if cleanup_dir:
            self.protocol("WM_DELETE_WINDOW", self._on_close)

    def _populate(self, tree, grid):
        files = []
        for dirpath, _dirs, filenames in os.walk(self.folder):
            for fn in sorted(filenames):
                fp = os.path.join(dirpath, fn)
                try:
                    size = os.path.getsize(fp)
                except OSError:
                    size = 0
                rel = os.path.relpath(fp, self.folder)
                kind = uc._classify(fn)
                files.append((rel, size, kind, fp))
        files.sort(key=lambda x: x[0].lower())

        # 文件清单树
        for rel, size, kind, _fp in files:
            tree.insert("", "end", text=rel,
                        values=(f"{size/1024:.0f} KB", kind))

        # 缩略图
        imgs = [f for f in files if f[2] == "image"][:PREVIEW_THUMB_LIMIT]
        if not imgs:
            ttk.Label(grid, text="(没有可预览的图片)").grid(row=0, column=0, padx=10, pady=10)
            return
        try:
            from PIL import Image, ImageTk
        except ImportError:
            ttk.Label(grid, text="需要安装 Pillow 才能预览图片: pip install Pillow"
                      ).grid(row=0, column=0, padx=10, pady=10)
            return
        cols = 4
        for i, (_rel, size, _kind, fp) in enumerate(imgs):
            try:
                im = Image.open(fp)
                im.thumbnail((180, 180))
                photo = ImageTk.PhotoImage(im)
                self.thumbs.append(photo)
            except Exception:
                continue
            r, c = divmod(i, cols)
            lbl = ttk.Label(grid, image=photo)
            lbl.grid(row=r, column=c, padx=4, pady=4)
            lbl.bind("<Button-1>", lambda _e, p=fp: self._show_full(p))

    def _show_full(self, path):
        try:
            from PIL import Image, ImageTk
            im = Image.open(path)
            im.thumbnail((1000, 800))
            photo = ImageTk.PhotoImage(im)
        except Exception as e:
            messagebox.showerror("预览失败", str(e))
            return
        win = tk.Toplevel(self)
        win.title(os.path.basename(path))
        lbl = tk.Label(win, image=photo)
        lbl.image = photo
        lbl.pack()

    def _on_close(self):
        d = self.cleanup_dir
        self.destroy()
        if d:
            threading.Thread(target=lambda: shutil.rmtree(d, ignore_errors=True),
                             daemon=True).start()


# ---------------------------------------------------------------- 主窗口
class UnpackerApp:
    def __init__(self, root, selftest=False):
        self.root = root
        self.selftest = selftest
        self.log_q = queue.Queue()
        self.stop_evt = threading.Event()
        self.worker = None
        self.total = 0
        self.workspace = None
        self.archives = []          # 扫描到的压缩包路径
        self.index = None

        root.title("批量解压整理")
        root.geometry("880x640")
        root.minsize(760, 560)

        self._ensure_workspace()
        self._build_ui()
        self._load_ws_state()
        self.root.after(150, self.search)      # 启动即把索引里的条目列出来, 不用先输关键词
        self.root.after(100, self._drain_log)
        self._log(f"工作区: {self.workspace}")

    # ---------- 工作区 ----------
    def _ensure_workspace(self):
        if self.selftest:
            # 自检模式: 不弹窗, 用临时工作区(与核心同一套建目录方式, 避开 0o700 目录)
            import tempfile
            self.workspace = uc._make_work_dir(tempfile.gettempdir(), "unpack_ws_selftest_")
            for sub in WORKSPACE_SUBDIRS:
                os.makedirs(os.path.join(self.workspace, sub), exist_ok=True)
            return
        settings = load_settings()
        ws = settings.get("workspace")
        if ws and os.path.isdir(ws):
            self.workspace = ws
            return
        # 首次启动: 弹窗创建
        default_parent = config.DATA_DIR
        if not os.path.isdir(default_parent):
            default_parent = os.path.expanduser("~")
        dlg = WorkspaceDialog(self.root, default_parent)
        self.root.wait_window(dlg)
        if dlg.result:
            self.workspace = dlg.result
            save_settings(self.workspace)
        else:
            # 用户取消 -> 用默认工作区(工作区/解压工作区)
            self.workspace = config.UNPACK_WORKSPACE
            os.makedirs(self.workspace, exist_ok=True)
            for sub in WORKSPACE_SUBDIRS:
                os.makedirs(os.path.join(self.workspace, sub), exist_ok=True)
            save_settings(self.workspace)
            self._log("未选择工作区, 已使用默认: " + self.workspace)

    def _switch_workspace(self):
        d = filedialog.askdirectory(title="选择工作区文件夹(包含 已解压整理/ 检索索引/)")
        if not d:
            return
        for sub in WORKSPACE_SUBDIRS:
            os.makedirs(os.path.join(d, sub), exist_ok=True)
        self.workspace = d
        save_settings(d)
        cfg = load_ws_config(d)
        if not cfg:
            save_ws_config(d, {"version": 1})
        self._load_ws_state()
        self._log(f"已切换工作区: {d}")

    def _default_out(self):
        return os.path.join(self.workspace, "已解压整理")

    def _load_ws_state(self):
        cfg = load_ws_config(self.workspace)
        # 路径失效时不报错也不崩: 清空源目录, 输出回到工作区默认目录
        source = cfg.get("source", "")
        output = cfg.get("output", self._default_out())
        if source and not os.path.isdir(source):
            source = ""
        if output and not os.path.isdir(os.path.dirname(output)):
            output = self._default_out()
        self.src_var.set(source)
        self.out_var.set(output)
        self.workers_var.set(cfg.get("workers", 4))
        self.ws_var.set(self.workspace)

    def _save_ws_state(self):
        save_ws_config(self.workspace, {
            "version": 1,
            "source": self.src_var.get().strip(),
            "output": self.out_var.get().strip(),
            "workers": self.workers_var.get(),
        })

    # ---------- 界面 ----------
    def _build_ui(self):
        pad = {"padx": 8, "pady": 4}

        # 顶部工作区栏
        bar = ttk.Frame(self.root, padding=(10, 6))
        bar.pack(fill="x")
        ttk.Label(bar, text="工作区:").pack(side="left")
        self.ws_var = tk.StringVar()
        ttk.Label(bar, textvariable=self.ws_var, foreground="#0a6").pack(
            side="left", fill="x", expand=True, padx=6)
        ttk.Button(bar, text="切换工作区…", command=self._switch_workspace).pack(side="right")

        self.notebook = ttk.Notebook(self.root)
        self.notebook.pack(fill="both", expand=True, padx=8, pady=4)

        self._build_unpack_tab()
        self._build_search_tab()

    def _build_unpack_tab(self):
        tab = ttk.Frame(self.notebook, padding=8)
        self.notebook.add(tab, text="① 解压整理")
        pad = {"padx": 4, "pady": 3}

        row = ttk.Frame(tab)
        row.pack(fill="x", **pad)
        ttk.Label(row, text="源目录:", width=8).pack(side="left")
        self.src_var = tk.StringVar()
        ttk.Entry(row, textvariable=self.src_var).pack(side="left", fill="x", expand=True)
        ttk.Button(row, text="浏览…", command=self._pick_src).pack(side="left", padx=4)
        ttk.Button(row, text="扫描", command=self.scan).pack(side="left")

        row = ttk.Frame(tab)
        row.pack(fill="x", **pad)
        ttk.Label(row, text="输出目录:", width=8).pack(side="left")
        self.out_var = tk.StringVar()
        ttk.Entry(row, textvariable=self.out_var).pack(side="left", fill="x", expand=True)
        ttk.Button(row, text="浏览…", command=self._pick_out).pack(side="left", padx=4)
        ttk.Button(row, text="打开", command=self._open_out).pack(side="left")

        row = ttk.Frame(tab)
        row.pack(fill="x", **pad)
        ttk.Label(row, text="统一密码:", width=8).pack(side="left")
        self.pwd_var = tk.StringVar(value="")
        self.pwd_entry = ttk.Entry(row, textvariable=self.pwd_var, show="•")
        self.pwd_entry.pack(side="left", fill="x", expand=True)
        self.show_pwd = tk.BooleanVar(value=False)
        ttk.Checkbutton(row, text="显示", variable=self.show_pwd,
                        command=self._toggle_pwd).pack(side="left", padx=4)
        ttk.Label(row, text="(留空=无密码)").pack(side="left")
        ttk.Button(row, text="校验密码", command=self.check_pwd).pack(side="left", padx=4)
        ttk.Button(row, text="预览选中包", command=self.preview_archive).pack(side="left", padx=4)

        row = ttk.Frame(tab)
        row.pack(fill="x", **pad)
        ttk.Label(row, text="并行线程:", width=8).pack(side="left")
        self.workers_var = tk.IntVar(value=4)
        ttk.Spinbox(row, from_=1, to=8, textvariable=self.workers_var, width=5).pack(side="left")
        ttk.Label(row, text="  自动检测: 7z/zip/rar/tar/gz/bz2/xz/zst  (rar 自动用本机 WinRAR 的 UnRAR)").pack(side="left")

        row = ttk.Frame(tab)
        row.pack(fill="x", **pad)
        self.start_btn = ttk.Button(row, text="开始解压整理", command=self.start)
        self.start_btn.pack(side="left")
        self.stop_btn = ttk.Button(row, text="停止", command=self.stop, state="disabled")
        self.stop_btn.pack(side="left", padx=4)
        self.status_var = tk.StringVar(value="就绪")
        ttk.Label(row, textvariable=self.status_var).pack(side="right")

        self.progress = ttk.Progressbar(tab, mode="determinate")
        self.progress.pack(fill="x", **pad)

        # 压缩包列表
        ttk.Label(tab, text="压缩包列表(选中后可用 校验密码 / 预览选中包):").pack(anchor="w", **pad)
        list_frm = ttk.Frame(tab)
        list_frm.pack(fill="both", expand=True, **pad)
        self.list_tree = ttk.Treeview(
            list_frm, columns=("status",), show="tree", height=7)
        self.list_tree.heading("#0", text="压缩包")
        self.list_tree.heading("status", text="状态")
        self.list_tree.column("status", width=110, anchor="center")
        self.list_tree.pack(side="left", fill="both", expand=True)
        sb = ttk.Scrollbar(list_frm, command=self.list_tree.yview)
        sb.pack(side="right", fill="y")
        self.list_tree.configure(yscrollcommand=sb.set)

        # 日志
        ttk.Label(tab, text="日志:").pack(anchor="w", **pad)
        self.log = tk.Text(tab, height=8, state="disabled", wrap="word",
                           font=("Consolas", 9))
        self.log.pack(fill="both", expand=True, **pad)

    def _build_search_tab(self):
        tab = ttk.Frame(self.notebook, padding=8)
        self.notebook.add(tab, text="② 检索与预览")
        pad = {"padx": 4, "pady": 3}

        row = ttk.Frame(tab)
        row.pack(fill="x", **pad)
        ttk.Label(row, text="关键词:").pack(side="left")
        self.query_var = tk.StringVar()
        ttk.Entry(row, textvariable=self.query_var).pack(side="left", fill="x", expand=True, padx=4)
        self.query_var.trace_add("write", lambda *a: self.search())
        ttk.Button(row, text="重建索引", command=self.rebuild_index).pack(side="left", padx=4)

        self.index_info = tk.StringVar(value="索引: 未生成")
        ttk.Label(tab, textvariable=self.index_info).pack(anchor="w", **pad)

        self.result_tree = ttk.Treeview(
            tab, columns=("images", "videos", "files", "size"), show="tree", height=14)
        self.result_tree.heading("#0", text="文件夹 / 文件")
        self.result_tree.heading("images", text="图片")
        self.result_tree.heading("videos", text="视频")
        self.result_tree.heading("files", text="文件")
        self.result_tree.heading("size", text="大小")
        self.result_tree.column("images", width=60, anchor="center")
        self.result_tree.column("videos", width=60, anchor="center")
        self.result_tree.column("files", width=60, anchor="center")
        self.result_tree.column("size", width=90, anchor="e")
        self.result_tree.pack(fill="both", expand=True, **pad)

        row = ttk.Frame(tab)
        row.pack(fill="x", **pad)
        ttk.Button(row, text="打开文件夹", command=self.open_result).pack(side="left")
        ttk.Button(row, text="预览图片", command=self.preview_result).pack(side="left", padx=4)
        ttk.Label(row, text="检索范围: 文件夹名 + 文件名; 空格分隔多个关键词(全部命中)。"
                            "索引数据保存在 工作区/检索索引/").pack(side="right")

        ttk.Label(tab, text="提示: 先到「① 解压整理」页解压, 完成后自动生成索引;"
                            "也可点「重建索引」手动刷新。").pack(anchor="w", **pad)

    # ---------- 解压页行为 ----------
    def _pick_src(self):
        d = filedialog.askdirectory(title="选择压缩包所在目录")
        if d:
            self.src_var.set(d)

    def _pick_out(self):
        d = filedialog.askdirectory(title="选择输出目录")
        if d:
            self.out_var.set(d)

    def _open_out(self):
        d = self.out_var.get()
        if os.path.isdir(d):
            os.startfile(d)
        else:
            messagebox.showwarning("提示", f"输出目录还不存在: {d}")

    def _toggle_pwd(self):
        self.pwd_entry.configure(show="" if self.show_pwd.get() else "•")

    def _log(self, msg):
        self.log.configure(state="normal")
        self.log.insert("end", msg + "\n")
        self.log.see("end")
        self.log.configure(state="disabled")

    def scan(self):
        src = self.src_var.get().strip()
        if not os.path.isdir(src):
            messagebox.showwarning("提示", f"源目录不存在:\n{src}")
            return
        self.archives = [a for a in uc._walk_files(src)
                         if uc.detect_or_fallback(a) is not None]
        self.archives.sort()
        self.list_tree.delete(*self.list_tree.get_children())
        for a in self.archives:
            self.list_tree.insert("", "end", text=os.path.basename(a),
                                  values=("未处理",))
        self._log(f"扫描到 {len(self.archives)} 个压缩包: {src}")

    def _selected_archive(self):
        sel = self.list_tree.selection()
        if not sel:
            messagebox.showwarning("提示", "请先在列表中选中一个压缩包")
            return None
        iid = sel[0]
        base = self.list_tree.item(iid, "text")
        for a in self.archives:
            if os.path.basename(a) == base:
                return a
        return None

    def _set_list_status(self, base, status):
        for iid in self.list_tree.get_children():
            if self.list_tree.item(iid, "text") == base:
                self.list_tree.item(iid, values=(status,))
                return

    def check_pwd(self):
        a = self._selected_archive()
        if not a:
            return
        pwd = self.pwd_var.get()
        self._set_list_status(os.path.basename(a), "校验中…")
        threading.Thread(target=self._do_check, args=(a, pwd), daemon=True).start()

    def _do_check(self, a, pwd):
        err = uc.check_password(a, pwd or None)
        base = os.path.basename(a)
        if err is None:
            self.log_q.put(("list_status", (base, "密码正确")))
            self.log_q.put(("line", f"[校验] {base}: 密码正确 ✓"))
        else:
            self.log_q.put(("list_status", (base, "密码错误")))
            self.log_q.put(("line", f"[校验] {base}: {err}"))

    def preview_archive(self):
        a = self._selected_archive()
        if not a:
            return
        pwd = self.pwd_var.get()
        base = os.path.basename(a)
        self._set_list_status(base, "预览中…")      # 主线程, 安全
        self.status_var.set(f"正在解压 {base} 到临时目录预览…")
        threading.Thread(target=self._do_preview, args=(a, pwd), daemon=True).start()

    def _do_preview(self, a, pwd):
        folder, err, cleanup = uc.preview_extract(a, pwd or None)
        base = os.path.basename(a)
        if err:
            self.log_q.put(("list_status", (base, "预览失败")))
            self.log_q.put(("line", f"[预览] {base}: {err}"))
            self.log_q.put(("status", "预览失败"))
            return
        self.log_q.put(("list_status", (base, "预览完成")))
        self.log_q.put(("line", f"[预览] {base} 解压完成, 打开预览窗口"))
        self.log_q.put(("preview", (folder, base, cleanup)))

    def start(self):
        src = self.src_var.get().strip()
        out = self.out_var.get().strip()
        pwd = self.pwd_var.get()
        workers = max(1, min(8, self.workers_var.get()))
        if not os.path.isdir(src):
            messagebox.showwarning("提示", f"源目录不存在:\n{src}")
            return
        os.makedirs(out, exist_ok=True)
        self.stop_evt.clear()
        self.start_btn.configure(state="disabled")
        self.stop_btn.configure(state="normal")
        self.progress.configure(maximum=max(len(self.archives), 1), value=0)
        self._save_ws_state()
        self.log_q.put(("line", f"开始处理: {src} -> {out}  (并行 {workers})"))
        self.worker = threading.Thread(target=self._run, daemon=True,
                                       args=(src, out, pwd or None, workers))
        self.worker.start()

    def stop(self):
        self.stop_evt.set()
        self.log_q.put(("line", "[停止中] 正在等待当前任务收尾…"))

    def _run(self, src, out, pwd, workers):
        try:
            ok, skipped, failed = uc.process_all(
                src, out, password=pwd, workers=workers,
                progress=self._on_progress,
                should_stop=lambda: self.stop_evt.is_set())
            # 注意: 这里不碰 Tk 变量。_save_ws_state 由主线程在 done 分支里调用。
            # 自动重建检索索引
            try:
                idx_path = uc.save_index(out)
                self.log_q.put(("line", f"[索引] 已重建: {idx_path}"))
            except Exception as e:
                self.log_q.put(("line", f"[索引] 重建失败: {e}"))
            msg = f"处理完成: 成功 {ok}  跳过 {skipped}  失败 {len(failed)}"
            if failed:
                msg += "\n失败列表:\n" + "\n".join(f"  {b}: {e}" for b, e in failed)
            self.log_q.put(("done", msg))
        except Exception:
            self.log_q.put(("fatal", "发生错误:\n" + traceback.format_exc()))

    def _on_progress(self, done, total, message):
        self.total = total
        # 线程安全: 这里只计算, 所有 tkinter 更新都在主线程 drain 里做
        st = None
        if "] " in message:
            base = message.split("] ", 1)[1].split(" -> ")[0]
            if message.startswith("[完成]"):
                st = (base, "完成")
            elif message.startswith("[失败]"):
                st = (base, "失败")
            elif message.startswith("[跳过]"):
                st = (base, "跳过")
        self.log_q.put(("progress", (done, total, message, st)))
        self.log_q.put(("line", f"[{done}/{total}] {message}"))

    # ---------- 检索页行为 ----------
    def rebuild_index(self):
        out = self.out_var.get().strip() or self._default_out()
        self.index_info.set("索引: 正在重建…")
        threading.Thread(target=self._do_rebuild, args=(out,), daemon=True).start()

    def _do_rebuild(self, out):
        try:
            path = uc.save_index(out)
            self.index = uc.load_index(out)
            n = len(self.index["entries"]) if self.index else 0
            self.log_q.put(("line", f"[索引] 完成: {n} 个文件夹 -> {path}"))
            self.log_q.put(("index_info", f"索引: {n} 个文件夹, 生成于 {self.index['built_at']}"))
            self.log_q.put(("refresh_index", None))
        except Exception as e:
            self.log_q.put(("index_info", f"索引: 重建失败({e})"))

    def search(self):
        """关键词变化即触发; 关键词为空时列出索引里的全部文件夹。"""
        self._show_index(self.query_var.get().strip())

    def _index_root(self):
        return self.out_var.get().strip() or self._default_out()

    def _show_index(self, query=""):
        if self.index is None:
            self.index = uc.load_index(self._index_root())
        self.result_tree.delete(*self.result_tree.get_children())
        if not self.index:
            # 索引文件还没生成时, 至少告诉用户输出目录里有多少个结果文件夹
            out_root = self._index_root()
            n = 0
            if os.path.isdir(out_root):
                try:
                    n = sum(1 for e in os.scandir(out_root)
                            if e.is_dir() and not e.name.startswith(("_", "."))
                            and not e.name.endswith(".part")
                            and e.name != uc.INDEX_DIR_NAME)
                except OSError:
                    n = 0
            if n:
                self.index_info.set(
                    f"索引: 未生成 —— 输出目录里已有 {n} 个结果文件夹, 点「重建索引」生成")
            else:
                self.index_info.set(
                    "索引: 未生成 —— 解压完成后会自动生成, 也可点「重建索引」")
            return
        entries = self.index.get("entries", [])
        hits = uc.search_index(self.index, query) if query else entries
        for e in hits:
            self.result_tree.insert(
                "", "end", text=e["folder"],
                values=(e["images"], e["videos"], e["files"],
                        f"{e['size']/1024/1024:.1f} MB"))
        stamp = self.index.get("built_at") or "未知时间"
        if query:
            self.index_info.set(f"索引: {len(entries)} 个文件夹, 匹配 {len(hits)} 个"
                                f"  (关键词: {query})  · 生成于 {stamp}")
        else:
            self.index_info.set(f"索引: {len(entries)} 个文件夹"
                                f"  (全部显示, 输入关键词可筛选)  · 生成于 {stamp}")

    def _selected_result(self):
        sel = self.result_tree.selection()
        if not sel:
            messagebox.showwarning("提示", "请先在结果中选中一项")
            return None
        folder = self.result_tree.item(sel[0], "text")
        out = self.out_var.get().strip() or self._default_out()
        return os.path.join(out, folder)

    def open_result(self):
        p = self._selected_result()
        if p and os.path.isdir(p):
            os.startfile(p)

    def preview_result(self):
        p = self._selected_result()
        if p and os.path.isdir(p):
            PreviewWindow(self.root, p, title="预览 - " + os.path.basename(p))

    # ---------- 消息泵 ----------
    def _drain_log(self):
        try:
            while True:
                kind, msg = self.log_q.get_nowait()
                if kind == "progress":
                    done, total, message, st = msg
                    self.total = total
                    self.progress.configure(maximum=max(total, 1))
                    self.progress["value"] = done
                    self.status_var.set(f"{done}/{total}  {message}")
                    if st:
                        self._set_list_status(*st)
                elif kind == "list_status":
                    self._set_list_status(*msg)
                elif kind == "line":
                    self._log(msg)
                elif kind == "status":
                    self.status_var.set(msg)
                elif kind == "index_info":
                    self.index_info.set(msg)
                elif kind == "refresh_index":
                    self._show_index(self.query_var.get().strip())
                elif kind == "preview":
                    folder, base, cleanup = msg
                    PreviewWindow(self.root, folder, title="预览 - " + base,
                                  cleanup_dir=cleanup)
                elif kind == "done":
                    self._log(msg)
                    self._save_ws_state()      # Tk 变量只允许在主线程读写
                    self.start_btn.configure(state="normal")
                    self.stop_btn.configure(state="disabled")
                    self.stop_evt.clear()
                    self.status_var.set("完成")
                    messagebox.showinfo("完成", msg)
                elif kind == "fatal":
                    self._log(msg)
                    self.start_btn.configure(state="normal")
                    self.stop_btn.configure(state="disabled")
                    messagebox.showerror("错误", msg)
        except queue.Empty:
            pass
        self.root.after(100, self._drain_log)


def main():
    parser = argparse.ArgumentParser(add_help=False)
    parser.add_argument("--selftest", action="store_true")
    args, _ = parser.parse_known_args()

    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass

    root = tk.Tk()
    app = UnpackerApp(root, selftest=args.selftest)
    if args.selftest:
        root.after(800, root.destroy)
    root.mainloop()
    if args.selftest:
        print("GUI selftest OK")
        sys.exit(0)


if __name__ == "__main__":
    main()
