# -*- coding: utf-8 -*-
"""
app/extract/cli.py — 命令行版(双层/多层加密压缩包 批量解压+整理)
============================================================
按文件头自动检测压缩包格式, 统一密码解压所有层, 按最内层文件夹整理。
断点续跑: 已整理完成的自动跳过。用法见 --help 或使用说明.md。

用法:
    python app/extract/cli.py [源目录] [输出目录] [--password 密码] [--workers N]
    python app/extract/cli.py --info        # 查看支持的压缩包格式
"""
import argparse
import os
import sys

sys.dont_write_bytecode = True      # 不在程序目录里留 __pycache__

ROOT_DIR = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
if ROOT_DIR not in sys.path:
    sys.path.insert(0, ROOT_DIR)

from app.extract import core


def _fix_stdout():
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass


def print_info():
    print("自动检测的压缩包格式(按文件头魔数识别, 不看扩展名):")
    print("-" * 68)
    print(f"{'格式':<10}{'说明':<34}{'密码支持'}")
    print("-" * 68)
    rows = [
        ("7z", ".7z / .7z.7z 等任意层", "支持 (AES-256, py7zr)"),
        ("zip", ".zip", "支持 ZipCrypto 密码"),
        ("rar", ".rar", "需安装 7-Zip 或 unrar"),
        ("tar", ".tar / .tar.gz / .tar.bz2 / .tar.xz", "不支持密码"),
        ("gz", ".gz 单流压缩", "不支持密码"),
        ("bz2", ".bz2 单流压缩", "不支持密码"),
        ("xz", ".xz 单流压缩", "不支持密码"),
        ("zst", ".zst", "需 pip install zstandard"),
    ]
    for a, b, c in rows:
        print(f"{a:<10}{b:<34}{c}")
    print("-" * 68)
    print("内层若仍是压缩包(任意格式)会继续递归解压, 直到最内层。")
    print("密码只作用于支持密码的格式; 其它格式的密码参数会被忽略。")
    print("安全设计: 路径穿越拦截 / 符号链接跳过 / 解压炸弹大小限制 / 文件名净化。")


def main():
    _fix_stdout()
    ap = argparse.ArgumentParser(
        description="多层加密压缩包批量解压整理(自动检测格式, 统一密码)")
    ap.add_argument("source", nargs="?", default=os.path.dirname(os.path.abspath(__file__)),
                    help="源目录(默认脚本所在目录)")
    ap.add_argument("output", nargs="?", default=None,
                    help="输出目录(默认 源目录/已解压整理)")
    ap.add_argument("--password", default="", help="统一解压密码(留空=无密码)")
    ap.add_argument("--workers", type=int, default=4, help="并行进程数(默认4)")
    ap.add_argument("--info", action="store_true", help="查看支持的格式说明并退出")
    args = ap.parse_args()

    if args.info:
        print_info()
        sys.exit(0)

    source = args.source
    output = args.output or os.path.join(source, "已解压整理")
    if not os.path.isdir(source):
        print(f"[错误] 源目录不存在: {source}")
        sys.exit(1)

    password = args.password if args.password else None
    print(f"源目录 : {source}")
    print(f"输出目录: {output}")
    print(f"密码   : {'<空>' if not password else '*' * len(password)}")

    try:
        ok, skipped, failed = core.process_all(
            source, output, password=password, workers=args.workers,
            progress=lambda d, t, m: print(f"[{d:3d}/{t:3d}] {m}", flush=True))
    except ValueError as e:
        print(f"[错误] {e}")
        sys.exit(1)

    print("-" * 60)
    print(f"完成 {ok}  跳过 {skipped}  失败 {len(failed)}")
    if failed:
        print("失败列表:")
        for base, err in failed:
            print(f"  {base}: {err}")
        sys.exit(2)


if __name__ == "__main__":
    main()
