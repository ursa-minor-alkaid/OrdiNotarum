#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
caption_images.py —— 图片配文（ordinotarum-caption 功能）

功能：
    扫描 markdown 笔记中的图片引用（<img src> 与 ![alt](src) 两种语法），
    批量调用 OpenAI 兼容视觉接口，为每张图片生成简洁描述（默认 2~3 句），
    写回笔记中图片行的紧下方。只插入描述，不改动任何既有内容。

    - 系统提示词在 TOML 配置 [prompt] system 中，可直接修改
    - 随图发送最近标题链与前后文窗口（[run] context_chars，0 为只发图片）
    - 按图片内容哈希去重：同一图片多处引用只调一次 API
    - jsonl 账本断点续跑：重跑核对描述仍在图片下方则跳过，不重复写入
    - 首次修改前备份原笔记；临时文件 + 原子替换写回

用法：
    <project_root> 指当前 IDE 打开的文件夹（项目根目录），优先取 IDE 提供的工作区环境变量，缺省用当前工作目录。
    python caption_images.py --init-config
        # 默认生成 <project_root>/ai/ordi/caption.toml
    python caption_images.py <笔记.md 或目录> [...] --config "<project_root>/ai/ordi/caption.toml"
    python caption_images.py <笔记.md> --config "<project_root>/ai/ordi/caption.toml" --dry-run
    python caption_images.py <笔记.md> --config "<project_root>/ai/ordi/caption.toml" --limit 5
    python caption_images.py <笔记.md> --config "<project_root>/ai/ordi/caption.toml" --force

选项：
    --config <路径>       TOML 配置路径（省略时读取 <project_root>/ai/ordi/caption.toml，不存在则用内建默认值）
    --init-config [路径]  生成配置模板后退出（默认 <project_root>/ai/ordi/caption.toml，不覆盖已有文件）
    --dry-run             只扫描与分类，输出预览报告；不调 API、不写笔记、不需要密钥
    --limit <N>           本次最多调用 API 的图片数（0 为不限），其余留待下次运行
    --force               忽略账本跳过逻辑，全部重新生成；旧描述原位替换
    --no-auto-install     缺少依赖库时不自动安装
    --install-deps        只安装依赖后退出

密钥配置（只读环境变量，不落盘；环境变量名可在 [api] api_key_env 中修改）：
    [Environment]::SetEnvironmentVariable("OPENAI_API_KEY", "你的密钥", "User")
    重开终端 / Trae 后生效；临时用可写 $env:OPENAI_API_KEY = "你的密钥"

输出：
    - 笔记原位写回：描述以纯文本段落插入图片行下方（空行分隔）
    - {output.dir}/caption_cache.jsonl      账本（断点续跑与防重复写回）
    - {output.dir}/caption-report.txt       运行报告
    - {output.dir}/backup/{名}-{时间戳}.md  修改前备份

退出码：
    0  全部成功（含 --dry-run / --init-config）
    1  用法错误 / 输入文件不存在
    2  配文失败或图片文件缺失（部分失败不中断其他图片）
    3  缺少依赖 / 未配置密钥 / Python 低于 3.11
    4  配置文件读取或解析失败
"""

from __future__ import annotations

import argparse
import asyncio
import base64
import codecs
import copy
import hashlib
import html
import json
import mimetypes
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from urllib.parse import unquote

try:
    import tomllib
except ModuleNotFoundError:
    tomllib = None


# ------------------------------------------------------------
# 常量与默认配置
# ------------------------------------------------------------

PROJECT_ROOT_ENV_VARS = (
    "AI_PROJECT_ROOT",           # 通用手动覆盖，适配未列出的 Agent/IDE
    "CODEBUDDY_PROJECT_DIR",     # CodeBuddy
    "CLAUDE_PROJECT_DIR",        # Claude Code
    "CURSOR_CWD",                # Cursor
    "GEMINI_PROJECT_DIR",        # Gemini CLI
    "VSCODE_CWD",                # VS Code / Copilot / Windsurf 等 VS Code 系
    "IDEA_INITIAL_DIRECTORY",    # JetBrains / JetBrains Copilot
    "OPENCODE_PROJECT_DIR",      # OpenCode
    "QWEN_PROJECT_DIR",          # Qwen Code
    "TRAE_PROJECT_DIR",          # Trae
    "TRAESOLO_WORKSPACE",        # Trae Solo
    "PI_WORKSPACE_DIR",          # Pi
    "PI_PROJECT_DIR",            # Pi
    "WORKSPACE_FOLDER_PATHS",    # Cursor / VS Code MCP，多工作区取第一个
)


def detect_project_root() -> Path:
    for name in PROJECT_ROOT_ENV_VARS:
        raw = str(os.environ.get(name) or "").strip().strip("\"'")
        if not raw:
            continue
        if name == "WORKSPACE_FOLDER_PATHS":
            raw = raw.split(",", 1)[0].strip().strip("\"'")
        if not raw:
            continue
        candidate = Path(raw).expanduser()
        if candidate.is_dir():
            return candidate.resolve()
    return Path.cwd().resolve()


PROJECT_ROOT = detect_project_root()
DEFAULT_CONFIG_PATH = PROJECT_ROOT / "ai" / "ordi" / "caption.toml"

DEFAULT_CONFIG: dict = {
    "api": {
        "base_url": "",
        "api_key_env": "OPENAI_API_KEY",
        "timeout": 120.0,
        "max_retries": 3,
        "backoff_base": 1.5,
        "backoff_cap": 30.0,
    },
    "model": {
        "name": "gpt-4o-mini",
        "temperature": 0.2,
        "max_output_tokens": 4096,
    },
    "prompt": {
        "system": (
            "用中文简洁描述这张课件图片的内容，2~3 句话，说明图中的结构、流程或关键标注。\n"
            "直接输出描述本身，不要前缀、标题、署名或任何生成来源说明。"
        ),
        "system_file": "",
    },
    "run": {
        "max_concurrency": 4,
        "context_chars": 300,
    },
    "output": {
        "dir": "ai/ordinotarum/caption",
        "cache": "caption_cache.jsonl",
        "report": "caption-report.txt",
        "highlight": True,
        "highlight_color": "#e6f4ea",
    },
}

CONFIG_TEMPLATE = '''# caption 配置模板
# 图片配文。只改 [api]、[model]、[prompt]，其余默认值可以直接跑。

# ───────────── 接口与密钥 ─────────────
[api]
base_url = ""                    # 空则用 OpenAI 官方地址；中转或本地模型填完整的 /v1 地址
api_key_env = "OPENAI_API_KEY"   # 只读环境变量，配置文件里不写明文密钥
timeout = 120.0                  # 单次请求超时（秒）
max_retries = 3                  # 429 / 5xx / 超时的重试次数
backoff_base = 1.5               # 指数退避基数：第 n 次重试等 backoff_base 的 n 次方秒
backoff_cap = 30.0               # 单次退避上限（秒）

# ───────────── 模型 ─────────────
[model]
name = "gpt-4o-mini"       # 必须支持图片输入（视觉模型）
temperature = 0.2
max_output_tokens = 4096   # 思考类模型的推理 token 也计入该预算，勿设太小；0 为不传该参数

# ───────────── 系统提示词（可直接修改）─────────────
[prompt]
system = """
用中文简洁描述这张课件图片的内容，2~3 句话，说明图中的结构、流程或关键标注。
直接输出描述本身，不要前缀、标题、署名或任何生成来源说明。
"""
system_file = ""   # 可选：系统提示词文件路径，填了就整份覆盖上面的内联版本

# ───────────── 运行参数 ─────────────
[run]
max_concurrency = 4    # 并发请求数，遇到 429 就往下调
context_chars = 300    # 随图发送的前后文窗口长度（字符），0 为只发图片

# ───────────── 输出 ─────────────
[output]
dir = "ai/ordinotarum/caption"   # 账本、报告、备份所在目录，相对当前工作目录，不存在会自动新建
cache = "caption_cache.jsonl"    # 账本，断点续跑与防重复写回靠它
report = "caption-report.txt"
highlight = true                 # 写回时用 <mark> 包裹描述；false 为纯文本
highlight_color = "#e6f4ea"      # <mark> 的底色，浅绿；留空则用浏览器默认黄色
'''

# 图片引用识别
IMG_TAG_RE = re.compile(r"<img\b[^>]*>", re.I)
SRC_RE = re.compile(r"""src\s*=\s*(?:"([^"]*)"|'([^']*)'|([^\s>]+))""", re.I)
MD_IMG_RE = re.compile(r"""!\[[^\]]*\]\(\s*(<[^>]*>|[^)\s]+)(?:\s+["'][^"']*["'])?\s*\)""")
FENCE_RE = re.compile(r"^(```|~~~)")
HEADING_RE = re.compile(r"^(#{1,6})\s+(.+?)\s*#*\s*$")

# 模型输出的 LaTeX 定界，写回前统一为美元定界
INLINE_MATH_RE = re.compile(r"\\\((.+?)\\\)")
DISPLAY_MATH_RE = re.compile(r"\\\[(.+?)\\\]")

# 本地图片大小上限（base64 后约放大 1/3，留出接口余量）
MAX_IMAGE_BYTES = 15 * 1024 * 1024

MIME_BY_EXT = {
    ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".png": "image/png",
    ".gif": "image/gif", ".webp": "image/webp", ".bmp": "image/bmp",
}


class CaptionError(Exception):
    """用法 / 配置 / 依赖类错误，携带退出码与给用户看的说明。"""

    def __init__(self, code, message):
        super().__init__(message)
        self.code = code
        self.message = message


@dataclass
class Occurrence:
    """笔记中一处图片引用。"""
    note: Path
    line_idx: int                 # 图片所在行（0 起）
    match_order: int              # 同一行内第几个图片引用
    src_raw: str                  # 原始 src / 路径字符串
    occ_idx: int                  # 同一笔记内同一 src 的第几次引用（0 起）
    image_key: str = ""           # 图片内容 sha1（远程图为 URL 的 sha1）
    resolved: Path | None = None  # 本地图片绝对路径
    remote_url: str | None = None # http(s) / data URI，直接透传给接口
    missing: bool = False
    oversize: bool = False
    context: str = ""             # 随图发送的笔记上下文
    fp: str = ""                  # 提示词 + 模型 + 上下文指纹
    action: str = "api"           # api/cache/skip/manual/missing/oversize/deferred/failed
    caption: str | None = None
    replace_idx: int | None = None  # 需原位替换的旧描述行号
    ledger_fix: bool = False        # skip 但账本 written 标记需修正
    error: str | None = None


# ------------------------------------------------------------
# 依赖自动安装（与 mineru_api.py 保持一致的做法）
# ------------------------------------------------------------

AUTO_INSTALL = True


def _confirm(prompt):
    """交互确认，直接回车默认为"是"；非交互终端自动选"是"。"""
    if not sys.stdin or not sys.stdin.isatty():
        print(prompt + "（非交互终端，自动选择 Y）")
        return True
    try:
        return input(prompt).strip().lower() not in ("n", "no")
    except (EOFError, KeyboardInterrupt):
        print()
        return False


def ensure_openai():
    """导入 openai；未安装时（经确认后）自动 pip 安装再重试。"""
    import importlib
    try:
        return importlib.import_module("openai")
    except ImportError:
        pass
    if not AUTO_INSTALL:
        raise CaptionError(3, "缺少依赖库 openai，请先安装：pip install openai")
    print("[依赖] 未检测到 openai（用于调用视觉接口）。")
    if not _confirm("       是否现在自动安装？[Y/n] "):
        raise CaptionError(3, "已取消安装 openai，需要时请手动执行：pip install openai")
    cmd = [sys.executable, "-m", "pip", "install", "openai"]
    print(f"[安装] 执行：{' '.join(cmd)}")
    try:
        result = subprocess.run(cmd)
    except OSError as e:
        raise CaptionError(3, f"调用 pip 失败：{e}；请手动执行：pip install openai")
    if result.returncode != 0:
        raise CaptionError(3, f"openai 安装失败（pip 退出码 {result.returncode}），"
                              f"请检查网络/权限后手动执行：pip install openai")
    importlib.invalidate_caches()
    mod = importlib.import_module("openai")
    print("[安装] openai 安装成功。")
    return mod


# ------------------------------------------------------------
# 配置
# ------------------------------------------------------------

def deep_merge(base: dict, extra: dict) -> dict:
    out = copy.deepcopy(base)
    for k, v in extra.items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = deep_merge(out[k], v)
        else:
            out[k] = copy.deepcopy(v)
    return out


def load_config(path: str | None) -> dict:
    explicit = bool(path)
    p = Path(path) if explicit else DEFAULT_CONFIG_PATH
    if not p.is_file():
        if explicit:
            raise CaptionError(4, f"配置文件不存在：{p}（可用 --init-config 生成模板）")
        return copy.deepcopy(DEFAULT_CONFIG)
    if tomllib is None:
        raise CaptionError(3, "读取 TOML 配置需要 Python 3.11+（tomllib），"
                              f"当前解释器：{sys.executable}")
    try:
        user_cfg = tomllib.loads(p.read_text(encoding="utf-8"))
    except Exception as e:
        raise CaptionError(4, f"配置文件解析失败：{p}\n{e}")
    return deep_merge(DEFAULT_CONFIG, user_cfg)


def resolve_system_prompt(cfg: dict) -> str:
    override = str(cfg["prompt"].get("system_file") or "").strip()
    if override:
        p = Path(override)
        if not p.is_file():
            raise CaptionError(4, f"系统提示词文件不存在：{p}")
        text = p.read_text(encoding="utf-8").strip()
    else:
        text = str(cfg["prompt"].get("system") or "").strip()
    if not text:
        raise CaptionError(4, "系统提示词为空：请在配置 [prompt] system 中填写，"
                              "或用 system_file 指定提示词文件")
    return text


def resolve_api_key(cfg: dict) -> str:
    env_name = str(cfg["api"].get("api_key_env") or "OPENAI_API_KEY")
    key = os.environ.get(env_name, "").strip()
    if not key:
        raise CaptionError(
            3, f"环境变量 {env_name} 为空。请用 PowerShell 永久写入密钥："
               f'[Environment]::SetEnvironmentVariable("{env_name}", "你的密钥", "User")，'
               f"重开终端后生效；密钥不要写进配置文件。")
    return key


# ------------------------------------------------------------
# 笔记扫描
# ------------------------------------------------------------

def sha1_bytes(data: bytes) -> str:
    return hashlib.sha1(data).hexdigest()


def sha1_text(text: str) -> str:
    return sha1_bytes(text.encode("utf-8"))


def read_note(path: Path) -> dict:
    """读笔记，保留 BOM 与换行风格信息，行列表统一为 \\n 切分。"""
    raw = path.read_bytes()
    bom = raw.startswith(codecs.BOM_UTF8)
    text = raw.decode("utf-8-sig" if bom else "utf-8")
    eol = "\r\n" if "\r\n" in text else "\n"
    lines = text.replace("\r\n", "\n").split("\n")
    return {"path": path, "raw": raw, "bom": bom, "eol": eol, "lines": lines,
            "occurrences": []}


def guess_mime(path: Path) -> str:
    mime = MIME_BY_EXT.get(path.suffix.lower())
    if mime:
        return mime
    guessed = mimetypes.guess_type(path.name)[0]
    if guessed and guessed.startswith("image/"):
        return guessed
    return "image/png"


def clean_context_line(line: str) -> str:
    """去掉行内图片引用与 HTML 注释，返回可用于上下文的文本。"""
    s = IMG_TAG_RE.sub("", line)
    s = MD_IMG_RE.sub("", s)
    s = re.sub(r"<!--.*?-->", "", s)
    return s.strip()


def is_noise_line(line: str) -> bool:
    s = line.strip()
    if not s:
        return True
    if s.startswith("<!--") or s == "-->":
        return True
    if HEADING_RE.match(s):
        return True
    if s in ("---", "***", "___"):
        return True
    if IMG_TAG_RE.fullmatch(s) or MD_IMG_RE.fullmatch(s):
        return True
    return False


def heading_chain(lines: list[str], line_idx: int) -> str:
    """向上找最近标题，再逐级找更外层标题，拼成标题链。"""
    chain = []
    level = 7
    for j in range(line_idx - 1, -1, -1):
        m = HEADING_RE.match(lines[j].strip())
        if m and len(m.group(1)) < level:
            level = len(m.group(1))
            chain.append(m.group(2).strip())
            if level == 1:
                break
    return " > ".join(reversed(chain))


def build_context(lines: list[str], line_idx: int, chars: int) -> str:
    if chars <= 0:
        return ""
    # 前文：向上收集非噪音行，取最靠近图片的 chars 个字符
    before_parts = []
    total = 0
    for j in range(line_idx - 1, -1, -1):
        if is_noise_line(lines[j]):
            continue
        s = clean_context_line(lines[j])
        if not s:
            continue
        before_parts.append(s)
        total += len(s)
        if total >= chars:
            break
    before = "\n".join(reversed(before_parts))[-chars:]
    # 后文：向下收集
    after_parts = []
    total = 0
    for j in range(line_idx + 1, len(lines)):
        if is_noise_line(lines[j]):
            continue
        s = clean_context_line(lines[j])
        if not s:
            continue
        after_parts.append(s)
        total += len(s)
        if total >= chars:
            break
    after = "\n".join(after_parts)[:chars]
    chain = heading_chain(lines, line_idx)
    parts = []
    if chain:
        parts.append(f"标题：{chain}")
    if before:
        parts.append(f"前文：{before}")
    if after:
        parts.append(f"后文：{after}")
    return "\n".join(parts)


def iter_image_srcs(line: str):
    """产出一行内全部图片引用 (match_order, src_raw)，按出现顺序，跳过重叠。"""
    matches = []
    for m in MD_IMG_RE.finditer(line):
        src = m.group(1).strip()
        if src.startswith("<") and src.endswith(">"):
            src = src[1:-1]
        matches.append((m.start(), m.end(), src))
    for m in IMG_TAG_RE.finditer(line):
        sm = SRC_RE.search(m.group(0))
        if not sm:
            continue
        src = next(g for g in sm.groups() if g is not None)
        matches.append((m.start(), m.end(), src))
    matches.sort(key=lambda t: t[0])
    order = 0
    last_end = -1
    for start, end, src in matches:
        if start < last_end:
            continue
        last_end = end
        src = html.unescape(src.strip())
        if src:
            yield order, src
            order += 1


def scan_note(note: dict, cfg: dict, system_prompt: str, model: str) -> None:
    """扫描一篇笔记的全部图片引用，填充 note['occurrences']。"""
    path = note["path"]
    lines = note["lines"]
    chars = int(cfg["run"]["context_chars"])
    in_fence = False
    fence_marker = ""
    in_comment = False
    src_counter: dict[str, int] = {}

    for idx, line in enumerate(lines):
        stripped = line.strip()
        if in_comment:
            if "-->" in line:
                in_comment = False
            continue
        if stripped.startswith("<!--"):
            if "-->" not in stripped[4:]:
                in_comment = True
            continue
        if in_fence:
            if stripped.startswith(fence_marker):
                in_fence = False
            continue
        fm = FENCE_RE.match(stripped)
        if fm:
            in_fence = True
            fence_marker = fm.group(1)
            continue

        for order, src in iter_image_srcs(line):
            occ = Occurrence(note=path, line_idx=idx, match_order=order,
                             src_raw=src, occ_idx=src_counter.get(src, 0))
            src_counter[src] = occ.occ_idx + 1

            if src.startswith(("http://", "https://", "data:")):
                occ.remote_url = src
                occ.image_key = sha1_text(src)
            else:
                local = Path(unquote(src))
                if not local.is_absolute():
                    local = (path.parent / local).resolve()
                if not local.is_file():
                    occ.missing = True
                else:
                    occ.resolved = local
                    try:
                        data = local.read_bytes()
                    except OSError as e:
                        occ.missing = True
                        occ.error = f"读取失败：{e}"
                    else:
                        if len(data) > MAX_IMAGE_BYTES:
                            occ.oversize = True
                        occ.image_key = sha1_bytes(data)

            occ.context = build_context(lines, idx, chars)
            # 指纹只含提示词与模型：同一图片多处引用共享一次调用，
            # 笔记正文改动不会使已写描述失效
            occ.fp = sha1_text(system_prompt + "\x00" + model)
            if occ.missing:
                occ.action = "missing"
            elif occ.oversize:
                occ.action = "oversize"
            note["occurrences"].append(occ)


def collect_inputs(args: list[str]) -> list[Path]:
    files: list[Path] = []
    seen = set()
    for arg in args:
        p = Path(arg)
        if p.is_dir():
            found = sorted(p.glob("*.md"))
            if not found:
                print(f"[提醒] 目录下没有 .md 文件：{p}")
            targets = found
        elif p.is_file():
            if p.suffix.lower() != ".md":
                raise CaptionError(1, f"只支持 .md 笔记文件：{p}")
            targets = [p]
        else:
            raise CaptionError(1, f"输入不存在：{p}")
        for t in targets:
            key = str(t.resolve())
            if key not in seen:
                seen.add(key)
                files.append(t.resolve())
    if not files:
        raise CaptionError(1, "没有可处理的笔记文件")
    return files


# ------------------------------------------------------------
# 账本
# ------------------------------------------------------------

def ledger_key(occ: Occurrence) -> tuple:
    return (str(occ.note), occ.src_raw, occ.occ_idx)


def load_ledger(path: Path) -> tuple[dict, dict]:
    """返回 (按引用键的账本行, 按 (image_key, fp) 的可复用描述缓存)。"""
    rows: dict[tuple, dict] = {}
    cache: dict[tuple, str] = {}
    if not path.is_file():
        return rows, cache
    with open(path, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            try:
                row = json.loads(line)
            except ValueError:
                print(f"[提醒] 账本存在无法解析的行，已忽略：{line[:80]}")
                continue
            key = (row.get("note"), row.get("src"), row.get("occ"))
            rows[key] = row
            if row.get("written") and row.get("caption") and row.get("image") and row.get("fp"):
                cache[(row["image"], row["fp"])] = row["caption"]
    return rows, cache


def append_ledger(path: Path, rows: list[dict]) -> None:
    if not rows:
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "a", encoding="utf-8") as f:
        for row in rows:
            f.write(json.dumps(row, ensure_ascii=False) + "\n")


def make_row(occ: Occurrence, model: str, written: bool,
             caption: str = "", error: str | None = None) -> dict:
    row = {
        "note": str(occ.note), "src": occ.src_raw, "occ": occ.occ_idx,
        "image": occ.image_key, "fp": occ.fp, "caption": caption,
        "written": written, "model": model,
        "time": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
    }
    if error:
        row["error"] = error
    return row


# ------------------------------------------------------------
# 分类与写回
# ------------------------------------------------------------

def first_text_below(lines: list[str], line_idx: int) -> tuple[int | None, str | None]:
    """图片行下方第一个非空行的 (行号, 文本)。"""
    for j in range(line_idx + 1, len(lines)):
        if lines[j].strip():
            return j, lines[j].strip()
    return None, None


def render_caption(text: str, cfg: dict) -> str:
    """按配置把描述渲染为写回文本：默认用带浅绿底色的 <mark> 包裹。"""
    out = cfg["output"]
    if not out.get("highlight", True):
        return text
    color = str(out.get("highlight_color") or "").strip()
    style = f' style="background-color:{color}"' if color else ""
    return f"<mark{style}>{text}</mark>"


def caption_forms(caption: str, cfg: dict) -> tuple[str, str, str]:
    """同一描述在当前配置下的三种形态：(当前写回形态, 切换高亮后的形态, 纯文本)。"""
    plain = caption.strip()
    current = render_caption(plain, cfg)
    alt_cfg = copy.deepcopy(cfg)
    alt_cfg["output"]["highlight"] = not cfg["output"].get("highlight", True)
    return current, render_caption(plain, alt_cfg), plain


def matches_caption(below_text: str | None, caption: str, cfg: dict) -> bool:
    """图片下方的文本是否为本脚本写入（兼容高亮开关变化前后的形态）。"""
    return below_text in caption_forms(caption, cfg)


def classify(occ: Occurrence, note: dict, row: dict | None,
             run_cache: dict, force: bool, cfg: dict) -> None:
    if occ.action in ("missing", "oversize"):
        return
    lines = note["lines"]
    below_idx, below_text = first_text_below(lines, occ.line_idx)
    usable = (row and row.get("fp") == occ.fp and row.get("image") == occ.image_key
              and row.get("caption"))
    if not force and usable:
        current, alt, plain = caption_forms(row["caption"], cfg)
        if below_text == current:
            occ.action = "skip"
            occ.caption = row["caption"]
            occ.ledger_fix = not row.get("written")
            return
        if below_text in (alt, plain):
            # 高亮开关变化：描述仍是本脚本写入的，按新配置重新渲染，不调 API
            occ.action = "cache"
            occ.caption = normalize_caption(row["caption"])
            occ.replace_idx = below_idx
            return
        if row.get("written"):
            # 账本记录已写入但下方文本对不上：视为人工修改，保守跳过
            occ.action = "manual"
            occ.caption = row["caption"]
            return
        # 上次运行中断（written=False）：用账本描述补写，不再调 API
        occ.action = "cache"
        occ.caption = normalize_caption(row["caption"])
        return
    # 指纹 / 图片变更但账本记录已写入、下方文本又对不上：视为人工修改，保守跳过
    if (not force and row and row.get("written") and row.get("caption")
            and not matches_caption(below_text, row["caption"], cfg)):
        occ.action = "manual"
        occ.caption = row["caption"]
        return
    # 指纹变化或 --force：若旧描述仍在图片下方，原位替换
    if row and row.get("written") and row.get("caption") \
            and matches_caption(below_text, row["caption"], cfg):
        occ.replace_idx = below_idx
    if not force:
        cached = run_cache.get((occ.image_key, occ.fp))
        if cached:
            occ.action = "cache"
            occ.caption = cached
            return
    occ.action = "api"


def apply_note(note: dict, cfg: dict) -> int:
    """把描述插入 / 替换进笔记行列表（自底向上），返回改动处数。"""
    lines = note["lines"]
    targets = [o for o in note["occurrences"]
               if o.action in ("api", "cache") and o.caption and not o.error]
    targets.sort(key=lambda o: (o.line_idx, o.match_order), reverse=True)
    for occ in targets:
        text = render_caption(occ.caption, cfg)
        if occ.replace_idx is not None:
            lines[occ.replace_idx] = text
            continue
        insert_idx = occ.line_idx + 1
        block = ["", text]
        if insert_idx < len(lines) and lines[insert_idx].strip():
            block.append("")
        lines[insert_idx:insert_idx] = block
    return len(targets)


def write_note(note: dict, backup_dir: Path, run_ts: str) -> Path:
    """备份原文件后原子写回，返回备份路径。"""
    path = note["path"]
    backup_dir.mkdir(parents=True, exist_ok=True)
    backup = backup_dir / f"{path.stem}-{run_ts}.md"
    shutil.copy2(path, backup)
    text = note["eol"].join(note["lines"])
    data = text.encode("utf-8")
    if note["bom"]:
        data = codecs.BOM_UTF8 + data
    fd, tmp = tempfile.mkstemp(dir=str(path.parent), suffix=".caption-tmp")
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data)
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise
    return backup


# ------------------------------------------------------------
# API 调用
# ------------------------------------------------------------

def make_client(openai_mod, cfg: dict, api_key: str):
    kwargs = {
        "api_key": api_key,
        "timeout": float(cfg["api"]["timeout"]),
        "max_retries": 0,  # 重试逻辑在本脚本里，交给 SDK 会重复放大请求
    }
    base = str(cfg["api"].get("base_url") or "").strip()
    if base:
        kwargs["base_url"] = base
    return openai_mod.AsyncOpenAI(**kwargs)


def _retryable(exc: Exception) -> bool:
    status = getattr(exc, "status_code", None)
    if status is None:
        status = getattr(exc, "status", None)
    if isinstance(status, int):
        return status in (408, 409, 425, 429, 500, 502, 503, 504)
    name = type(exc).__name__.lower()
    return any(k in name for k in ("timeout", "connection", "ratelimit",
                                   "internalserver", "apiconnection"))


def build_messages(occ: Occurrence, system_prompt: str) -> list[dict]:
    if occ.remote_url:
        url = occ.remote_url
    else:
        data = occ.resolved.read_bytes()
        url = f"data:{guess_mime(occ.resolved)};base64,{base64.b64encode(data).decode()}"
    if occ.context:
        text = f"【笔记上下文】\n{occ.context}\n\n请描述这张图片。"
    else:
        text = "请描述这张图片。"
    return [
        {"role": "system", "content": system_prompt},
        {"role": "user", "content": [
            {"type": "text", "text": text},
            {"type": "image_url", "image_url": {"url": url}},
        ]},
    ]


def normalize_caption(text: str) -> str:
    """压成单段：去空行，合并换行；中文之间的空格去掉；公式定界统一为 $...$。"""
    lines = [l.strip() for l in text.splitlines() if l.strip()]
    s = " ".join(lines)
    s = re.sub(r"(?<=[\u4e00-\u9fff\u3000-\u303f\uff00-\uffef])\s+"
               r"(?=[\u4e00-\u9fff\u3000-\u303f\uff00-\uffef])", "", s)
    return normalize_math_delimiters(s.strip())


def normalize_math_delimiters(text: str) -> str:
    """把 \\(...\\) 与 \\[...\\] 改为 $...$ 与 $$...$$。

    md2pdf.py 与 md2docx.py 只识别美元定界，模型常输出 LaTeX 括号定界，
    写回前统一，避免导出时公式退化为原始文本。
    """
    text = INLINE_MATH_RE.sub(lambda m: "$" + m.group(1).strip() + "$", text)
    text = DISPLAY_MATH_RE.sub(lambda m: "$$" + m.group(1).strip() + "$$", text)
    return text


async def call_model(client, cfg: dict, model: str, messages: list[dict]) -> tuple[str, int, int, str]:
    retries = max(0, int(cfg["api"]["max_retries"]))
    base = max(1.0, float(cfg["api"]["backoff_base"]))
    cap = max(1.0, float(cfg["api"]["backoff_cap"]))
    params = {
        "model": model,
        "messages": messages,
        "temperature": float(cfg["model"]["temperature"]),
    }
    max_out = int(cfg["model"]["max_output_tokens"])
    if max_out > 0:
        params["max_tokens"] = max_out
    attempt = 0
    while True:
        try:
            resp = await client.chat.completions.create(**params)
        except Exception as exc:
            if attempt >= retries or not _retryable(exc):
                raise
            await asyncio.sleep(min(cap, base ** (attempt + 1)))
            attempt += 1
            continue
        choices = getattr(resp, "choices", None) or []
        content = ""
        finish = ""
        if choices:
            message = getattr(choices[0], "message", None)
            content = getattr(message, "content", "") or ""
            finish = getattr(choices[0], "finish_reason", "") or ""
        usage = getattr(resp, "usage", None)
        pt = int(getattr(usage, "prompt_tokens", 0) or 0) if usage else 0
        ct = int(getattr(usage, "completion_tokens", 0) or 0) if usage else 0
        return content, pt, ct, finish


async def fetch_captions(groups: dict, cfg: dict, client, system_prompt: str,
                         model: str, stats: dict) -> None:
    """并发为每个唯一图片取描述；groups: (image_key, fp) -> [Occurrence]。"""
    sem = asyncio.Semaphore(max(1, int(cfg["run"]["max_concurrency"])))
    total = len(groups)
    done = 0

    async def worker(key):
        nonlocal done
        occ = groups[key][0]
        async with sem:
            try:
                content, pt, ct, finish = await call_model(
                    client, cfg, model, build_messages(occ, system_prompt))
                caption = normalize_caption(content)
                if not caption:
                    raise ValueError(f"模型返回空内容（finish_reason={finish or '未知'}；"
                                     f"思考类模型的推理 token 计入 max_output_tokens，请调大该值）")
                if finish == "length":
                    raise ValueError("输出被截断（finish_reason=length，请调大 max_output_tokens）")
                stats["prompt_tokens"] += pt
                stats["completion_tokens"] += ct
                for o in groups[key]:
                    o.caption = caption
                done += 1
                print(f"[进度] {done}/{total} {occ.note.name} · {occ.src_raw} 完成")
            except Exception as exc:
                done += 1
                err = f"{type(exc).__name__}: {exc}"
                for o in groups[key]:
                    o.action = "failed"
                    o.error = err
                stats["failed"] += len(groups[key])
                print(f"[失败] {done}/{total} {occ.note.name} · {occ.src_raw}：{err}")

    await asyncio.gather(*(worker(k) for k in groups))


# ------------------------------------------------------------
# 报告
# ------------------------------------------------------------

def build_report(notes: list[dict], cfg: dict, system_prompt: str, model: str,
                 stats: dict, dry_run: bool, elapsed: float,
                 ledger_path: Path, report_path: Path) -> str:
    lines = []
    lines.append("图片配文运行报告")
    lines.append(f"时间：{datetime.now().strftime('%Y-%m-%d %H:%M:%S')}")
    lines.append(f"模式：{'dry-run 预览（未调 API、未写笔记）' if dry_run else '正式运行'}")
    lines.append(f"模型：{model}")
    lines.append(f"接口：{cfg['api'].get('base_url') or 'OpenAI 官方默认地址'}")
    lines.append(f"账本：{ledger_path}")
    lines.append("")
    lines.append("系统提示词：")
    lines.append(system_prompt)
    lines.append("")
    grand = {"total": 0, "written": 0, "skip": 0, "manual": 0,
             "missing": 0, "oversize": 0, "failed": 0, "deferred": 0}
    for note in notes:
        occs = note["occurrences"]
        counts = {k: 0 for k in grand}
        counts["total"] = len(occs)
        for o in occs:
            if o.action in ("api", "cache") and o.caption and not o.error:
                counts["written"] += 1
            elif o.action in counts:
                counts[o.action] += 1
        for k in grand:
            grand[k] += counts[k]
        lines.append(f"◆ {note['path']}")
        if not occs:
            lines.append("  无图片引用")
            continue
        lines.append(f"  引用 {counts['total']} 处 | 写回 {counts['written']} | "
                     f"已存在跳过 {counts['skip']} | 人工修改跳过 {counts['manual']} | "
                     f"缺失 {counts['missing']} | 超大 {counts['oversize']} | "
                     f"失败 {counts['failed']} | 延后 {counts['deferred']}")
        for o in occs:
            if o.action == "missing":
                lines.append(f"  [缺失] 行 {o.line_idx + 1}：{o.src_raw}")
            elif o.action == "oversize":
                lines.append(f"  [超大] 行 {o.line_idx + 1}：{o.src_raw}（超过 15MB）")
            elif o.action == "failed":
                lines.append(f"  [失败] 行 {o.line_idx + 1}：{o.src_raw}：{o.error}")
            elif o.action == "manual":
                lines.append(f"  [人工修改] 行 {o.line_idx + 1}：{o.src_raw}"
                             f"（下方描述与账本不一致，未改动；如需重生成用 --force）")
            elif o.action == "deferred":
                lines.append(f"  [延后] 行 {o.line_idx + 1}：{o.src_raw}（受 --limit 限制）")
        if dry_run:
            would = [o for o in occs if o.action == "api"]
            if would:
                lines.append(f"  将调用 API：{len(would)} 处（去重后见汇总）")
        lines.append("")
    lines.append("汇总：")
    lines.append(f"  引用总数 {grand['total']} | 写回 {grand['written']} | "
                 f"已存在跳过 {grand['skip']} | 人工修改跳过 {grand['manual']} | "
                 f"缺失 {grand['missing']} | 超大 {grand['oversize']} | "
                 f"失败 {grand['failed']} | 延后 {grand['deferred']}")
    lines.append(f"  API 调用 {stats['calls']} 次 | 缓存复用 {stats['cache_reuse']} 处 | "
                 f"输入 tokens {stats['prompt_tokens']} | 输出 tokens {stats['completion_tokens']}")
    lines.append(f"  耗时 {elapsed:.1f} 秒")
    lines.append("")
    return "\n".join(lines)


# ------------------------------------------------------------
# 主流程
# ------------------------------------------------------------

def run(args) -> int:
    start = time.monotonic()
    cfg = load_config(args.config)
    system_prompt = resolve_system_prompt(cfg)
    model = str(cfg["model"].get("name") or "").strip()
    if not model:
        raise CaptionError(4, "未配置模型名：请在 [model] name 中填写支持图片输入的模型")

    out_dir = Path(str(cfg["output"]["dir"]))
    ledger_path = out_dir / str(cfg["output"]["cache"])
    report_path = out_dir / str(cfg["output"]["report"])
    backup_dir = out_dir / "backup"
    run_ts = datetime.now().strftime("%Y%m%d-%H%M%S")

    files = collect_inputs(args.inputs)
    notes = []
    for p in files:
        try:
            note = read_note(p)
        except (OSError, UnicodeDecodeError) as e:
            print(f"[失败] 读取笔记失败：{p}：{e}")
            notes.append({"path": p, "lines": [], "occurrences": [],
                          "read_error": str(e)})
            continue
        scan_note(note, cfg, system_prompt, model)
        notes.append(note)

    ledger, run_cache = load_ledger(ledger_path)
    for note in notes:
        for occ in note["occurrences"]:
            classify(occ, note, ledger.get(ledger_key(occ)), run_cache, args.force, cfg)

    # 需要调 API 的按 (image_key, fp) 去重分组，保持出现顺序
    groups: dict[tuple, list[Occurrence]] = {}
    for note in notes:
        for occ in note["occurrences"]:
            if occ.action == "api":
                groups.setdefault((occ.image_key, occ.fp), []).append(occ)
    keys = list(groups)
    deferred_keys = []
    if args.limit and args.limit > 0 and len(keys) > args.limit:
        deferred_keys = keys[args.limit:]
        keys = keys[:args.limit]
        for k in deferred_keys:
            for o in groups[k]:
                o.action = "deferred"
    call_groups = {k: groups[k] for k in keys}

    stats = {"calls": len(call_groups), "cache_reuse": 0, "failed": 0,
             "prompt_tokens": 0, "completion_tokens": 0}
    for note in notes:
        for occ in note["occurrences"]:
            if occ.action == "cache":
                stats["cache_reuse"] += 1

    if args.dry_run:
        print(f"[预览] 共 {len(files)} 篇笔记，"
              f"{sum(len(n['occurrences']) for n in notes)} 处图片引用，"
              f"将调用 API {len(call_groups)} 次（去重后），"
              f"缓存复用 {stats['cache_reuse']} 处")
    elif call_groups:
        openai_mod = ensure_openai()
        api_key = resolve_api_key(cfg)
        client = make_client(openai_mod, cfg, api_key)
        print(f"[任务] 需调用 API {len(call_groups)} 次（去重后），"
              f"并发 {cfg['run']['max_concurrency']}，模型 {model}")
        asyncio.run(fetch_captions(call_groups, cfg, client, system_prompt, model, stats))

    # 写回与账本
    new_rows: list[dict] = []
    if not args.dry_run:
        for note in notes:
            if note.get("read_error"):
                continue
            changed = [o for o in note["occurrences"]
                       if o.action in ("api", "cache") and o.caption and not o.error]
            fixes = [o for o in note["occurrences"] if o.action == "skip" and o.ledger_fix]
            if changed:
                try:
                    n = apply_note(note, cfg)
                    backup = write_note(note, backup_dir, run_ts)
                except OSError as e:
                    for o in changed:
                        o.action = "failed"
                        o.error = f"写回失败：{e}"
                    print(f"[失败] 写回笔记失败：{note['path']}：{e}")
                    continue
                print(f"[写回] {note['path'].name}：{n} 段描述（备份：{backup.name}）")
                for o in changed:
                    new_rows.append(make_row(o, model, True, caption=o.caption))
            elif fixes:
                print(f"[核对] {note['path'].name}：描述均已存在，无需写回")
            for o in fixes:
                new_rows.append(make_row(o, model, True, caption=o.caption))
            for o in note["occurrences"]:
                if o.action == "failed" and o.error and not o.error.startswith("写回失败"):
                    new_rows.append(make_row(o, model, False, error=o.error))
        append_ledger(ledger_path, new_rows)

    elapsed = time.monotonic() - start
    report = build_report(notes, cfg, system_prompt, model, stats,
                          args.dry_run, elapsed, ledger_path, report_path)
    out_dir.mkdir(parents=True, exist_ok=True)
    report_path.write_text(report, encoding="utf-8")
    print("")
    print(report[report.index("汇总："):].rstrip())
    print(f"[报告] {report_path}")

    if args.dry_run:
        return 0
    bad = any(o.action in ("failed", "missing", "oversize")
              for n in notes for o in n["occurrences"])
    bad = bad or any(n.get("read_error") for n in notes)
    return 2 if bad else 0


def main() -> int:
    global AUTO_INSTALL
    for stream in (sys.stdout, sys.stderr):
        if stream and hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")

    parser = argparse.ArgumentParser(
        description="为 markdown 笔记中的图片批量生成描述并写回（OpenAI 兼容视觉接口）")
    parser.add_argument("inputs", nargs="*",
                        help="笔记 .md 文件或目录（目录处理其下全部 .md，不递归）")
    parser.add_argument("--config", help="TOML 配置路径（省略时读取 <project_root>/ai/ordi/caption.toml，不存在则用内建默认值）")
    parser.add_argument("--init-config", nargs="?", const=str(DEFAULT_CONFIG_PATH), metavar="路径",
                        help=f"生成配置模板后退出（默认 {DEFAULT_CONFIG_PATH}，不覆盖已有文件）")
    parser.add_argument("--dry-run", action="store_true",
                        help="只扫描与分类，输出预览报告；不调 API、不写笔记")
    parser.add_argument("--limit", type=int, default=0,
                        help="本次最多调用 API 的图片数（0 为不限）")
    parser.add_argument("--force", action="store_true",
                        help="忽略账本跳过逻辑，全部重新生成；旧描述原位替换")
    parser.add_argument("--no-auto-install", action="store_true",
                        help="缺少依赖库时不自动安装")
    parser.add_argument("--install-deps", action="store_true",
                        help="只安装依赖后退出")
    args = parser.parse_args()

    if args.no_auto_install:
        AUTO_INSTALL = False

    if args.init_config is not None:
        target = Path(args.init_config)
        if target.exists():
            print(f"[失败] 配置文件已存在，不覆盖：{target}")
            return 1
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(CONFIG_TEMPLATE, encoding="utf-8")
        print(f"[完成] 配置模板已生成：{target}")
        print("       请修改 [api] base_url / api_key_env、[model] name 与 [prompt] system，"
              "并配置密钥环境变量后运行。")
        return 0

    if args.install_deps:
        try:
            ensure_openai()
        except CaptionError as e:
            print(f"[失败] {e.message}")
            return e.code
        print("[完成] 依赖已就绪。")
        return 0

    if not args.inputs:
        parser.print_help()
        print("\n[失败] 请提供至少一个笔记文件或目录")
        return 1

    try:
        return run(args)
    except CaptionError as e:
        print(f"[失败] {e.message}")
        return e.code
    except KeyboardInterrupt:
        print("\n[中断] 已取消；已写回的笔记有备份，账本支持下次续跑。")
        return 2


if __name__ == "__main__":
    sys.exit(main())
