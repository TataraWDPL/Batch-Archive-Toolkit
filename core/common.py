# -*- coding: utf-8 -*-
"""
core/common.py — 两个工具共用的基础设施（很小，只有这一件事）
===============================================================
1. 用户数据目录（%LOCALAPPDATA%\\Batch Archive Toolbox）+ JSON 原子读写
2. 配置迁移：新位置没有配置时，从旧的用户目录 / 旧的程序目录读一次并搬过来

界面外观不在这里定：窗口一律用系统默认的 ttk 外观。
本模块不依赖任何业务代码。
"""
import json
import os

from . import config


# ---------------------------------------------------------------- 路径
def user_data_dir():
    """配置与缓存的存放位置，不写程序目录。"""
    base = os.environ.get("LOCALAPPDATA")
    if not base:
        base = os.path.join(os.path.expanduser("~"), "AppData", "Local")
    path = os.path.join(base, config.APP_NAME)
    os.makedirs(path, exist_ok=True)
    return path


def documents_dir():
    """用户文档目录（兼容中文系统被本地化成“文档”的情况）；取不到就回用户目录。"""
    home = os.path.expanduser("~")
    for name in ("Documents", "文档"):
        p = os.path.join(home, name)
        if os.path.isdir(p):
            return p
    return home


# ---------------------------------------------------------------- 配置
def read_json(path):
    """读 JSON；文件不存在 / 损坏 / 不是对象 一律返回 None（不和“空配置”混淆）。"""
    try:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError, TypeError):
        return None
    return data if isinstance(data, dict) else None


def save_json(path, data):
    """原子写：先写 .tmp 再替换，避免崩溃留下半个 JSON。"""
    parent = os.path.dirname(path)
    if parent:
        os.makedirs(parent, exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
    os.replace(tmp, path)


def settings_path(filename):
    return os.path.join(user_data_dir(), filename)


def _legacy_candidates(filename):
    """旧版本可能留下配置的位置（旧用户目录名），用于一次性迁移。"""
    base = os.environ.get("LOCALAPPDATA")
    if not base:
        base = os.path.join(os.path.expanduser("~"), "AppData", "Local")
    return [os.path.join(base, name, filename) for name in config.LEGACY_APP_NAMES]


def load_settings(filename, legacy_path=None):
    """
    读用户数据目录下的配置。

    legacy_path: 旧版本放在程序目录旁的配置文件。
    两者都只在“新位置还没有配置”时读一次并搬过来，之后不再参与。
    """
    path = settings_path(filename)
    data = read_json(path)
    if data is not None:
        return data
    candidates = ([legacy_path] if legacy_path else []) + _legacy_candidates(filename)
    for cand in candidates:
        old = read_json(cand)
        if old:
            try:
                save_json(path, old)
            except OSError:
                pass
            return old
    return {}


def save_settings(filename, data):
    try:
        save_json(settings_path(filename), data)
        return True
    except OSError:
        return False
