# -*- coding: utf-8 -*-
"""
pack_core.py — RAR 多层嵌套同名递归打包核心库
================================================
把文件夹打包成"每层同名递归嵌套"的 RAR:
    层数 N, 第1层=最内层(直接装内容), 第N层=最外层(最终产物)
    结构: F.rar -> F/ -> F.rar -> F/ -> ... -> F/ (内容)
密码规则(默认): 第1层不加密; 第2层~最外层全部使用同一个密码。

依赖: WinRAR 的 Rar.exe(自动探测: 环境变量 RAR_EXE / PATH / 默认安装目录)。
"""
import os
import shutil
import subprocess
import tempfile

MAX_LAYERS = 6

# Rar.exe 是控制台程序; pythonw 启动时不加这个参数, 每压一层都会闪一个黑框
_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def _make_work_dir(parent, prefix):
    """
    在 parent 下建唯一临时目录。

    不用 tempfile.mkdtemp: 它按 0o700 建目录, Windows 受限 ACL 环境
    (应用沙箱 / AppContainer / 目录保护类安全软件)下会变成不可写目录,
    导致 Rar 一启动就写不进去。这里普通创建, 继承父目录权限。
    """
    for _ in range(100):
        p = os.path.join(parent, prefix + os.urandom(8).hex())
        try:
            os.makedirs(p)
            return p
        except FileExistsError:
            continue
    raise RuntimeError(f"无法在 {parent} 下创建临时目录")


def find_rar_exe():
    """定位 Rar.exe: 环境变量 RAR_EXE > PATH > 常见安装目录。"""
    env = os.environ.get("RAR_EXE")
    if env and os.path.isfile(env):
        return env
    for name in ("rar", "Rar.exe"):
        p = shutil.which(name)
        if p:
            return p
    for base in (r"C:\Program Files\WinRAR", r"C:\Program Files (x86)\WinRAR"):
        p = os.path.join(base, "Rar.exe")
        if os.path.isfile(p):
            return p
    return None


def default_pwd_layers(layers):
    """默认密码规则: 第1层~次外层(除最外层外)全部加密, 最外层不用密码。"""
    return set(range(1, layers))


def _run_rar(rar, archive_path, cwd, item, password, level,
             encrypt_names, solid, recovery, split, should_stop):
    """执行一次 rar a。返回 None=成功, 字符串=错误信息。"""
    cmd = [rar, "a", "-y", f"-m{level}"]
    if password:
        cmd.append(f"-hp{password}" if encrypt_names else f"-p{password}")
    if solid:
        cmd.append("-s")
    if recovery:
        cmd.append("-rr5%")
    if split:
        cmd.append(f"-v{split}")
    cmd += [archive_path, item]

    err_path = os.path.join(tempfile.gettempdir(),
                           f"_packerr_{os.getpid()}_{os.path.basename(archive_path)}.txt")
    try:
        with open(err_path, "w", encoding="utf-8", errors="replace") as ef:
            proc = subprocess.Popen(cmd, cwd=cwd,
                                    stdout=subprocess.DEVNULL, stderr=ef,
                                    stdin=subprocess.DEVNULL, creationflags=_NO_WINDOW)
        while True:
            try:
                proc.wait(timeout=0.3)
                break
            except subprocess.TimeoutExpired:
                if should_stop is not None and should_stop():
                    proc.terminate()
                    try:
                        proc.wait(timeout=5)
                    except subprocess.TimeoutExpired:
                        proc.kill()
                    return "已取消"
        if proc.returncode != 0:
            try:
                with open(err_path, "r", encoding="utf-8", errors="replace") as f:
                    err = f.read().strip()
            except OSError:
                err = ""
            return f"Rar 退出码 {proc.returncode}: {err[:300]}"
        return None
    finally:
        try:
            os.unlink(err_path)
        except OSError:
            pass


def _norm(p):
    """绝对化 + 解析符号链接 + 大小写规范化, 用于路径关系比较。"""
    return os.path.normcase(os.path.realpath(os.path.abspath(p)))


def _is_inside(child, parent):
    """child 是否等于 parent 或位于 parent 之内。"""
    child, parent = _norm(child), _norm(parent)
    if child == parent:
        return True
    return child.startswith(parent.rstrip("\\/") + os.sep)


def _final_target(out_dir, fname, overwrite):
    """
    决定最终输出路径。返回 (路径或None, 错误或None)。
    覆盖策略只替换同名**文件**, 同名目录直接拒绝:
    绝不先删旧产物再移动(旧产物在新产物就位后才会消失, 见 _commit)。
    """
    p = os.path.join(out_dir, fname)
    if not os.path.exists(p):
        return p, None
    if overwrite == "skip":
        return None, f"输出已存在且策略为跳过: {fname}"
    if overwrite == "overwrite":
        if os.path.isdir(p):
            return None, f"输出位置已有同名文件夹, 拒绝覆盖: {p}"
        return p, None
    base, ext = os.path.splitext(fname)
    i = 2
    while os.path.exists(os.path.join(out_dir, f"{base} ({i}){ext}")):
        i += 1
    return os.path.join(out_dir, f"{base} ({i}){ext}"), None


def _commit(src, final):
    """把临时产物落盘: 同卷 os.replace 原子替换同名文件, 不会出现"旧的已删新的没来"。"""
    if os.path.isfile(final):
        os.replace(src, final)
    else:
        shutil.move(src, final)


def _verify_archive(rar, archive, password):
    """用 rar t 回读验证产物, 返回错误信息或 None。产物有问题时不会进入输出目录。"""
    err_path = os.path.join(tempfile.gettempdir(),
                            f"_packchk_{os.getpid()}_{os.path.basename(archive)}.txt")
    cmd = [rar, "t", "-y"]
    if password:
        cmd.append(f"-p{password}")
    cmd.append(archive)
    try:
        with open(err_path, "w", encoding="utf-8", errors="replace") as ef:
            r = subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=ef,
                               stdin=subprocess.DEVNULL, creationflags=_NO_WINDOW)
        if r.returncode == 0:
            return None
        detail = ""
        try:
            with open(err_path, "r", encoding="utf-8", errors="replace") as f:
                detail = f.read().strip()
        except OSError:
            pass
        return f"rar 测试退出码 {r.returncode}: {detail[:300]}"
    except OSError as exc:
        return f"无法执行 rar 测试: {exc}"
    finally:
        try:
            os.unlink(err_path)
        except OSError:
            pass


def _check_delete_safety(src, out_dir, final_path):
    """
    删除源目录前的关系校验。返回错误信息或 None。
    典型事故: 输出目录选在源目录里 -> 删源时把刚生成的产物一起删掉。
    """
    if not os.path.isdir(src):
        return f"源目录已不存在: {src}"
    s = _norm(src)
    if s == os.path.normcase(os.path.splitdrive(s)[0] + os.sep):
        return f"源目录是盘符根目录, 拒绝删除: {src}"
    if _is_inside(out_dir, src):
        return (f"输出目录位于源目录内, 删除源会连产物一并删除: "
                f"源 {src} / 输出 {out_dir}")
    if _is_inside(final_path, src):
        return f"产物文件位于源目录内, 拒绝删除源: {final_path}"
    return None


def pack_folder(src_folder, out_dir, layers=3, password=None, pwd_layers=None,
                options=None, progress=None, should_stop=None):
    """
    打包单个文件夹(同名递归嵌套)。
    返回 (最终路径或None, 错误信息或None)。
    options: level=压缩等级0-5, encrypt_names=加密文件名(-hp), solid=固实,
             recovery=恢复记录, split=分卷大小(当前版本会拒绝), 
             overwrite=rename|overwrite|skip, delete_source=打包成功后删除源文件夹(危险),
             verify=产物生成后用 rar t 回读验证(默认开)。
    """
    options = options or {}
    level = int(options.get("level", 3))
    encrypt_names = bool(options.get("encrypt_names", False))
    solid = bool(options.get("solid", False))
    recovery = bool(options.get("recovery", False))
    split = options.get("split") or None
    overwrite = options.get("overwrite", "rename")
    delete_source = bool(options.get("delete_source", False))
    layers = max(1, min(MAX_LAYERS, int(layers)))
    if pwd_layers is None:
        pwd_layers = default_pwd_layers(layers)

    rar = find_rar_exe()
    if not rar:
        return None, "未找到 Rar.exe。请安装 WinRAR(或设置环境变量 RAR_EXE 指向 Rar.exe)。"
    name = os.path.basename(os.path.normpath(src_folder))
    if not name:
        return None, f"无效的文件夹: {src_folder}"
    if not os.path.isdir(src_folder):
        return None, f"文件夹不存在: {src_folder}"
    if layers >= 2 and not password and pwd_layers:
        return None, "层数≥2 时存在需加密的层, 但统一密码为空。请填写密码(或只打包 1 层)。"
    if split:
        # 当前实现按单文件产物(git 层间 copy2 prev_archive)设计, -v 会生成多卷 part*.rar,
        # 层间复制与最终落盘都会失败。这里明确拒绝, 而不是留下半个产物。
        return None, ("当前版本不支持分卷(-v): 分卷产物是多文件, 无法与多层嵌套/覆盖策略"
                      "配合。请把分卷设为「无」再打包。")

    os.makedirs(out_dir, exist_ok=True)
    work = _make_work_dir(out_dir, "_pack_")
    try:
        prev_archive = None
        for layer in range(1, layers + 1):
            if should_stop is not None and should_stop():
                return None, "已取消"
            layer_dir = os.path.join(work, f"L{layer}")
            os.makedirs(layer_dir, exist_ok=True)
            archive_path = os.path.join(layer_dir, name + ".rar")
            pwd = password if layer in pwd_layers else None
            if layer == 1:
                cwd = os.path.dirname(src_folder) or "."
                item = name          # 压缩包内含 name/内容
            else:
                # 建同名文件夹, 把上一层压缩包放进去, 再压一层
                stage = os.path.join(layer_dir, name)
                os.makedirs(stage, exist_ok=True)
                shutil.copy2(prev_archive, os.path.join(stage, name + ".rar"))
                cwd = layer_dir
                item = name
            err = _run_rar(rar, archive_path, cwd, item, pwd, level,
                           encrypt_names, solid, recovery, split, should_stop)
            if err:
                return None, f"第{layer}层打包失败: {err}"
            prev_archive = archive_path
            if progress:
                progress(layer, layers, f"{name}: 第{layer}/{layers}层完成")

        final, terr = _final_target(out_dir, name + ".rar", overwrite)
        if terr:
            return None, terr

        # 回读验证在临时工作区做: 验证不过的产物绝不进入输出目录
        if options.get("verify", True):
            outer_pwd = password if layers in pwd_layers else None
            verr = _verify_archive(rar, prev_archive, outer_pwd)
            if verr:
                return None, f"产物回读验证失败, 本次输出已丢弃: {verr}"

        _commit(prev_archive, final)

        if delete_source:
            derr = _check_delete_safety(src_folder, out_dir, final)
            if derr:
                return final, f"产物已生成, 但拒绝删除源目录: {derr}"
            try:
                shutil.rmtree(src_folder)
            except OSError as exc:
                return final, f"产物已生成, 但删除源目录失败: {exc}"
        return final, None
    finally:
        shutil.rmtree(work, ignore_errors=True)


def pack_many(folders, out_dir, layers=3, password=None, pwd_layers=None,
              options=None, progress=None, should_stop=None):
    """批量打包。progress(done, total, message)。返回 [(源, 最终路径或None, 错误或None)]。"""
    results = []
    total = len(folders)
    for i, f in enumerate(folders, 1):
        if should_stop is not None and should_stop():
            break
        final, err = pack_folder(
            f, out_dir, layers=layers, password=password, pwd_layers=pwd_layers,
            options=options,
            progress=(lambda l, L, n: progress(i, total, n)) if progress else None,
            should_stop=should_stop)
        results.append((f, final, err))
        if progress:
            tag = "完成" if not err else "失败"
            progress(i, total, f"[{tag}] {os.path.basename(os.path.normpath(f))}")
    return results
