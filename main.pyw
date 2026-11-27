# -*- coding: utf-8 -*-
"""
main.pyw — Batch Archive Toolbox 唯一推荐入口(双击不弹控制台)
==============================================================
只做一件事: 让用户选「批量解压整理」还是「批量压缩整理」, 然后把对应 GUI 拉起来。
不做业务, 也不复制两个工具的设置; 关掉这个窗口后工具继续独立运行。

启动失败(缺文件/缺依赖)要给出可读提示, 不能静默退出。

自检: python main.pyw --selftest
"""
import argparse
import os
import subprocess
import sys
import tkinter as tk
import traceback
from tkinter import messagebox, ttk

BASE = os.path.dirname(os.path.abspath(__file__))
if BASE not in sys.path:
    sys.path.insert(0, BASE)

# 不在程序目录里留下 __pycache__(保持目录干净; 只是启动多几毫秒)
sys.dont_write_bytecode = True

# pythonw 下 sys.stdout/stderr 是 None, 直接 print 会抛异常; 兜成空设备
if sys.stdout is None:
    sys.stdout = open(os.devnull, "w", encoding="utf-8")
if sys.stderr is None:
    sys.stderr = sys.stdout

from core import config                                            # noqa: E402

TOOLS = (
    ("批量解压整理", "批量解压、嵌套整理、密码检测、预览与文件检索",
     os.path.join("app", "extract", "gui.py")),
    ("批量压缩整理", "多层同名嵌套 RAR 打包、密码与压缩参数设置",
     os.path.join("app", "compress", "gui.py")),
)


def launch(script):
    """用当前解释器(通常就是 pythonw)启动子工具, 并确保不弹控制台窗口。"""
    path = os.path.join(BASE, script)
    if not os.path.isfile(path):
        messagebox.showerror("启动失败", f"找不到程序文件：\n{path}")
        return None
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0
    try:
        return subprocess.Popen([sys.executable, path],
                                cwd=BASE,
                                creationflags=flags)
    except Exception as exc:                                   # noqa: BLE001
        messagebox.showerror("启动失败", f"{exc}\n\n{path}")
        return None


def build(root):
    root.title(f"{config.APP_NAME_CN} · {config.APP_NAME}")
    root.geometry("470x340")
    root.minsize(430, 310)

    frm = ttk.Frame(root, padding=22)
    frm.pack(fill="both", expand=True)
    ttk.Label(frm, text="文件整理工具箱",
              font=("Microsoft YaHei UI", 17, "bold")).pack(anchor="w")
    ttk.Label(frm, text=f"{config.APP_NAME}  v{config.VERSION}").pack(anchor="w", pady=(2, 14))

    for title, desc, script in TOOLS:
        card = ttk.Frame(frm, padding=(12, 10))
        card.pack(fill="x", pady=(0, 8))
        head = ttk.Frame(card)
        head.pack(fill="x")
        # 标题和「打开」放在同一行, 按钮贴右, 两个卡片的按钮自然对齐
        ttk.Label(head, text=title,
                  font=("Microsoft YaHei UI", 11, "bold")).pack(side="left")
        ttk.Button(head, text="打开", width=8,
                   command=lambda s=script: launch(s)).pack(side="right")
        ttk.Label(card, text=desc).pack(anchor="w", pady=(2, 0))

    ttk.Label(frm, text="两个工具独立运行；窗口关掉后另一个不受影响。\n"
                        "配置在用户的 AppData；解压结果与压缩产物分别存在 工作区/ 下。").pack(
        anchor="w", pady=(12, 0))


def main():
    parser = argparse.ArgumentParser(add_help=False)
    parser.add_argument("--selftest", action="store_true")
    args, _ = parser.parse_known_args()

    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:                                      # noqa: BLE001
            pass

    try:
        root = tk.Tk()
    except tk.TclError as exc:
        # 没有桌面会话时别静默退出, 写清楚原因
        print(f"无法创建窗口: {exc}", file=sys.stderr)
        return 1
    build(root)
    if args.selftest:
        root.after(800, root.destroy)
        root.mainloop()
        print("工具箱 selftest OK")
        return 0
    try:
        root.mainloop()
    except Exception:                                          # noqa: BLE001
        messagebox.showerror("工具箱异常", traceback.format_exc())
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
