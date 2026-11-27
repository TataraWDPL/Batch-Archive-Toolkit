# -*- coding: utf-8 -*-
"""
app/compress/gui.py — 批量压缩整理 图形界面
===========================================
由 main.pyw(工具箱) 或 launcher.bat 启动; 也可直接 python app/compress/gui.py。

把选中的文件夹打包成"同名递归嵌套"的 RAR:
    默认 3 层; 第1层(最内层)不加密, 第2层~最外层用统一密码加密。
    结构: F.rar -> F/ -> F.rar -> F/ -> F.rar -> F/内容
依赖: WinRAR 的 Rar.exe(自动探测)。
"""
import argparse
import os
import queue
import sys
import threading
import traceback
import tkinter as tk
from tkinter import filedialog, messagebox, ttk

sys.dont_write_bytecode = True      # 不在程序目录里留 __pycache__

ROOT_DIR = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
if ROOT_DIR not in sys.path:
    sys.path.insert(0, ROOT_DIR)

from app.compress import core as pc                               # noqa: E402
from core import common, config                                   # noqa: E402

SETTINGS_NAME = "pack_settings.json"
WORKSPACE_NAME = "压缩工作区"
OUTPUT_SUBDIR = config.PACK_OUTPUT_SUBDIR

LAUNCH_HINT = ("打包结构(默认3层): F.rar → F/ → F.rar → F/ → F.rar → F/内容\n"
               "密码规则: 第1层(最内层)和第2层(次外层)用统一密码; 最外层不用密码。\n"
               "选择模式: 批量 = 打包所选文件夹下的所有直接子文件夹; 单个 = 只打包所选文件夹。")


class PackerApp:
    def __init__(self, root):
        self.root = root
        self.log_q = queue.Queue()
        self.stop_evt = threading.Event()
        self.worker = None
        self.folders = []

        # 工作区(放产物): 默认 工作区/压缩工作区; 配置存用户数据目录, PACK_WORKSPACE 只作临时覆盖。
        override = os.environ.get("PACK_WORKSPACE")
        settings = common.load_settings(SETTINGS_NAME)
        workspace = override or settings.get("workspace")
        if workspace and not os.path.isdir(workspace) and \
                not os.path.isdir(os.path.dirname(workspace)):
            workspace = None        # 记着的路径已经不存在(比如项目搬过家) -> 用默认位置
        if not workspace or not os.path.isabs(workspace):
            workspace = config.PACK_WORKSPACE
        self.workspace = os.path.normpath(workspace)
        try:
            os.makedirs(os.path.join(self.workspace, OUTPUT_SUBDIR), exist_ok=True)
        except OSError:
            # 程序目录不可写时退到文档目录
            self.workspace = os.path.join(common.documents_dir(), WORKSPACE_NAME)
            os.makedirs(os.path.join(self.workspace, OUTPUT_SUBDIR), exist_ok=True)
        if not override:
            common.save_settings(SETTINGS_NAME, {"workspace": self.workspace})

        root.title("批量压缩整理")
        root.geometry("800x660")
        root.minsize(700, 580)

        pad = {"padx": 6, "pady": 3}

        # 顶部工作区栏
        bar = ttk.Frame(root, padding=(10, 6))
        bar.pack(fill="x")
        ttk.Label(bar, text="工作区:").pack(side="left")
        self.ws_var = tk.StringVar(value=self.workspace)
        ttk.Label(bar, textvariable=self.ws_var, foreground="#0a6").pack(
            side="left", fill="x", expand=True, padx=6)
        ttk.Button(bar, text="打开", command=self._open_ws).pack(side="right")

        frm = ttk.Frame(root, padding=10)
        frm.pack(fill="both", expand=True)

        # ---- 待打包文件夹 ----
        row = ttk.Frame(frm)
        row.pack(fill="x", **pad)
        ttk.Label(row, text="选择模式:").pack(side="left")
        self.mode_var = tk.StringVar(value="批量")
        ttk.Radiobutton(row, text="批量(打包子文件夹们)", variable=self.mode_var,
                        value="批量").pack(side="left")
        ttk.Radiobutton(row, text="单个(只打包这一个)", variable=self.mode_var,
                        value="单个").pack(side="left", padx=8)
        ttk.Button(row, text="选择文件夹…", command=self._add_folder).pack(side="left", padx=10)
        ttk.Button(row, text="移除选中", command=self._remove_folder).pack(side="left", padx=2)
        ttk.Button(row, text="清空", command=self._clear_folders).pack(side="left", padx=2)
        self.cnt_var = tk.StringVar(value="共 0 个")
        ttk.Label(row, textvariable=self.cnt_var).pack(side="right")

        self.folder_list = tk.Listbox(frm, height=5)
        self.folder_list.pack(fill="x", **pad)

        # ---- 输出目录 ----
        row = ttk.Frame(frm)
        row.pack(fill="x", **pad)
        ttk.Label(row, text="输出目录:").pack(side="left")
        self.out_var = tk.StringVar(
            value=os.path.join(self.workspace, OUTPUT_SUBDIR))
        ttk.Entry(row, textvariable=self.out_var).pack(side="left", fill="x", expand=True)
        ttk.Button(row, text="浏览…", command=self._pick_out).pack(side="left", padx=4)
        ttk.Button(row, text="打开", command=self._open_out).pack(side="left")

        # ---- 层数与密码 ----
        row = ttk.Frame(frm)
        row.pack(fill="x", **pad)
        ttk.Label(row, text="层数:").pack(side="left")
        self.layers_var = tk.IntVar(value=3)
        ttk.Spinbox(row, from_=1, to=6, textvariable=self.layers_var, width=4).pack(side="left")
        ttk.Label(row, text="  统一密码:").pack(side="left")
        self.pwd_var = tk.StringVar(value="")
        self.pwd_entry = ttk.Entry(row, textvariable=self.pwd_var, show="•")
        self.pwd_entry.pack(side="left", fill="x", expand=True, padx=4)
        self.show_pwd = tk.BooleanVar(value=False)
        ttk.Checkbutton(row, text="显示", variable=self.show_pwd,
                        command=self._toggle_pwd).pack(side="left")
        ttk.Label(row, text="(最外层不用密码)").pack(side="left", padx=4)

        # ---- 选项 ----
        opt = ttk.LabelFrame(frm, text="RAR 选项", padding=6)
        opt.pack(fill="x", **pad)
        row = ttk.Frame(opt)
        row.pack(fill="x")
        ttk.Label(row, text="压缩等级:").pack(side="left")
        self.level_var = tk.StringVar(value="3")
        ttk.Combobox(row, textvariable=self.level_var, width=4, state="readonly",
                     values=["0", "1", "2", "3", "4", "5"]).pack(side="left", padx=(0, 14))
        self.enc_names = tk.BooleanVar(value=True)
        ttk.Checkbutton(row, text="加密文件名(更隐私,-hp)", variable=self.enc_names).pack(side="left", padx=4)
        self.solid = tk.BooleanVar(value=False)
        ttk.Checkbutton(row, text="固实压缩", variable=self.solid).pack(side="left", padx=4)
        self.recovery = tk.BooleanVar(value=False)
        ttk.Checkbutton(row, text="恢复记录", variable=self.recovery).pack(side="left", padx=4)
        ttk.Label(row, text="分卷:").pack(side="left", padx=(14, 2))
        self.split_var = tk.StringVar(value="无")
        ttk.Combobox(row, textvariable=self.split_var, width=6, state="readonly",
                     values=["无", "10M", "50M", "100M", "500M", "1G"]).pack(side="left")
        row = ttk.Frame(opt)
        row.pack(fill="x", pady=(4, 0))
        ttk.Label(row, text="重名处理:").pack(side="left")
        self.overwrite_var = tk.StringVar(value="自动改名")
        ttk.Combobox(row, textvariable=self.overwrite_var, width=10, state="readonly",
                     values=["自动改名", "覆盖", "跳过"]).pack(side="left", padx=(0, 14))
        self.del_src = tk.BooleanVar(value=False)
        tk.Checkbutton(row, text="打包成功后删除源文件夹(危险!)",
                       variable=self.del_src, foreground="#c00").pack(side="left", padx=4)

        # ---- 操作 ----
        row = ttk.Frame(frm)
        row.pack(fill="x", **pad)
        self.start_btn = ttk.Button(row, text="开始打包", command=self.start)
        self.start_btn.pack(side="left")
        self.stop_btn = ttk.Button(row, text="停止", command=self.stop, state="disabled")
        self.stop_btn.pack(side="left", padx=4)
        self.status_var = tk.StringVar(value="就绪")
        ttk.Label(row, textvariable=self.status_var).pack(side="right")

        self.progress = ttk.Progressbar(frm, mode="determinate")
        self.progress.pack(fill="x", **pad)

        ttk.Label(frm, text=LAUNCH_HINT, foreground="#666",
                  justify="left").pack(anchor="w", **pad)

        ttk.Label(frm, text="日志:").pack(anchor="w", **pad)
        self.log = tk.Text(frm, height=9, state="disabled", wrap="word",
                           font=("Consolas", 9))
        self.log.pack(fill="both", expand=True, **pad)

        self._log("就绪。工作区产物目录已就绪, 选择文件夹后填密码即可开始。")
        self._log("注意: 打包产物为 RAR 格式, 需本机安装 WinRAR 才能生成。")
        self.root.after(100, self._drain_log)

    # ---------- 行为 ----------
    def _add_folder(self):
        """按模式选择: 批量=读取选中文件夹的所有直接子文件夹; 单个=只加选中文件夹。"""
        d = filedialog.askdirectory(title="选择文件夹")
        if not d:
            return
        if self.mode_var.get() == "批量":
            try:
                subs = sorted((e.path for e in os.scandir(d)
                               if e.is_dir(follow_symlinks=False)))
            except OSError as exc:
                messagebox.showerror("错误", f"无法读取文件夹: {exc}")
                return
            if not subs:
                messagebox.showwarning(
                    "提示", f"「{os.path.basename(os.path.normpath(d))}」下没有直接子文件夹, 无法批量打包")
                return
            added = 0
            for p in subs:
                p = os.path.normpath(p)
                if p not in self.folders:
                    self.folders.append(p)
                    added += 1
            self._refresh_list()
            self._log(f"[批量] 已添加 {added} 个子文件夹: {d}")
        else:
            d = os.path.normpath(d)
            if d not in self.folders:
                self.folders.append(d)
            self._refresh_list()
            self._log(f"[单个] 已添加: {d}")

    def _open_ws(self):
        if os.path.isdir(self.workspace):
            os.startfile(self.workspace)

    def _remove_folder(self):
        sel = self.folder_list.curselection()
        for i in reversed(sel):
            self.folders.pop(i)
        self._refresh_list()

    def _clear_folders(self):
        self.folders = []
        self._refresh_list()

    def _refresh_list(self):
        self.folder_list.delete(0, "end")
        for f in self.folders:
            self.folder_list.insert("end", f)
        self.cnt_var.set(f"共 {len(self.folders)} 个")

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

    # ---------- 打包控制 ----------
    def _confirm_risks(self, folders, out, options):
        """不可逆操作(删源 / 覆盖)先把对象和后果摆出来, 默认点「否」。"""
        risks = []
        if options["delete_source"]:
            shown = "\n".join("  " + f for f in folders[:8])
            if len(folders) > 8:
                shown += f"\n  …共 {len(folders)} 个"
            risks.append(
                "【打包成功后删除源文件夹】\n"
                f"要删除的源目录:\n{shown}\n"
                "删除后本工具无法恢复, 只能靠输出目录里的 .rar 自己解回来。")
        if options["overwrite"] == "overwrite":
            risks.append(
                "【重名处理 = 覆盖】\n"
                f"输出目录里同名的已有 .rar 会被新产物替换(同名文件夹会被拒绝):\n  {out}")
        if not risks:
            return True
        return messagebox.askyesno(
            "确认风险操作", "\n\n".join(risks) + "\n\n确定继续吗?",
            icon="warning", default="no")

    def start(self):
        if not self.folders:
            messagebox.showwarning("提示", "请先添加要打包的文件夹")
            return
        out = self.out_var.get().strip()
        if not out:
            messagebox.showwarning("提示", "请选择输出目录")
            return
        layers = max(1, min(6, self.layers_var.get()))
        pwd = self.pwd_var.get()
        if layers >= 2 and not pwd:
            messagebox.showwarning("提示", "层数≥2 时第1层~次外层需要密码, 请填写统一密码")
            return
        if not pc.find_rar_exe():
            messagebox.showwarning("提示", "未找到 Rar.exe。请安装 WinRAR(或设置环境变量 RAR_EXE)。")
            return

        options = {
            "level": self.level_var.get(),
            "encrypt_names": self.enc_names.get(),
            "solid": self.solid.get(),
            "recovery": self.recovery.get(),
            "split": None if self.split_var.get() == "无" else self.split_var.get(),
            "overwrite": {"自动改名": "rename", "覆盖": "overwrite",
                          "跳过": "skip"}[self.overwrite_var.get()],
            "delete_source": self.del_src.get(),
        }
        folders = list(self.folders)
        if options["split"]:
            messagebox.showwarning(
                "暂不支持分卷",
                "当前版本不支持分卷(-v)。\n"
                "分卷产物是多文件, 与多层嵌套、重名/覆盖策略无法正确配合,\n"
                "硬打包只会得到不完整的产物。请把「分卷」设为「无」。")
            return
        if not self._confirm_risks(folders, out, options):
            return
        self.stop_evt.clear()
        self.start_btn.configure(state="disabled")
        self.stop_btn.configure(state="normal")
        self.progress.configure(maximum=len(folders), value=0)
        self._log(f"开始打包 {len(folders)} 个文件夹 -> {out}  (层数 {layers}, "
                  f"密码长度 {len(pwd)}, 等级 {options['level']})")
        self.worker = threading.Thread(
            target=self._run, daemon=True,
            args=(folders, out, layers, pwd or None, options))
        self.worker.start()

    def stop(self):
        self.stop_evt.set()
        self._log("[停止中] 正在等待当前任务收尾…")

    def _run(self, folders, out, layers, pwd, options):
        try:
            results = pc.pack_many(
                folders, out, layers=layers, password=pwd,
                pwd_layers=pc.default_pwd_layers(layers),
                options=options, progress=self._on_progress,
                should_stop=lambda: self.stop_evt.is_set())
            ok = sum(1 for _f, _p, e in results if not e)
            failed = [(f, e) for f, _p, e in results if e]
            msg = f"打包完成: 成功 {ok}  失败 {len(failed)}"
            if failed:
                msg += "\n失败列表:\n" + "\n".join(
                    f"  {os.path.basename(os.path.normpath(f))}: {e}" for f, e in failed)
            self.log_q.put(("done", msg))
        except Exception:
            self.log_q.put(("fatal", "发生错误:\n" + traceback.format_exc()))

    def _on_progress(self, done, total, message):
        # 线程安全: 只入队, tkinter 更新在主线程
        self.log_q.put(("progress", (done, total, message)))

    # ---------- 消息泵 ----------
    def _drain_log(self):
        try:
            while True:
                kind, msg = self.log_q.get_nowait()
                if kind == "progress":
                    done, total, message = msg
                    self.progress.configure(maximum=max(total, 1))
                    self.progress["value"] = done
                    self.status_var.set(f"{done}/{total}  {message}")
                    self._log(f"[{done}/{total}] {message}")
                elif kind == "done":
                    self._log(msg)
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
    PackerApp(root)
    if args.selftest:
        root.after(800, root.destroy)
    root.mainloop()
    if args.selftest:
        print("GUI selftest OK")
        sys.exit(0)


if __name__ == "__main__":
    main()
