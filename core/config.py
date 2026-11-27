# -*- coding: utf-8 -*-
"""core/config.py — 全项目共用常量

改项目名、版本号、数据目录位置只改这里。
本模块不 import 任何其它项目模块（避免循环依赖）。
"""
import os

APP_NAME = "Batch Archive Toolbox"
APP_NAME_CN = "批量解压压缩工具箱"
VERSION = "1.1.0"
REPO_URL = "https://github.com/TataraWDPL/Batch-Archive-Toolkit"

# 旧的用户数据目录名(中文); 首次运行会把配置从这里搬一次, 不丢工作区
LEGACY_APP_NAMES = ("批量解压压缩工具箱",)

# 仓库根目录: core/config.py -> core/ -> 根
ROOT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

# 运行数据(工作区)默认放在仓库旁的 工作区/ 下, 已由 .gitignore 排除
DATA_DIR = os.path.join(ROOT_DIR, "工作区")
UNPACK_WORKSPACE = os.path.join(DATA_DIR, "解压工作区")
PACK_WORKSPACE = os.path.join(DATA_DIR, "压缩工作区")

UNPACK_SUBDIRS = ("已解压整理", "检索索引")
UNPACK_OUTPUT_NAME = "已解压整理"
INDEX_DIR_NAME = "检索索引"
PACK_OUTPUT_SUBDIR = "已打包产物"
