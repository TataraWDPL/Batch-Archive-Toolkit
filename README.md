# Batch Archive Toolbox · 批量解压压缩工具箱

两个独立的 Windows 桌面工具，共用一个入口：

| 工具 | 干什么 | 代码位置 |
|---|---|---|
| **批量解压整理** | 按文件头识别格式 → 统一密码递归解压 → 按最内层文件夹名整理 → 检索索引 / 图片预览 | `app/extract/` |
| **批量压缩整理** | 用 WinRAR 的 `Rar.exe` 生成「同名递归嵌套」多层 RAR（可加密、固实、恢复记录） | `app/compress/` |

两个核心互不依赖：入口只负责选工具，关掉入口窗口不影响已打开的工具。
仓库地址：<https://github.com/TataraWDPL/Batch-Archive-Toolkit>

## 快速开始

1. 安装 [Python 3.10+](https://www.python.org/downloads/)（勾选 **Add Python to PATH**）。
2. 双击 `install.bat` 安装解压端依赖（`py7zr`、`Pillow`）。
   压缩功能需要另外安装 [WinRAR](https://www.win-rar.com/)（程序自动探测 `Rar.exe`）。
3. 双击 `launcher.bat` → 在工具箱里选要用的工具。

也可以直接 `python main.pyw`；各工具也能单独运行：`python app/extract/gui.py`、`python app/compress/gui.py`，
解压端还有命令行：`python app/extract/cli.py --help`。

## 目录结构

```text
Batch-Archive-Toolbox/
├─ main.pyw                 # 工具箱入口（两个按钮）
├─ launcher.bat             # Windows 启动（隐藏控制台，自动找 pythonw）
├─ install.bat              # 安装 pip 依赖
├─ requirements.txt
├─ README.md
├─ app/
│  ├─ extract/              # 批量解压整理
│  │  ├─ gui.py
│  │  ├─ core.py            # 格式检测 / 安全解压 / 递归 / 整理 / 索引
│  │  └─ cli.py
│  └─ compress/             # 批量压缩整理
│     ├─ gui.py
│     └─ core.py            # Rar 调用 / 多层嵌套 / 产物验证 / 删源保护
├─ core/
│  ├─ common.py             # 用户数据目录、JSON 原子读写、配置迁移
│  └─ config.py             # 项目名、版本、默认目录等常量
├─ assets/icons/            # 预留（目前无图标资源）
├─ docs/
│  ├─ README.md
│  ├─ extraction.md         # 解压工具说明
│  └─ compression.md        # 压缩工具说明
└─ 工作区/                   # 运行数据（已 gitignore）
   ├─ 解压工作区/           #   已解压整理/ + 检索索引/
   └─ 压缩工作区/           #   已打包产物/
```

## 数据放哪儿

| 内容 | 位置 |
|---|---|
| 用户配置（记住用哪个工作区） | `%LOCALAPPDATA%\Batch Archive Toolbox\unpack_settings.json`、`pack_settings.json` |
| 解压结果 + 检索索引 | `工作区/解压工作区/`（`已解压整理/`、`检索索引/`） |
| 压缩产物 | `工作区/压缩工作区/已打包产物/` |
| 临时文件 | 任务进行中在输出目录下建唯一临时目录，成功/失败/取消都会清理 |

两个工具的成品**分开存放**，互不干扰。
老版本（1.0 之前）把配置放在程序目录或旧的中文用户目录，首次运行会自动迁移一次，工作区路径不变。

## 功能要点

**解压端**：按文件头魔数识别（不看扩展名）、任意层递归、统一密码、断点续跑（已完成自动跳过）、
检索页打开即列出索引全部条目（关键词只做筛选）、图片/视频预览、CLI。

**压缩端**：1–6 层同名递归嵌套、第 1 层起用统一密码（最外层不加密）、`-hp` 加密文件名、固实压缩、
恢复记录、重名处理（自动改名/覆盖/跳过）、**产物先 `Rar.exe t` 回读验证再落盘**、删源前做路径关系校验。

## 安全约定

- 解压：拒绝 `..` / 盘符 / UNC 成员，符号链接与设备文件不落盘，单成员与总量限额，单流格式边写边计数。
- 压缩：删源前校验输出目录不在源目录内；覆盖只替换同名文件、拒绝覆盖目录；分卷模式明确拒绝（产物是多文件，与多层嵌套冲突）。

## 版本

v1.1.0 — 统一入口、外部程序无控制台闪烁、配置移出程序目录、检索页无需关键词、目录整理为 `app/` + `core/`。

## 说明

两个工具各自的详细用法见 `docs/extraction.md`、`docs/compression.md`。
