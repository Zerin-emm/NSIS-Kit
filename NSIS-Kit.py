#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
NSIS-Kit —— NSIS 安装包定位 / 解包 / 脚本编码还原

定位：探测 EF BE AD DE + "NullsoftInst" 签名，解析 28 字节 firstheader，
      算出该切哪一段；不解析 LZMA、不碰 solid 流。
解包：交给 7z.exe.exe（完整版，extra 的 7za 不含 NSIS 处理器）。
还原：7z 对 Unicode false 的包做"原始 ANSI 字节透传"写进 UTF-8 文件，
      这里按 "; LANG: <id>" 分段、用 Win32 GetLocaleInfoW 查每段 ANSI
      codepage，重新解码为真正的 UTF-8。

用法：
    NSIS-Kit probe   <pkg>                 只分析头部，输出 JSON
    NSIS-Kit extract <pkg> [-o DIR]        解包 + 修编码 + 写报告
    NSIS-Kit fixenc  <[NSIS].nsi> [-o FILE] 只修脚本编码
    NSIS-Kit selftest                      自检（合成头 + 7z.exe 可用性）
"""
from __future__ import annotations

import argparse
import ctypes
import hashlib
import json
import os
import re
import shutil
import struct
import subprocess
import sys
import tempfile
from pathlib import Path

# ---------------------------------------------------------------- 常量

SIG_MAGIC = b"\xef\xbe\xad\xde"
SIG_TEXT = b"NullsoftInst"
SIG_LEN = 16                      # EF BE AD DE + "NullsoftInst"
HEADER_LEN = 4 + SIG_LEN + 4 + 4  # flags + sig + headerSize + arcSize = 28
ARC_OFF_IN_SLICE = HEADER_LEN - 4  # 切片内 arcSize 字段的偏移（24）
NSI_NAME = "[NSIS].nsi"
SCAN_CHUNK = 8 << 20              # 8 MB 分块扫描
SANE_HEADER_MAX = 16 << 20        # headerSize 上限 16 MB

LANG_RE = re.compile(rb"^; LANG: (\d+)", re.M)

# ---------------------------------------------------------------- 状态机
# 设计原则：B/C 层不做“尽力兼容”，而是给出可判定状态 + 机器可执行的下一步。
# status 是给 agent 分支用的，next_steps 是给它照着做的。

ST_OK = "OK"
ST_OK_PARTIAL = "OK_PARTIAL"                      # 解出来了，但 7z.exe 有告警 / 有可疑行
ST_NOT_NSIS = "BLOCKED_NOT_NSIS"                  # 不是 NSIS（Inno/WiX/MSI/InstallShield…）
ST_SIG_MISSING = "BLOCKED_SIGNATURE_MISSING"      # 找不到签名，但疑似 NSIS
ST_SIG_DAMAGED = "BLOCKED_SIGNATURE_DAMAGED"      # 签名在，头字段被改坏
ST_DATA_INVALID = "BLOCKED_DATA_INVALID"          # 头看着合理，数据块不是合法 NSIS

EXIT_CODES = {
    ST_OK: 0,
    ST_OK_PARTIAL: 0,
    ST_NOT_NSIS: 2,
    ST_SIG_MISSING: 3,
    ST_SIG_DAMAGED: 4,
    ST_DATA_INVALID: 5,
}


def looks_like_nsis(path: Path) -> dict:
    """没扫到签名时，判断“是不是被抹了签名的 NSIS”。

    依据：PE 段名 .ndata（NSIS stub 标志）、字符串里的 Nullsoft 痕迹、
    PE 末尾存在大块 overlay（安装数据通常挂在 PE 后面）。
    """
    ev = {"ndata_section": False, "nullsoft_strings": 0, "has_overlay": False,
          "pe_sections": [], "overlay_size": 0}
    try:
        data = path.read_bytes()[:4 << 20]
    except OSError:
        return ev
    if data[:2] != b"MZ" or len(data) < 0x40:
        return ev
    try:
        pe = struct.unpack_from("<I", data, 0x3C)[0]
        if data[pe:pe + 4] != b"PE\0\0":
            return ev
        nsec = struct.unpack_from("<H", data, pe + 6)[0]
        optsz = struct.unpack_from("<H", data, pe + 20)[0]
        sec = pe + 24 + optsz
        for i in range(min(nsec, 96)):
            off = sec + i * 40
            name = data[off:off + 8].rstrip(b"\0").decode("latin-1", "replace")
            rawsize = struct.unpack_from("<I", data, off + 16)[0]
            rawptr = struct.unpack_from("<I", data, off + 20)[0]
            ev["pe_sections"].append(name)
            if name == ".ndata":
                ev["ndata_section"] = True
            if rawptr and rawsize:
                ev["overlay_size"] = max(ev["overlay_size"], 0)
        # overlay = 最后一个段的 raw 结束位置到文件末尾
        end = 0
        for i in range(min(nsec, 96)):
            off = sec + i * 40
            rawsize = struct.unpack_from("<I", data, off + 16)[0]
            rawptr = struct.unpack_from("<I", data, off + 20)[0]
            end = max(end, rawptr + rawsize)
        size = path.stat().st_size
        ev["has_overlay"] = size > end + 4096
        ev["overlay_size"] = max(0, size - end)
    except Exception:
        pass
    ev["nullsoft_strings"] = data.count(b"Nullsoft") + data.count(b"NSIS")
    return ev


def build_next_steps(status: str, ctx: dict) -> list[dict]:
    """给 agent 的可执行指引。auto=True 表示 agent 可直接跑。"""
    pkg = ctx.get("pkg", "<PKG>")
    steps: list[dict] = []

    if status == ST_OK:
        return [{
            "auto": True, "action": "直接使用解包结果",
            "command": f'type "{ctx.get("out", "<OUT>")}\\report.json"',
            "why": "已完整解包，脚本编码已还原",
            "expected": "report.json 中 status=OK，encoding.action 非 suspect",
        }]

    if status == ST_OK_PARTIAL:
        steps.append({
            "auto": True, "action": "确认缺失/可疑的具体条目",
            "command": f'"{ctx.get("sevenzip", "7z.exe")}" l -slt "{pkg}"',
            "why": "7z.exe 有告警（Unexpected end of archive / Data Error），说明包不完整或尾部被截",
            "expected": "对比列表里的文件名与 files\\ 目录实际内容，找出缺哪个",
        })
        if ctx.get("suspect_lines"):
            steps.append({
                "auto": False, "action": f"人工核对 {ctx['suspect_lines']} 行可疑脚本",
                "command": f'findstr /n "? " "{ctx.get("fixed_nsi", "<OUT>\\[NSIS].utf8.nsi")}"',
                "why": "这些行的原始 ANSI 字节在 7z 输出阶段已损坏，无法自动还原",
                "expected": "对照同版本官方脚本或反编译其它语言段推断原文",
            })
        steps.append({
            "auto": False, "action": "必要时换源重取",
            "command": "",
            "why": "若缺的是关键载荷，说明原始安装包本身有问题",
            "expected": "重新下载并核对 SHA256",
        })
        return steps

    if status == ST_NOT_NSIS:
        steps.append({
            "auto": True, "action": "确认真实打包器",
            "command": f'"{ctx.get("sevenzip", "7z.exe")}" l -slt "{pkg}"',
            "why": "probe 未命中 NSIS 签名，需要先确认它到底是什么",
            "expected": "看 Type= 字段：PE / 7z / Rar / Cab / Msi …",
        })
        steps.append({
            "auto": False, "action": "按真实类型换工具",
            "command": "",
            "why": "NSIS-Kit 只处理 NSIS；其它打包器有各自的专用工具",
            "expected": "Inno Setup→innounp；MSI→msiexec /a；InstallShield→isunpack；WiX→dark",
        })
        return steps

    if status == ST_SIG_MISSING:
        ev = ctx.get("evidence", {})
        if ev.get("ndata_section") or ev.get("nullsoft_strings", 0) > 0:
            steps.append({
                "auto": False,
                "action": "判定为「NSIS 但签名被抹」，需要头重建（当前未实现）",
                "command": f'"{ctx.get("sevenzip", "7z.exe")}" l -slt "{pkg}"',
                "why": f"检测到 NSIS 特征：.ndata 段={ev.get('ndata_section')}、"
                       f"Nullsoft/NSIS 字符串={ev.get('nullsoft_strings')}，但签名扫描失败",
                "expected": "用不变量（headerSize 20–300KB、arcSize≈文件剩余、flags 低位）反推 28 字节头位置",
            })
            steps.append({
                "auto": True, "action": "先试全文件深度扫描（签名可能在很后面）",
                "command": f'NSIS-Kit probe "{pkg}" --deep --hash',
                "why": "默认只扫前 64MB",
                "expected": "若命中则照常 extract",
            })
        else:
            steps.append({
                "auto": True, "action": "全文件深度扫描，排除签名在尾部的可能",
                "command": f'NSIS-Kit probe "{pkg}" --deep',
                "why": "默认只扫前 64MB",
                "expected": "found=True 则继续 extract",
            })
            steps.append({
                "auto": False, "action": "判定是否为二次封装（SFX/自解压）",
                "command": f'"{ctx.get("sevenzip", "7z.exe")}" l "{pkg}"',
                "why": "外层不是 NSIS 时，签名可能在内层载荷里",
                "expected": "先剥外层，再对内层跑本工具",
            })
        return steps

    if status == ST_SIG_DAMAGED:
        steps.append({
            "auto": True, "action": "先试 7z.exe 直读（部分头字段错误它仍能容错）",
            "command": f'"{ctx.get("sevenzip", "7z.exe")}" l -slt "{pkg}"',
            "why": "sane 检查只是保守估计，7z 自己的判定更权威",
            "expected": "Type=Nsis 则可直接 extract；否则进入下一步",
        })
        steps.append({
            "auto": False,
            "action": "按不变量重建 28 字节头（未实现，需人工/脚本）",
            "command": "",
            "why": f"头字段不合理：headerSize={ctx.get('header_size')}、"
                   f"arcSize={ctx.get('arc_size')}、flags=0x{(ctx.get('flags') or 0):08X}",
            "expected": "修正 headerSize/arcSize/flags 后重新切片再喂 7z.exe",
        })
        return steps

    if status == ST_DATA_INVALID:
        steps.append({
            "auto": True, "action": "先确认 7z 认为它是什么",
            "command": f'"{ctx.get("sevenzip", "7z.exe")}" l -slt "{pkg}"',
            "why": "签名与头字段都合理，但 7z.exe 拒绝打开，说明数据块本身不是合法 NSIS",
            "expected": "Type 若为 PE，说明 7z 把它当普通 PE；若为其它，按该类型处理",
        })
        steps.append({
            "auto": True, "action": "切出数据段后单独验证",
            "command": f'NSIS-Kit probe "{pkg}" --deep',
            "why": "排除“原文件尾部有额外数据干扰识别”的可能",
            "expected": "slice 区间明确后，用 7z.exe 对切片单独 l",
        })
        steps.append({
            "auto": False,
            "action": "若怀疑头字段被人为改过，按不变量修正后重切",
            "command": "",
            "why": "headerSize 落在合理区间但 7z.exe 解头失败时，常见于魔改：把 headerSize/arcSize 改成首块偏移或文件长度",
            "expected": "试 headerSize ∈ {首块偏移, 字符串表偏移}，arcSize ∈ {文件剩余, 28+首块}，逐个重切验证",
        })
        steps.append({
            "auto": False, "action": "判定是否二次处理/加密",
            "command": "",
            "why": "这类包（如 uuyc_4.32.0）签名在但内容不可解，可能是内嵌的另一个安装器或包本身损坏",
            "expected": "保留样本，交给针对性分析；别在本工具上继续加特判",
        })
        return steps

    return steps


def _stdout_utf8() -> None:
    for s in (sys.stdout, sys.stderr):
        try:
            s.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass


# ---------------------------------------------------------------- codepage

_ANSI_CACHE: dict[int, int] = {}


def ansi_codepage(langid: int, default: int = 1252) -> int:
    """Win32 GetLocaleInfoW(LOCALE_IDEFAULTANSICODEPAGE)，失败回退 default。"""
    if langid in _ANSI_CACHE:
        return _ANSI_CACHE[langid]
    cp = default
    try:
        buf = ctypes.create_unicode_buffer(16)
        # 0x1004 = LOCALE_IDEFAULTANSICODEPAGE
        n = ctypes.windll.kernel32.GetLocaleInfoW(int(langid), 0x1004, buf, 16)
        if n and buf.value.isdigit():
            cp = int(buf.value)
    except Exception:
        pass
    _ANSI_CACHE[langid] = cp
    return cp


# ---------------------------------------------------------------- probe

def probe(path: Path, deep: bool = False) -> dict:
    """扫描 NSIS firstheader，返回定位信息。不改文件。"""
    size = path.stat().st_size
    limit = size if deep else min(size, 64 << 20)

    info = {
        "path": str(path),
        "size": size,
        "sha256": None,
        "found": False,
        "sig_offset": None,
        "flags_offset": None,
        "pe_overlay": False,
        "is_pe": False,
        "flags": None,
        "header_size": None,
        "arc_size": None,
        "compressed": None,
        "first_block_size": None,
        "slice": None,
        "candidates": [],
    }

    with path.open("rb") as fh:
        # 只读前 2 字节判 PE
        head2 = fh.read(2)
        info["is_pe"] = head2 == b"MZ"
        fh.seek(0)

        buf = fh.read(limit)
        pos = 0
        while True:
            p = buf.find(SIG_MAGIC, pos)
            if p < 0:
                break
            pos = p + 1
            if buf[p:p + SIG_LEN] != SIG_MAGIC + SIG_TEXT:
                continue
            if p < 4 or p + 24 > len(buf):
                continue
            flags = struct.unpack_from("<I", buf, p - 4)[0]
            hsize = struct.unpack_from("<I", buf, p + 16)[0]
            asize = struct.unpack_from("<I", buf, p + 20)[0]
            first = struct.unpack_from("<I", buf, p + 24)[0] if p + 28 <= len(buf) else 0
            start = p - 4
            tail = size - start
            sane = (
                4 <= hsize <= SANE_HEADER_MAX
                and HEADER_LEN < asize <= tail + (1 << 20)  # 容忍少量尾部填充
            )
            cand = {
                "flags_offset": start,
                "header_size": hsize,
                "arc_size": asize,
                "compressed": bool(first & 0x80000000),
                "sane": sane,
            }
            info["candidates"].append(cand)
            if not sane or info["found"]:
                continue
            info.update(
                found=True,
                sig_offset=p,
                flags_offset=start,
                pe_overlay=bool(info["is_pe"] and start > 0),
                flags=flags,
                header_size=hsize,
                arc_size=asize,
                compressed=bool(first & 0x80000000),
                first_block_size=first & 0x7FFFFFFF,
                slice=[start, min(start + HEADER_LEN + asize, size)],
            )

    # 未命中且没扫全 -> 提示可以 --deep
    if not info["found"] and limit < size:
        info["hint"] = "前 64MB 未命中，可加 -d/--deep 全文件扫描"
    return info


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def slice_payload(pkg: Path, info: dict, dst: Path, fix_arc: bool = False) -> Path:
    """把 [flags_offset, +28+arcSize) 切出来，得到可喂 7z.exe 的裸流。

    fix_arc=True 时，若 arcSize 声明长度超过文件实际剩余，
    把切片头部里的 arcSize 改写成实际长度（应对下载不完整/尾部被截）。
    """
    start, end = info["slice"]
    size = pkg.stat().st_size
    real_end = min(end, size)
    dst.parent.mkdir(parents=True, exist_ok=True)

    with pkg.open("rb") as src, dst.open("wb") as out:
        src.seek(start)
        remain = real_end - start
        while remain > 0:
            chunk = src.read(min(4 << 20, remain))
            if not chunk:
                break
            out.write(chunk)
            remain -= len(chunk)

    if fix_arc:
        actual = dst.stat().st_size - HEADER_LEN
        if actual > 0:
            with dst.open("r+b") as fh:
                fh.seek(ARC_OFF_IN_SLICE)
                fh.write(struct.pack("<I", actual))
    return dst


# ---------------------------------------------------------------- 7z.exe

def find_7z() -> Path:
    env = os.environ.get("NSIS_KIT_7ZZ")
    cands = []
    if env:
        cands.append(Path(env))
    here = Path(__file__).resolve().parent
    # 官方形态优先：7z.exe（需同目录 7z.dll）；7zz.exe 仅作兼容回退（源码构建，非官方）
    cands += [here / "bin" / "7z.exe", here / "bin" / "7zz.exe"]
    for c in cands:
        if c.is_file():
            return c
    for name in ("7z.exe", "7zz.exe"):
        w = shutil.which(name)
        if w:
            return Path(w)
    raise SystemExit(
        "找不到 7z.exe。\n"
        "  · 官方形态：NSIS-Kit\\bin\\7z.exe + 7z.dll（7-Zip 安装器解出）\n"
        "  · 注意：extra 包的 7za.exe 不含 NSIS 处理器，不能用\n"
        "  · 或用环境变量 NSIS_KIT_7ZZ 指定可执行文件路径"
    )


def run_7z(args: list[str], timeout: int = 3600) -> subprocess.CompletedProcess:
    zz = find_7z()
    return subprocess.run(
        [str(zz), *args],
        capture_output=True,
        timeout=timeout,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )


def sevenzip_version() -> str:
    """返回形如 '7-Zip 26.06 ... [7z.exe]'，便于在报告里核对用的是哪个引擎。"""
    try:
        zz = find_7z()
        r = run_7z([], timeout=30)
        text = (r.stdout + r.stderr).decode("utf-8", "replace").strip()
        first = text.splitlines()[0] if text else ""
        return f"{first}  [{zz.name}]"
    except Exception as e:
        return f"<无法调用 7z: {e}>"


def is_nsis(target: Path) -> bool:
    r = run_7z(["l", "-slt", str(target)], timeout=180)
    text = (r.stdout + r.stderr).decode("utf-8", "replace")
    return "Type = Nsis" in text


def list_nsis(target: Path) -> str:
    r = run_7z(["l", "-slt", str(target)], timeout=180)
    return (r.stdout + r.stderr).decode("utf-8", "replace")


# ---------------------------------------------------------------- fixenc

def _text_ratio(text: str) -> float:
    """非 ASCII 字符里落在「正常文字区」的比例：汉字、假名、谚文、CJK 标点、全角。"""
    non_ascii = [ch for ch in text if ord(ch) >= 0x80]
    if not non_ascii:
        return 1.0

    def ok(ch: str) -> bool:
        o = ord(ch)
        return (
            0x4E00 <= o <= 0x9FFF      # CJK 统一表意
            or 0x3400 <= o <= 0x4DBF   # 扩展 A
            or 0x3040 <= o <= 0x30FF   # 平假名 / 片假名
            or 0xAC00 <= o <= 0xD7AF   # 谚文
            or 0x3000 <= o <= 0x303F   # CJK 标点
            or 0xFF01 <= o <= 0xFF60   # 全角 ASCII
        )

    return sum(1 for ch in non_ascii if ok(ch)) / len(non_ascii)


def _decode_line(seg: bytes, cur_cp: int, cp_order: list[int]) -> tuple[str, int, int, bool]:
    """返回 (text, cp, 替换符数, 是否可疑)。

    规则：先用该行所属 LANG 段的 codepage。
      - 干净解出 -> 用它
      - 有替换符 -> 只接受「能严格解出且文字区占比合理」的备选
      - 都不行 -> 保留首选结果并标可疑（换 codepage 只会得到另一种乱码）
    """
    text = seg.decode(f"cp{cur_cp}", "replace")
    bad = text.count("\ufffd")
    if bad == 0:
        return text, cur_cp, 0, False

    for cp in cp_order:
        if cp == cur_cp:
            continue
        try:
            alt = seg.decode(f"cp{cp}")
        except UnicodeDecodeError:
            continue
        if _text_ratio(alt) >= 0.5:
            return alt, cp, 0, False

    return text, cur_cp, bad, True


def fix_encoding(raw: bytes) -> tuple[bytes, dict]:
    """把 7z 输出的 .nsi 里被透传的 ANSI 字节还原成 UTF-8。

    要点：Unicode false 的包，字符串字节编码是**编译器所在地的 ANSI 代码页**，
    并不随 LangString 的 LangID 走；同一个 LANG 段里混着 GBK 和 Big5 是常态
    （WPS 官方包就是这样）。所以按行探测，用该行所在 LANG 段的 codepage 作为
    首选、其余候选作兜底。
    """
    stats = {
        "unicode_flag": None,
        "action": None,
        "lang_sections": [],
        "codepages": [],
        "lines_by_codepage": {},
        "replaced_chars": 0,
        "non_ascii_bytes": sum(1 for b in raw if b >= 0x80),
    }
    head = raw[:800]
    if b"Unicode true" in head:
        stats["unicode_flag"] = True
        stats["action"] = "skipped (already UTF-8)"
        return raw, stats

    stats["unicode_flag"] = False
    marks = [(m.start(), int(m.group(1))) for m in LANG_RE.finditer(raw)]
    stats["lang_sections"] = [lid for _, lid in marks]

    section_cp = {pos: ansi_codepage(lid) for pos, lid in marks}
    seg_cps: list[int] = []
    for _, lid in marks:
        cp = ansi_codepage(lid)
        if cp not in seg_cps:
            seg_cps.append(cp)
    # CP932/CP949 合法字节空间过大，会「假成功」，永远排到最后
    seg_cps.sort(key=lambda c: c in (932, 949))
    cp_order = list(seg_cps)
    for cp in (936, 950, 1252, 1250, 932, 949):
        if cp not in cp_order:
            cp_order.append(cp)
    stats["codepages"] = cp_order

    lines = raw.splitlines(keepends=True)
    out = bytearray()
    off = 0
    mi = 0
    cur_cp = cp_order[0] if cp_order else 1252
    chosen: dict[str, int] = {}
    suspects: list[dict] = []

    for lineno, line in enumerate(lines, 1):
        while mi < len(marks) and marks[mi][0] <= off:
            cur_cp = section_cp[marks[mi][0]]
            mi += 1

        if not any(b >= 0x80 for b in line):
            out += line
        else:
            text, cp, bad, suspect = _decode_line(line, cur_cp, cp_order)
            stats["replaced_chars"] += bad
            chosen[str(cp)] = chosen.get(str(cp), 0) + 1
            out += text.encode("utf-8")
            if suspect:
                suspects.append({
                    "line": lineno,
                    "cp": cp,
                    "text_ratio": round(_text_ratio(text), 3),
                    "text": text.strip()[:120],
                })
        off += len(line)

    stats["lines_by_codepage"] = chosen
    stats["suspect_lines"] = suspects[:50]
    stats["suspect_count"] = len(suspects)
    stats["action"] = "decoded per line (LANG-section cp first, CP932/949 demoted)"
    return bytes(out), stats


def find_nsi(root: Path) -> Path | None:
    # 注意：[NSIS].nsi 里的方括号会被 glob 当字符类，必须按名字比较
    for p in root.rglob("*"):
        if p.is_file() and p.name == NSI_NAME:
            return p
    return None


# ---------------------------------------------------------------- commands

def _print_summary(report: dict) -> None:
    st = report["status"]
    info = report.get("probe") or {}
    print(f"[NSIS-Kit] 状态   : {st}")
    if info.get("found"):
        print(f"[NSIS-Kit] 头信息 : flags=0x{info['flags']:08X} header={info['header_size']} "
              f"arc={info['arc_size']} compressed={info['compressed']}")
    if report.get("strategy"):
        print(f"[NSIS-Kit] 策略   : {report['strategy']}")
    if report.get("extracted_files") is not None:
        print(f"[NSIS-Kit] 文件   : {report['extracted_files']} 个 -> {report.get('files_dir', '')}")
    if report.get("encoding"):
        e = report["encoding"]
        print(f"[NSIS-Kit] 脚本   : {e['action']}；codepage={e['codepages']}")
        if e.get("suspect_count"):
            print(f"[NSIS-Kit] 警告   : {e['suspect_count']} 行无法自动还原，见 next_steps")
    for s in report.get("next_steps", [])[:3]:
        tag = "可自动" if s.get("auto") else "需人工"
        print(f"[NSIS-Kit] 下一步 [{tag}] {s['action']}")
        if s.get("command"):
            print(f"            {s['command']}")
    print(f"[NSIS-Kit] 报告   : {report.get('report_path', '')}")


def cmd_probe(args) -> int:
    pkg = Path(args.pkg).expanduser()
    if not pkg.is_file():
        print(f"[NSIS-Kit] 文件不存在：{pkg}", file=sys.stderr)
        return 2

    info = probe(pkg, deep=args.deep)
    info["sha256"] = sha256_file(pkg) if args.hash else None

    ctx = {"pkg": str(pkg), "sevenzip": str(find_7z()),
           "header_size": info.get("header_size"), "arc_size": info.get("arc_size"),
           "flags": info.get("flags")}

    if info["found"]:
        main = next((c for c in info["candidates"] if c["sane"]), None)
        info["status"] = ST_OK if main else ST_SIG_DAMAGED
        info["next_steps"] = build_next_steps(info["status"], ctx)
    else:
        ev = looks_like_nsis(pkg)
        info["evidence"] = ev
        nsis_like = ev["ndata_section"] or ev["nullsoft_strings"] > 0
        info["status"] = ST_SIG_MISSING if nsis_like else ST_NOT_NSIS
        info["next_steps"] = build_next_steps(info["status"], {**ctx, "evidence": ev})

    if args.json:
        print(json.dumps(info, ensure_ascii=False, indent=2))
    else:
        print(f"status : {info['status']}")
        print(f"found  : {info['found']}   is_pe: {info['is_pe']}   overlay: {info['pe_overlay']}")
        if info["found"]:
            print(f"flags  : 0x{info['flags']:08X}   header: {info['header_size']}   "
                  f"arc: {info['arc_size']}   compressed: {info['compressed']}")
            print(f"slice  : {info['slice']}")
        else:
            ev = info.get("evidence") or {}
            print(f"evidence: .ndata={ev.get('ndata_section')} "
                  f"nullsoft={ev.get('nullsoft_strings')} overlay={ev.get('has_overlay')}")
        for s in info["next_steps"][:3]:
            tag = "可自动" if s.get("auto") else "需人工"
            print(f"下一步 [{tag}] {s['action']}")
            if s.get("command"):
                print(f"        {s['command']}")

    return EXIT_CODES.get(info["status"], 1)


def cmd_extract(args) -> int:
    pkg = Path(args.pkg).expanduser()
    if not pkg.is_file():
        print(f"[NSIS-Kit] 文件不存在：{pkg}", file=sys.stderr)
        return 2

    out_root = Path(args.out).expanduser() if args.out else pkg.parent / f"{pkg.stem}.unpacked"
    work = out_root / "_work"
    files_dir = out_root / "files"
    out_root.mkdir(parents=True, exist_ok=True)

    report = {
        "tool": "NSIS-Kit",
        "sevenzip": sevenzip_version(),
        "package": {"path": str(pkg), "size": pkg.stat().st_size, "sha256": sha256_file(pkg)},
        "probe": None,
        "status": None,
        "strategy": None,
        "sl": None,
        "extracted_files": None,
        "files_dir": str(files_dir),
        "nsi": None,
        "encoding": None,
        "next_steps": [],
        "report_path": str(out_root / "report.json"),
    }

    info = probe(pkg, deep=args.deep)
    report["probe"] = info

    def finish(status: str, extra: dict | None = None) -> int:
        report["status"] = status
        report["ok"] = status in (ST_OK, ST_OK_PARTIAL)
        ctx = {
            "pkg": str(pkg), "sevenzip": str(find_7z()), "out": str(out_root),
            "header_size": info.get("header_size"), "arc_size": info.get("arc_size"),
            "flags": info.get("flags"),
            "suspect_lines": (report.get("encoding") or {}).get("suspect_count", 0),
            "fixed_nsi": (report.get("nsi") or {}).get("fixed", ""),
        }
        if extra:
            ctx.update(extra)
        report["next_steps"] = build_next_steps(status, ctx)
        Path(report["report_path"]).write_text(
            json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
        if args.json:
            print(json.dumps(report, ensure_ascii=False, indent=2))
        else:
            _print_summary(report)
        return EXIT_CODES.get(status, 1)

    # ---- 定位失败 ----
    if not info["found"]:
        ev = looks_like_nsis(pkg)
        report["evidence"] = ev
        nsis_like = ev["ndata_section"] or ev["nullsoft_strings"] > 0
        return finish(ST_SIG_MISSING if nsis_like else ST_NOT_NSIS, {"evidence": ev})

    # ---- 头字段不合理 ----
    if not any(c["sane"] for c in info["candidates"]):
        return finish(ST_SIG_DAMAGED)

    # ---- 解包：direct → sliced → sliced+arc_cut 逐级回退 ----
    # 注意：7z.exe 对截断包可能仍能 l（宽容），但 x 会失败，所以要按 x 的结果回退。
    def try_extract(target: Path) -> tuple[int, str, int]:
        if files_dir.exists():
            shutil.rmtree(files_dir, ignore_errors=True)
        files_dir.mkdir(parents=True, exist_ok=True)
        rr = run_7z(["x", "-y", f"-o{files_dir}", str(target)])
        txt = (rr.stdout + rr.stderr).decode("utf-8", "replace")
        n = sum(1 for p in files_dir.rglob("*") if p.is_file())
        # rc=2 可能是「部分子项出错但其余已解出」，只要出文件就算成功（后续判 partial）
        return rr.returncode, txt, n

    def succeeded(rc: int, n: int) -> bool:
        return rc in (0, 1) or (rc == 2 and n > 0)

    done = False
    out_txt = ""
    count = 0
    if is_nsis(pkg):
        rc, out_txt, count = try_extract(pkg)
        if succeeded(rc, count):
            report["strategy"] = "direct (7zz 直接识别)"
            done = True

    if not done:
        target = slice_payload(pkg, info, work / "payload.nsis.bin")
        if is_nsis(target):
            rc, out_txt, count = try_extract(target)
            if succeeded(rc, count):
                report["strategy"] = "sliced (切出裸 NSIS 流)"
                done = True
        if not done:
            target = slice_payload(pkg, info, work / "payload.arccut.bin", fix_arc=True)
            if is_nsis(target):
                rc, out_txt, count = try_extract(target)
                if succeeded(rc, count):
                    report["strategy"] = "sliced+arc_cut (arcSize 按实际长度修正)"
                    done = True

    if not done:
        report["sevenzip_error"] = out_txt[-1500:]
        return finish(ST_DATA_INVALID)

    report["extracted_files"] = sum(1 for p in files_dir.rglob("*") if p.is_file())
    # 只有真正有害的告警才算 partial；"data after the end of archive" 这类无害提示忽略
    HARMFUL = ("Unexpected end", "Data Error", "Headers Error", "CRC Failed", "Cannot open")
    harmful = [k for k in HARMFUL if k in out_txt]
    warned = bool(harmful)
    if warned:
        report["sevenzip_warnings"] = harmful

    # ---- 脚本 + 编码 ----
    nsi = find_nsi(files_dir)
    if nsi:
        raw = nsi.read_bytes()
        fixed, enc = fix_encoding(raw)
        dst = out_root / (nsi.stem + ".utf8.nsi")
        if enc["action"].startswith("skipped"):
            shutil.copyfile(nsi, dst)
        else:
            dst.write_bytes(fixed)
        report["nsi"] = {"source": str(nsi), "fixed": str(dst), "bytes": len(raw)}
        report["encoding"] = enc

    partial = warned or bool((report.get("encoding") or {}).get("suspect_count"))
    return finish(ST_OK_PARTIAL if partial else ST_OK)


def cmd_fixenc(args) -> int:
    src = Path(args.nsi).expanduser()
    if not src.is_file():
        print(f"[NSIS-Kit] 文件不存在：{src}", file=sys.stderr)
        return 2
    raw = src.read_bytes()
    fixed, stats = fix_encoding(raw)
    dst = Path(args.out).expanduser() if args.out else src.with_suffix(".utf8.nsi")
    dst.write_bytes(fixed)
    print(json.dumps(stats, ensure_ascii=False, indent=2))
    print(f"[NSIS-Kit] 已写出：{dst}")
    if stats.get("suspect_count"):
        print(f"[NSIS-Kit] 警告：{stats['suspect_count']} 行原始字节在 7z 输出阶段已损坏，无法自动还原：")
        for s in stats["suspect_lines"][:5]:
            print(f"    L{s['line']} (cp{s['cp']}): {s['text'][:80]}")
    return 0


def cmd_selftest(args) -> int:
    ok = True
    print("[selftest] 7z:", sevenzip_version())

    # 1) 合成一个合法 firstheader，验证 probe 的解析
    hsize, asize = 0x1234, 0x4000
    blob = (
        b"MZ" + b"\x00" * 62                                  # 假 PE 头
        + struct.pack("<I", 0)                               # flags
        + SIG_MAGIC + SIG_TEXT                               # 16B 签名
        + struct.pack("<I", hsize)                           # headerSize
        + struct.pack("<I", asize)                           # arcSize
        + struct.pack("<I", 0x80000100)                      # 首块：压缩 + size 0x100
        + b"\xAA" * (asize - 4)                              # 填充到 arcSize
    )
    with tempfile.TemporaryDirectory() as td:
        p = Path(td) / "synthetic.exe"
        p.write_bytes(blob)
        info = probe(p)
        checks = [
            ("found", info["found"] is True),
            ("is_pe", info["is_pe"] is True),
            ("pe_overlay", info["pe_overlay"] is True),
            ("header_size", info["header_size"] == hsize),
            ("arc_size", info["arc_size"] == asize),
            ("compressed", info["compressed"] is True),
            ("first_block_size", info["first_block_size"] == 0x100),
            ("slice", info["slice"] == [64, 64 + HEADER_LEN + asize]),
        ]
        for name, passed in checks:
            print(f"  [{'PASS' if passed else 'FAIL'}] {name}")
            ok &= passed

        # 2) 编码还原：造一段 CP950 的 "安裝"
        raw = b'LangString LSTR_1 1028 "$(LSTR_2) \xa6\x77\xb8\xcb"\r\n'
        fixed, stats = fix_encoding(b"Unicode false\r\n; LANG: 1028\r\n" + raw)
        good = "安裝" in fixed.decode("utf-8")
        print(f"  [{'PASS' if good else 'FAIL'}] fixenc CP950 -> UTF-8  (cp={stats['codepages']})")
        ok &= good

    print("[selftest]", "全部通过" if ok else "有失败项")
    return 0 if ok else 1


# ---------------------------------------------------------------- main

def main(argv: list[str]) -> int:
    _stdout_utf8()
    ap = argparse.ArgumentParser(prog="NSIS-Kit", description="NSIS 安装包定位/解包/脚本编码还原")
    sub = ap.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("probe", help="只分析头部，输出 JSON")
    p.add_argument("pkg")
    p.add_argument("-d", "--deep", action="store_true", help="全文件扫描（默认只扫前 64MB）")
    p.add_argument("--hash", action="store_true", help="附带 SHA256（大包会慢）")
    p.add_argument("--json", action="store_true", help="stdout 只输出 JSON（给 agent 用）")
    p.set_defaults(func=cmd_probe)

    e = sub.add_parser("extract", help="解包 + 修编码 + 写报告")
    e.add_argument("pkg")
    e.add_argument("-o", "--out", help="输出目录（默认 <包名>.unpacked）")
    e.add_argument("-d", "--deep", action="store_true")
    e.add_argument("--json", action="store_true", help="stdout 只输出 JSON（给 agent 用）")
    e.set_defaults(func=cmd_extract)

    f = sub.add_parser("fixenc", help="只修 .nsi 编码")
    f.add_argument("nsi")
    f.add_argument("-o", "--out")
    f.set_defaults(func=cmd_fixenc)

    s = sub.add_parser("selftest", help="自检")
    s.set_defaults(func=cmd_selftest)

    args = ap.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
