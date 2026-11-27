# -*- coding: utf-8 -*-
"""
unpack_core.py — 多层加密压缩包「批量解压 + 按最内层文件夹整理」核心库
=====================================================================
功能:
  1. 按文件头魔数自动检测压缩包格式(不依赖扩展名)
  2. 安全解压: 路径穿越防护 / 符号链接跳过 / 解压炸弹大小限制 / 文件名净化
  3. 递归处理任意层数的嵌套压缩包, 统一密码
  4. 按最内层文件夹名整理到输出目录

支持的格式与密码能力(详见 detect / extract_one):
  .7z        py7zr      支持密码(AES-256)
  .zip       zipfile    支持 ZipCrypto 密码; 部分 AES 加密 zip 无法读取
  .rar       rarfile 或 7-Zip  需要额外安装 7-Zip 或 unrar
  .tar       tarfile    不支持密码
  .tar.gz/.tar.bz2/.tar.xz  tarfile 自动识别
  .gz/.bz2/.xz 单流压缩  gzip/bz2/lzma 解压后再递归识别
  .zst       zstandard  需额外安装 zstandard 库
"""
import bz2
import gzip
import lzma
import os
import shutil
import subprocess
import sys
import tarfile
import tempfile
import zipfile

MAX_DEPTH = 8            # 嵌套压缩包最大层数, 防止无限嵌套炸弹
MAX_MEMBER_SIZE = 8 * 1024 ** 3   # 单个成员解压后最大 8GB
MAX_TOTAL_SIZE = 128 * 1024 ** 3  # 单个压缩包解压后总量最大 128GB

# 7-Zip / UnRAR 都是控制台程序; pythonw 启动时不加这个参数, 每次调用都会闪一个黑框
_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)

FORMAT_NAMES = {
    "7z": "7-Zip (.7z)",
    "zip": "ZIP (.zip)",
    "rar": "RAR (.rar)",
    "tar": "TAR (.tar)",
    "gzip": "GZIP (.gz)",
    "bzip2": "BZIP2 (.bz2)",
    "xz": "XZ (.xz)",
    "zstd": "ZSTD (.zst)",
}

# ---------------------------------------------------------------- 临时目录
def _make_work_dir(parent, prefix):
    """
    在 parent 下建一个唯一临时目录, 并返回路径。

    不用 tempfile.mkdtemp: 它按 0o700 建目录, 在 Windows 的受限 ACL 环境
    (应用沙箱 / AppContainer / 某些安全软件的目录保护)里, 这样建出来的目录
    可能变成"自己都写不进去", 于是解压第一步就 PermissionError。
    这里用普通创建, 继承父目录的权限。
    """
    for _ in range(100):
        p = os.path.join(parent, prefix + os.urandom(8).hex())
        try:
            os.makedirs(p)
            return p
        except FileExistsError:
            continue
    raise RuntimeError(f"无法在 {parent} 下创建临时目录")


# ---------------------------------------------------------------- 格式检测
def _looks_like_tar(head):
    """
    标准 tar 头部校验和验证(能识别无 ustar 魔数的 V7 老式 tar)。
    校验和 = 512 字节头部之和(校验和域按 8 个空格计), 存为八进制。
    """
    if len(head) < 512:
        return False
    try:
        stored = int(head[148:156].rstrip(b" \x00"), 8)
    except ValueError:
        return False
    if stored == 0:
        return False
    chk = sum(head[:148]) + sum(b" " * 8) + sum(head[156:512])
    if chk == stored:
        return True
    # 少数旧工具用带符号校验和
    def signed(b):
        return b if b < 128 else b - 256
    signed_chk = sum(signed(b) for b in head[:148]) + 8 * 32 + \
                 sum(signed(b) for b in head[156:512])
    return signed_chk == stored


def detect_archive_type(path):
    """按文件头魔数检测压缩包类型, 返回 FORMAT_NAMES 中的键或 None。"""
    try:
        with open(path, "rb") as f:
            head = f.read(512)
    except OSError:
        return None
    if len(head) < 4:
        return None
    if head[:6] == b"7z\xbc\xaf\x27\x1c":
        return "7z"
    if head[:2] == b"PK" and head[2:4] in (b"\x03\x04", b"\x05\x06", b"\x07\x08"):
        return "zip"
    if head[:8] in (b"Rar!\x1a\x07\x01\x00",) or head[:7] == b"Rar!\x1a\x07\x00":
        return "rar"
    if head[:2] == b"\x1f\x8b":
        return "gzip"
    if head[:3] == b"BZh":
        return "bzip2"
    if head[:6] == b"\xfd7zXZ\x00":
        return "xz"
    if head[:4] == b"\x28\xb5\x2f\xfd":
        return "zstd"
    if head[257:262] == b"ustar":
        return "tar"
    if _looks_like_tar(head):      # V7 老式 tar(无 ustar 魔数)
        return "tar"
    return None


EXT_FALLBACK = {
    ".7z": "7z", ".zip": "zip", ".rar": "rar",
    ".tar": "tar",
    ".gz": "gzip", ".tgz": "gzip",
    ".bz2": "bzip2", ".tbz2": "bzip2",
    ".xz": "xz", ".txz": "xz",
    ".zst": "zstd",
}


def detect_or_fallback(path):
    t = detect_archive_type(path)
    if t is not None:
        return t
    return EXT_FALLBACK.get(os.path.splitext(path)[1].lower())


# ---------------------------------------------------------------- 安全检查
def _check_member_name(name, archive_label):
    """拒绝路径穿越 / 绝对路径 / 盘符路径, 返回净化后的相对路径。"""
    name = name.replace("\\", "/")
    while name.startswith("./"):
        name = name[2:]
    name = name.lstrip("/")
    if not name:
        return None
    parts = name.split("/")
    if any(p == ".." for p in parts):
        raise ValueError(f"[安全拦截] {archive_label} 含路径穿越条目: {name!r}")
    if len(parts[0]) == 2 and parts[0][1] == ":":
        raise ValueError(f"[安全拦截] {archive_label} 含盘符绝对路径条目: {name!r}")
    return name


def _check_sizes(entries, archive_label):
    """解压炸弹防护: 检查成员大小与总量。entries 为 (name, size) 迭代。"""
    total = 0
    for _name, size in entries:
        if size > MAX_MEMBER_SIZE:
            raise ValueError(f"[安全拦截] {archive_label} 单成员过大({size / 1e9:.1f}GB), 已拒绝")
        total += size
        if total > MAX_TOTAL_SIZE:
            raise ValueError(f"[安全拦截] {archive_label} 解压总量过大, 已拒绝")


# ---------------------------------------------------------------- 解压后端
def _extract_7z(archive, dest, password):
    import py7zr
    with py7zr.SevenZipFile(archive, mode="r", password=password) as z:
        listing = z.list()
        _check_sizes(((i.filename, i.uncompressed) for i in listing), archive)
        for i in listing:
            _check_member_name(i.filename, archive)
        z.extractall(path=dest)


def _extract_zip(archive, dest, password):
    pwd = password.encode("utf-8") if password else None
    with zipfile.ZipFile(archive) as zf:
        infos = zf.infolist()
        _check_sizes(((i.filename, i.file_size) for i in infos), archive)
        for info in infos:
            name = _check_member_name(info.filename, archive)
            if name is None:
                continue  # 空条目跳过
            # 跳过符号链接条目(Unix 权限位含 S_IFLNK)
            if (info.external_attr >> 16) & 0o170000 == 0o120000:
                continue
            if info.is_dir():
                os.makedirs(os.path.join(dest, name), exist_ok=True)
                continue
            try:
                zf.extract(info, path=dest, pwd=pwd)
            except RuntimeError as e:
                raise RuntimeError(f"{archive}: zip 解压失败({e}); 若为 AES 加密 zip 则当前不支持") from e
            except NotImplementedError as e:
                raise RuntimeError(
                    f"{archive}: 该 zip 使用了暂不支持的压缩/加密方式(可能是 WinZip AES), "
                    "请用 7-Zip 转成 7z 或 ZipCrypto 后重试") from e


def _safe_tar_filter(dest):
    """
    在 py3.12 的 data 过滤器之上再兜一层:
    - 绝对路径/指向外部的链接不再整包报错, 而是跳过该成员;
    - 符号链接、硬链接、设备、FIFO 等非普通文件一律跳过(不写盘)。
    """
    def _f(member):
        try:
            member = tarfile.data_filter(member, dest)
        except tarfile.FilterError:
            return None
        if member is None:
            return None
        if member.issym() or member.islnk() or not (member.isfile() or member.isdir()):
            return None
        return member
    return _f


def _extract_tar(archive, dest, password):
    try:
        with tarfile.open(archive, mode="r:*") as tf:
            members = tf.getmembers()
            _check_sizes(((m.name, m.size) for m in members), archive)
            for m in members:
                _check_member_name(m.name, archive)
            # filter (py3.12+) 自带路径穿越与链接防护, 再由 _safe_tar_filter 跳过特殊成员
            try:
                tf.extractall(dest, filter=_safe_tar_filter(dest))
            except TypeError:
                # Python < 3.12 无 filter 参数: 手动安全提取(名称已校验, 跳过链接/非文件)
                for m in members:
                    if m.issym() or m.islnk() or not (m.isfile() or m.isdir()):
                        continue
                    tf.extract(m, dest)
    except tarfile.TarError as e:
        raise RuntimeError(f"{archive}: tar 解压失败({e})") from e


def _find_7z_exe():
    cands = [shutil.which("7z"), shutil.which("7za"), shutil.which("7zr")]
    for p in (r"C:\Program Files\7-Zip\7z.exe",
              r"C:\Program Files (x86)\7-Zip\7z.exe"):
        if os.path.isfile(p):
            cands.append(p)
    return next((c for c in cands if c), None)


def _find_unrar_exe():
    cands = [shutil.which("unrar"), shutil.which("UnRAR.exe")]
    for p in (r"C:\Program Files\WinRAR\UnRAR.exe",
              r"C:\Program Files (x86)\WinRAR\UnRAR.exe"):
        if os.path.isfile(p):
            cands.append(p)
    return next((c for c in cands if c), None)


def _list_names_7z(exe, archive, password):
    """用 7z l -slt 取成员名列表(取不到返回 None), 仅供外部后端解压前校验。"""
    cmd = [exe, "l", "-slt"]
    if password:
        cmd.append(f"-p{password}")
    cmd.append(archive)
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, errors="replace",
                           stdin=subprocess.DEVNULL, creationflags=_NO_WINDOW)
    except OSError:
        return None
    if r.returncode != 0:
        return None
    names, in_entries = [], False
    for line in r.stdout.splitlines():
        if line.startswith("----------"):
            in_entries = True
            continue
        if in_entries and line.startswith("Path = "):
            names.append(line[7:])
    return names or None


def _list_names_unrar(exe, archive, password):
    """用 unrar lb 取成员名列表(取不到返回 None)。"""
    cmd = [exe, "lb", "-y"]
    cmd.append(f"-p{password}" if password else "-p-")
    cmd.append(archive)
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, errors="replace",
                           stdin=subprocess.DEVNULL, creationflags=_NO_WINDOW)
    except OSError:
        return None
    if r.returncode != 0:
        return None
    names = [ln for ln in r.stdout.splitlines() if ln.strip()]
    return names or None


def _check_external_names(names, archive_label):
    """
    外部后端(7-Zip / UnRAR)自行决定成员写到哪里, Python 侧原本完全插不上手。
    解压前先按内置后端的同一套规则校验成员名; 名单取不到时放行(不因校验失败而拒绝
    正常压缩包), 但一旦列出恶意条目就整包拒绝。
    """
    for n in names or ():
        _check_member_name(n, archive_label)


def _extract_rar(archive, dest, password):
    # 扩展名 .rar 但魔数不是 rar -> 极可能是改名/损坏文件, 给明确提示
    if detect_archive_type(archive) != "rar":
        raise ValueError(
            f"{archive}: 文件不是有效的 RAR 压缩包(扩展名为 .rar 但内容不符, "
            "可能被改名或损坏)")
    # 优先 rarfile(需要 unrar/bsdtar 后端), 失败则回退 7-Zip
    last_err = None
    try:
        import rarfile
    except ImportError:
        rarfile = None
    if rarfile is not None:
        try:
            rf = rarfile.RarFile(archive)
            if password:
                rf.setpassword(password)
            infos = rf.infolist()
            _check_sizes(((i.filename, i.file_size) for i in infos), archive)
            for i in infos:
                _check_member_name(i.filename, archive)
            rf.extractall(dest)
            return
        except rarfile.Error as e:
            last_err = f"rarfile: {e}"
    exe = _find_7z_exe()
    if exe:
        _check_external_names(_list_names_7z(exe, archive, password), archive)
        cmd = [exe, "x", "-y", f"-o{dest}"]
        if password:
            cmd.append(f"-p{password}")
        cmd.append(archive)
        r = subprocess.run(cmd, capture_output=True, text=True, errors="replace",
                           stdin=subprocess.DEVNULL, creationflags=_NO_WINDOW)
        if r.returncode == 0:
            return
        last_err = (last_err + "; " if last_err else "") + f"7-Zip 退出码 {r.returncode}"
    unrar = _find_unrar_exe()
    if unrar:
        _check_external_names(_list_names_unrar(unrar, archive, password), archive)
        cmd = [unrar, "x", "-y", "-o+"]
        # UnRAR 不带 -p 开关时会在 stdin 等密码导致中止 -> 必须显式 -p- 或 -p{密码}
        cmd.append(f"-p{password}" if password else "-p-")
        cmd += [archive, dest + os.sep]
        r = subprocess.run(cmd, capture_output=True, text=True, errors="replace",
                           stdin=subprocess.DEVNULL, creationflags=_NO_WINDOW)
        if r.returncode == 0:
            return
        last_err = (last_err + "; " if last_err else "") + f"UnRAR 退出码 {r.returncode}"
    raise RuntimeError(
        f"{archive}: 无法解压 RAR({last_err or '未安装解压后端'})。"
        "请安装 7-Zip(https://www.7-zip.org/) 或 WinRAR 后重试")


def _copy_limited(src, out_path, archive_label, limit=MAX_MEMBER_SIZE):
    """
    带字节上限的流复制。单流压缩(gzip/bz2/xz/zst)头部没有可靠的解压后大小,
    光靠 _check_sizes 预检挡不住, 只能边写边计数、超限即中止并删掉半截文件。
    """
    written = 0
    try:
        with open(out_path, "wb") as fo:
            while True:
                chunk = src.read(1024 * 1024)
                if not chunk:
                    break
                written += len(chunk)
                if written > limit:
                    raise ValueError(
                        f"[安全拦截] {archive_label} 解压输出超过单文件上限"
                        f"({limit / 1024 ** 3:.0f}GB), 已中止")
                fo.write(chunk)
    except Exception:
        try:
            os.remove(out_path)
        except OSError:
            pass
        raise


def _decompress_stream(archive, dest, password):
    """gzip/bzip2/xz 单流解压(非 tar 套壳), 解出后递归识别。"""
    mods = {"gzip": gzip, "bzip2": bz2, "xz": lzma}
    atype = detect_archive_type(archive) or "gzip"
    mod = mods[atype]
    out_name = os.path.splitext(os.path.basename(archive))[0]
    out_path = os.path.join(dest, out_name)
    with open(archive, "rb") as fi:
        with mod.open(fi) as src:
            _copy_limited(src, out_path, archive)


def _is_tar_wrapped(name, atype):
    low = name.lower()
    return atype in ("gzip", "bzip2", "xz") and any(
        low.endswith(s) for s in (".tar.gz", ".tgz", ".tar.bz2", ".tbz2",
                                  ".tar.xz", ".txz", ".tar.zst"))


def extract_one(atype, archive, dest, password):
    """按已检测类型解压单个压缩包到 dest。"""
    if atype == "7z":
        _extract_7z(archive, dest, password)
    elif atype == "zip":
        _extract_zip(archive, dest, password)
    elif atype == "rar":
        _extract_rar(archive, dest, password)
    elif atype == "tar":
        _extract_tar(archive, dest, password)
    elif atype in ("gzip", "bzip2", "xz"):
        if _is_tar_wrapped(archive, atype):
            _extract_tar(archive, dest, password)
        else:
            _decompress_stream(archive, dest, password)
    elif atype == "zstd":
        try:
            import zstandard
        except ImportError:
            raise RuntimeError(
                f"{archive}: 检测到 ZSTD 压缩, 需要 pip install zstandard") from None
        out_name = os.path.splitext(os.path.basename(archive))[0]
        out_path = os.path.join(dest, out_name)
        with open(archive, "rb") as fi:
            with zstandard.ZstdDecompressor().stream_reader(fi) as src:
                _copy_limited(src, out_path, archive)
    else:
        raise ValueError(f"无法识别的压缩包格式: {archive}")


# ---------------------------------------------------------------- 递归处理
def _walk_files(root):
    for dirpath, _dirnames, filenames in os.walk(root):
        for fn in filenames:
            yield os.path.join(dirpath, fn)


def extract_nested(archive, dest, password, depth=0, is_top=True):
    """递归解压嵌套压缩包到 dest, 返回 (移除的内层包列表, 首层内层包路径)。"""
    if depth > MAX_DEPTH:
        raise RuntimeError(f"{archive}: 嵌套超过 {MAX_DEPTH} 层, 疑似解压炸弹, 已停止")
    atype = detect_or_fallback(archive)
    if atype is None:
        raise ValueError(f"无法识别的压缩包格式: {archive}")

    moved_away = None
    if not is_top:
        # 同名递归嵌套防护: 先把内层包移开(加唯一后缀), 避免其解压产物
        # 落在自身路径上把自己覆盖掉(F.rar -> F/F.rar -> F/F.rar 结构)
        moved_away = archive + f".__arch__{os.getpid()}"
        os.replace(archive, moved_away)
        archive = moved_away
    try:
        extract_one(atype, archive, dest, password)
    finally:
        if moved_away is not None and os.path.isfile(moved_away):
            os.remove(moved_away)

    removed = []
    if not is_top:
        # 内层包已删除(上述 finally), 记录用于上层计数
        removed.append(archive)

    first_inner = None
    pending = [f for f in _walk_files(dest) if detect_archive_type(f) is not None]
    for f in pending:
        if first_inner is None:
            first_inner = f
        _r, _ = extract_nested(f, dest, password, depth + 1, is_top=False)
        removed.extend(_r)
    return removed, first_inner


def sanitize_name(name):
    """净化输出文件夹名: 去掉 Windows 非法字符 / 保留字 / 首尾点空格。"""
    if not name:
        return "未命名"
    for ch in '<>:"/\\|?*':
        name = name.replace(ch, "_")
    name = name.rstrip(" .")
    base = name.split(".")[0].upper()
    reserved = {"CON", "PRN", "AUX", "NUL"} | {f"COM{i}" for i in range(1, 10)} | \
               {f"LPT{i}" for i in range(1, 10)}
    if base in reserved:
        name = "_" + name
    return name or "未命名"


def check_password(archive, password):
    """
    轻量校验压缩包密码: 只读头部/首成员, 不整包解压。
    返回 None=密码正确(或格式不支持密码), 否则返回错误信息。
    """
    atype = detect_or_fallback(archive)
    if atype is None:
        return f"无法识别的压缩包格式: {archive}"
    try:
        if atype == "7z":
            import py7zr
            try:
                with py7zr.SevenZipFile(archive, mode="r", password=password) as z:
                    items = z.list()
                    # 头未加密但内容加密时, list 不校验密码 -> 试解第一个文件验证
                    first = next((it.filename for it in items
                                  if not it.is_directory), None)
                    if first is not None:
                        tmp = _make_work_dir(tempfile.gettempdir(), "pwdchk_")
                        try:
                            z.extract(path=tmp, targets=[first])
                        finally:
                            shutil.rmtree(tmp, ignore_errors=True)
            except py7zr.exceptions.PasswordRequired:
                return "该压缩包需要密码(当前密码为空)"
            except Exception as e:
                return f"密码错误或文件损坏({type(e).__name__}: {e})"
        elif atype == "zip":
            import zipfile
            with zipfile.ZipFile(archive) as zf:
                pwd = (password or "").encode("utf-8")
                for info in zf.infolist():
                    if info.flag_bits & 0x1:  # 该成员加密
                        zf.read(info, pwd=pwd)
                        break
        elif atype == "rar":
            if detect_archive_type(archive) != "rar":
                return "文件不是有效的 RAR 压缩包(可能被改名或损坏)"
            last_err = None
            try:
                import rarfile
            except ImportError:
                rarfile = None
            if rarfile is not None:
                try:
                    rf = rarfile.RarFile(archive)
                    if password:
                        rf.setpassword(password)
                    rf.infolist()
                except rarfile.Error as e:
                    last_err = f"rarfile: {e}"
            if last_err or rarfile is None:
                exe = _find_7z_exe()
                if exe:
                    cmd = [exe, "t", archive]
                    if password:
                        cmd.append(f"-p{password}")
                    r = subprocess.run(cmd, capture_output=True, text=True, errors="replace",
                                       stdin=subprocess.DEVNULL, creationflags=_NO_WINDOW)
                    if r.returncode == 0:
                        return None
                    last_err = (last_err + "; " if last_err else "") + \
                        f"7-Zip 测试失败(退出码 {r.returncode})"
                unrar = _find_unrar_exe()
                if unrar:
                    cmd = [unrar, "t"]
                    cmd.append(f"-p{password}" if password else "-p-")
                    cmd.append(archive)
                    r = subprocess.run(cmd, capture_output=True, text=True, errors="replace",
                                       stdin=subprocess.DEVNULL, creationflags=_NO_WINDOW)
                    if r.returncode == 0:
                        return None
                    last_err = (last_err + "; " if last_err else "") + \
                        f"UnRAR 测试失败(退出码 {r.returncode})"
                return f"无法解压 RAR({last_err or '未安装解压后端'})。请安装 7-Zip 或 WinRAR"
        elif atype == "tar":
            import tarfile
            with tarfile.open(archive, "r:*") as tf:
                tf.getmembers()
        # gzip/bzip2/xz 单流与 zst 无密码概念, 视为通过
        return None
    except Exception as exc:
        return f"{type(exc).__name__}: {exc}"


def preview_extract(archive, password):
    """
    把单个压缩包完整解压到临时目录供预览。
    返回 (内容目录, 错误或None, 待清理临时目录或None)。
    内容目录 = 最内层文件夹(若解出单个文件夹)或临时目录本身。
    """
    tmp = _make_work_dir(tempfile.gettempdir(), "unpack_prev_")
    try:
        extract_nested(archive, tmp, password)
        entries = [os.path.join(tmp, e) for e in os.listdir(tmp)]
        files = [e for e in entries if os.path.isfile(e)]
        dirs = [e for e in entries if os.path.isdir(e)]
        if len(dirs) == 1 and not files:
            return _collapse_single_chain(dirs[0]), None, tmp
        return tmp, None, tmp
    except Exception as exc:
        shutil.rmtree(tmp, ignore_errors=True)
        return None, f"{type(exc).__name__}: {exc}", None


# ---------------------------------------------------------------- 检索索引
INDEX_DIR_NAME = "检索索引"
INDEX_FILE_NAME = "index.json"
IMAGE_EXTS = (".jpg", ".jpeg", ".png", ".gif", ".bmp", ".webp")
VIDEO_EXTS = (".mp4", ".mkv", ".webm", ".avi", ".mov", ".flv")


def _classify(name):
    ext = os.path.splitext(name)[1].lower()
    if ext in IMAGE_EXTS:
        return "image"
    if ext in VIDEO_EXTS:
        return "video"
    return "other"


def build_index(out_root):
    """
    扫描 out_root 下所有已整理文件夹, 生成检索索引结构(不写盘)。
    每个条目: {folder, files, images, videos, size, exts, members:[{name,size}]}
    """
    entries = []
    if not os.path.isdir(out_root):
        return {"version": 1, "built_at": "", "entries": []}
    for name in sorted(os.listdir(out_root)):
        d = os.path.join(out_root, name)
        if not os.path.isdir(d):
            continue
        # 跳过内部目录: 索引自身 / 临时 .part / 下划线或点开头的内部目录
        if name == INDEX_DIR_NAME or name.startswith(("_", ".")) or name.endswith(".part"):
            continue
        counts = {"image": 0, "video": 0, "other": 0}
        exts = {}
        total = 0
        members = []
        for dirpath, _dirs, filenames in os.walk(d):
            for fn in filenames:
                fp = os.path.join(dirpath, fn)
                try:
                    size = os.path.getsize(fp)
                except OSError:
                    size = 0
                total += size
                ext = os.path.splitext(fn)[1].lower() or "(无扩展名)"
                exts[ext] = exts.get(ext, 0) + 1
                kind = _classify(fn)
                counts[kind] += 1
                members.append({"name": fn, "size": size})
        members.sort(key=lambda m: m["name"].lower())
        entries.append({
            "folder": name,
            "files": len(members),
            "images": counts["image"],
            "videos": counts["video"],
            "size": total,
            "exts": exts,
            "members": members,
        })
    return {"version": 1, "built_at": "", "entries": entries}


def save_index(out_root, index=None):
    """把索引写到 out_root/检索索引/index.json。"""
    import json
    import time
    idx_dir = os.path.join(out_root, INDEX_DIR_NAME)
    os.makedirs(idx_dir, exist_ok=True)
    if index is None:
        index = build_index(out_root)
    index["built_at"] = time.strftime("%Y-%m-%d %H:%M:%S")
    path = os.path.join(idx_dir, INDEX_FILE_NAME)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(index, f, ensure_ascii=False, indent=1)
    os.replace(tmp, path)
    return path


def load_index(out_root):
    """读取索引; 不存在则返回 None。"""
    import json
    path = os.path.join(out_root, INDEX_DIR_NAME, INDEX_FILE_NAME)
    if not os.path.isfile(path):
        return None
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)


def search_index(index, query):
    """
    在索引中检索。query 用空格分隔多个关键词, 全部命中才算匹配
    (不区分大小写)。匹配范围: 文件夹名 / 文件名。
    返回条目列表(按相关度排序: 文件夹名命中优先)。
    """
    if not index or not query.strip():
        return []
    words = [w.lower() for w in query.strip().split()]
    scored = []
    for entry in index.get("entries", []):
        folder = entry["folder"].lower()
        folder_hits = all(w in folder for w in words)
        file_hits = all(
            any(w in m["name"].lower() for m in entry["members"])
            for w in words
        )
        if folder_hits or file_hits:
            score = 2 if folder_hits else 1
            scored.append((score, entry))
    scored.sort(key=lambda x: (-x[0], x[1]["folder"].lower()))
    return [e for _s, e in scored]


def _unique_dir(out_root, name):
    """输出目录内取唯一文件夹名, 冲突时加序号。"""
    cand = os.path.join(out_root, name)
    i = 2
    while os.path.exists(cand):
        cand = os.path.join(out_root, f"{name} ({i})")
        i += 1
    return cand


def _claim_part_dir(out_root, name):
    """
    原子占位: 用 "<目标名>.part" 目录预占唯一目标名, 返回 (part_dir, final_dir)。
    并发下同一个目标名只会被一个进程占到(其余顺延序号), 不会两个进程往同一个
    .part 目录里倒文件、改名时互相覆盖。
    """
    i = 1
    while True:
        suffix = "" if i == 1 else f" ({i})"
        final_dir = os.path.join(out_root, f"{name}{suffix}")
        part_dir = final_dir + ".part"
        if os.path.exists(final_dir):
            i += 1
            continue
        try:
            os.makedirs(part_dir, exist_ok=False)   # 原子: 已存在则抛 FileExistsError
        except FileExistsError:
            i += 1
            continue
        return part_dir, final_dir


def _commit_part_dir(out_root, name, part_dir, final_dir):
    """把已填满的 .part 目录改名成最终目录; 期间目标被抢则顺延序号重试。"""
    i = 2
    while True:
        try:
            os.rename(part_dir, final_dir)
            return os.path.basename(final_dir)
        except FileExistsError:
            final_dir = os.path.join(out_root, f"{name} ({i})")
            i += 1


def _rename_into_out(src_dir, out_root, name):
    """把整个目录原子改名到输出目录(同卷 rename), 抢名失败则顺延序号。返回最终目录名。"""
    i = 1
    while True:
        suffix = "" if i == 1 else f" ({i})"
        final_dir = os.path.join(out_root, f"{name}{suffix}")
        if os.path.exists(final_dir):
            i += 1
            continue
        try:
            os.rename(src_dir, final_dir)
            return os.path.basename(final_dir)
        except FileExistsError:
            i += 1


ARCHIVE_EXTS_STRIP = (".7z", ".zip", ".rar", ".tar", ".gz", ".bz2",
                      ".xz", ".zst", ".tgz", ".tbz2", ".txz")


def _strip_archive_ext(name):
    """去掉文件名末尾的压缩包扩展名(可叠加, 如 001.7z.7z -> 001)。"""
    while True:
        low = name.lower()
        hit = next((e for e in ARCHIVE_EXTS_STRIP if low.endswith(e)), None)
        if hit is None:
            return name
        name = name[:-len(hit)]


def _collapse_single_chain(d):
    """
    折叠"只有单个子文件夹、没有文件"的冗余目录链, 返回最内层目录。
    例: A/A/images -> A/images (取最内层文件夹为最终整理目标)。
    """
    while True:
        entries = [os.path.join(d, e) for e in os.listdir(d)]
        files = [e for e in entries if os.path.isfile(e)]
        dirs = [e for e in entries if os.path.isdir(e)]
        if len(dirs) == 1 and not files:
            d = dirs[0]
        else:
            return d


def process_one(source_file, out_root, password):
    """
    处理单个外层压缩包, 按最内层文件夹整理到 out_root。
    返回 (源文件名, 目标文件夹名或None, 错误信息或None)。
    None 目标 = 已存在跳过; 错误信息 = 失败。
    """
    base = os.path.basename(source_file)
    stem = os.path.splitext(base)[0]
    tmp = _make_work_dir(out_root, "_tmp_")
    try:
        _removed, first_inner = extract_nested(source_file, tmp, password)

        entries = [os.path.join(tmp, e) for e in os.listdir(tmp)]
        files = [e for e in entries if os.path.isfile(e)]
        dirs = [e for e in entries if os.path.isdir(e)]

        if not files and not dirs:
            return base, None, f"{base}: 解压后为空, 可能是空压缩包"

        if len(dirs) == 1 and not files:
            final_src = dirs[0]
            raw_name = os.path.basename(dirs[0])
            # 折叠冗余单文件夹链, 按最内层文件夹整理
            inner = _collapse_single_chain(final_src)
            if inner != final_src:
                final_src = inner
                raw_name = os.path.basename(inner)
        elif first_inner is not None:
            raw_name = os.path.basename(first_inner)
            raw_name = _strip_archive_ext(raw_name)
            final_src = tmp
        else:
            raw_name = _strip_archive_ext(stem)
            final_src = tmp

        target_name = sanitize_name(raw_name)
        target_dir = os.path.join(out_root, target_name)

        # 断点续跑: 已存在且非空则跳过
        if os.path.isdir(target_dir) and os.listdir(target_dir):
            return base, None, None

        if final_src == tmp:
            # 先原子占位 .part 目录, 填完再整体改名; 中断不会留下被误判为"已完成"的半成品
            part_dir, final_dir = _claim_part_dir(out_root, target_name)
            try:
                for e in os.listdir(tmp):
                    shutil.move(os.path.join(tmp, e), os.path.join(part_dir, e))
                target_name = _commit_part_dir(out_root, target_name, part_dir, final_dir)
            except Exception:
                shutil.rmtree(part_dir, ignore_errors=True)
                raise
        else:
            os.makedirs(out_root, exist_ok=True)
            target_name = _rename_into_out(final_src, out_root, target_name)

        return base, target_name, None
    except Exception as exc:
        return base, None, f"{type(exc).__name__}: {exc}"
    finally:
        if os.path.isdir(tmp):
            shutil.rmtree(tmp, ignore_errors=True)


def process_all(source, out_root, password=None, workers=4, progress=None,
                should_stop=None):
    """
    批量处理源目录下所有压缩包。
    progress(done, total, message) 可选; should_stop() 返回 True 则提前停止。
    返回 (完成数, 跳过数, 失败列表)。
    """
    archives = sorted(_walk_files(source))
    archives = [a for a in archives if detect_or_fallback(a) is not None]
    if not archives:
        raise ValueError(f"源目录里没找到可识别的压缩包: {source}")
    os.makedirs(out_root, exist_ok=True)

    from concurrent.futures import ProcessPoolExecutor, ThreadPoolExecutor, as_completed

    if workers and workers > 1:
        pool = ProcessPoolExecutor(max_workers=workers)
    else:
        pool = ThreadPoolExecutor(max_workers=1)

    ok = skipped = 0
    failed = []
    try:
        futs = {pool.submit(process_one, a, out_root, password): a for a in archives}
        total = len(archives)
        done = 0
        for fut in as_completed(futs):
            if should_stop is not None and should_stop():
                # 取消剩余任务
                for f in futs:
                    f.cancel()
                pool.shutdown(wait=False, cancel_futures=True)
                if progress:
                    progress(done, total, "[已停止] 用户中断, 剩余任务已取消(已完成的可重跑续传)")
                break
            done += 1
            src = futs[fut]
            try:
                base, target, err = fut.result()
            except Exception as exc:
                base, target, err = os.path.basename(src), None, f"{type(exc).__name__}: {exc}"
            if err:
                failed.append((base, err))
                if progress:
                    progress(done, total, f"[失败] {base} -> {err}")
            elif target is None:
                skipped += 1
                if progress:
                    progress(done, total, f"[跳过] {base} (已存在)")
            else:
                ok += 1
                if progress:
                    progress(done, total, f"[完成] {base} -> {target}")
    finally:
        pool.shutdown(wait=True)
    return ok, skipped, failed
