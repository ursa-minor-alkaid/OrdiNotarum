#!/usr/bin/env python3
# -*- coding: utf-8 -*-
r"""
视频与音频资料下载脚本（OrdiNotarum-fetch 功能）

功能：
    根据网址下载视频，并用 ffmpeg 抽取 MP3 音频；默认保留原视频，输出目录中同时
    得到同名的 .mp4 与 .mp3 文件。适用于课程合集、播放列表与单个视频的批量采集。

    支持的站点由 yt-dlp 决定。B 站视频会先调用公开视图接口解析合集
    （ugc_season），按合集分集顺序逐集下载；接口失败或没有合集字段时回退为逐 bvid
    处理。YouTube 等播放列表直接交给 yt-dlp。也支持用 --bvid-list 提供 bvid 列表。

用法：
    python fetch_media.py <URL> [选项]
    python fetch_media.py --bvid-list bvids.txt [选项]

输出：
    默认输出到 <project_root>/archives/视频、音频资料下载/{课程名称}/
    - 课程名称取 --course；未给时取合集或播放列表标题；仍取不到用「未命名课程」
    - 文件命名：{两位序号}-{标题}.mp4 与同名 .mp3（两位序号从 01 起）
    - 标题中的路径分隔符等非法字符由 yt-dlp 按 Windows 规则转义
    - 断点续跑记录写入 <project_root>/local/tingwu/fetch-archive.txt

    project_root 取值顺序：
        1) 环境变量 SYNTACIS_PROJECT_ROOT
        2) --project-root
        3) 当前工作目录

选项：
    --course NAME             课程名称（默认：合集或播放列表标题）
    --project-root PATH       项目根目录
    --out DIR                 直接指定输出目录（不再拼接课程名称）
    --no-keep-video           抽取 MP3 后删除视频文件
    --video-quality LEVEL     视频质量：worst（默认）/ best / 720p
    --audio-bitrate RATE      MP3 码率（默认：192k，44.1kHz 立体声）
    --proxy URL               仅显式给出时使用代理；默认直连
    --cookies-from-browser N  仅显式给出时从指定浏览器读取 Cookie：chrome / edge / firefox
    --bvid-list FILE          bvid 列表文件（一行一个 bvid；可替代 URL）
    --skip-existing           目标序号已有 MP3 时跳过（B 站逐集场景）
    --dry-run                 只解析并打印计划，不下载、不转换
    --limit N                 最多处理前 N 个条目
    -h, --help                显示本帮助

依赖：
    yt-dlp（PATH 中可找到）
    ffmpeg（可用环境变量 FFMPEG_PATH 指定，否则查 PATH）

退出码：
    0  全部成功（含无需下载的跳过）
    1  用法错误 / 参数无效 / 文件不存在
    2  执行失败或部分条目失败
    3  缺少依赖 yt-dlp 或 ffmpeg

注意：
    - 默认直连；未显式给出 --proxy / --cookies-from-browser 时不读取用户配置文件，
      也不主动使用代理或浏览器 Cookie
    - 单个条目失败不会中断后续条目，结束时打印成功 / 失败 / 跳过汇总
    - 脚本只读取公开接口与 yt-dlp 输出，不修改账号内容
"""

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import urllib.parse
import urllib.request
from pathlib import Path

# ------------------------------------------------------------
# 常量
# ------------------------------------------------------------

# 默认视频格式（与项目约定一致：优先 AVC 视频 + MP4A 音频，兼容性优先）
DEFAULT_VIDEO_FORMAT = (
    "worstvideo[vcodec^=avc]+bestaudio[acodec^=mp4a]/"
    "worstvideo+bestaudio/best"
)

# --video-quality 对应的格式选择串
QUALITY_FORMATS = {
    "worst": DEFAULT_VIDEO_FORMAT,
    "best": (
        "bestvideo[vcodec^=avc]+bestaudio[acodec^=mp4a]/"
        "bestvideo+bestaudio/best"
    ),
    "720p": (
        "bestvideo[height<=720][vcodec^=avc]+bestaudio[acodec^=mp4a]/"
        "bestvideo[height<=720]+bestaudio/best[height<=720]"
    ),
}

# 默认输出目录模板
ARCHIVE_SUBDIR = Path("archives") / "视频、音频资料下载"
TASK_SUBDIR = Path("local") / "tingwu"
ARCHIVE_FILENAME = "fetch-archive.txt"

UNNAMED_COURSE = "未命名课程"

# B 站 bvid 匹配（BV + 10 位字母数字）
BV_RE = re.compile(r"BV[0-9A-Za-z]{10}")

# 公开接口请求头（视图接口需要 Referer）
BILI_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
)
BILI_REFERER = "https://www.bilibili.com/"
BILI_API = "https://api.bilibili.com/x/web-interface/view?bvid="

# 音频码率合法性（如 192k、320k、1M）
BITRATE_RE = re.compile(r"^\d+(?:\.\d+)?[kKmM]$")


class FetchError(Exception):
    """下载过程中的可预期错误，携带退出码。"""

    def __init__(self, code, message):
        super().__init__(message)
        self.code = code
        self.message = message


class RepositoryArgumentParser(argparse.ArgumentParser):
    """仓库统一退出码：参数错误以 1 退出（argparse 默认是 2）。"""

    def error(self, message):
        self.print_usage(sys.stderr)
        self.exit(1, f"{self.prog}: 参数错误：{message}\n")


# ------------------------------------------------------------
# 工具函数
# ------------------------------------------------------------

def log(msg):
    print(f"[fetch] {msg}", flush=True)


def warn(msg):
    print(f"[提醒] {msg}", flush=True)


def resolve_project_root(cli_value):
    """project_root 优先级：环境变量 > --project-root > 当前工作目录。"""
    env_value = os.environ.get("SYNTACIS_PROJECT_ROOT", "").strip()
    if env_value:
        return Path(env_value).expanduser().resolve()
    if cli_value:
        return Path(cli_value).expanduser().resolve()
    return Path.cwd().resolve()


def positive_int(text):
    try:
        value = int(text)
    except ValueError:
        raise argparse.ArgumentTypeError(f"需要正整数，收到：{text}")
    if value < 1:
        raise argparse.ArgumentTypeError(f"需要正整数，收到：{text}")
    return value


def parse_args(argv=None):
    parser = RepositoryArgumentParser(
        add_help=False,
        description="视频与音频资料下载脚本（yt-dlp 下载 + ffmpeg 抽取 MP3）",
        epilog=(
            "示例：\n"
            "  python fetch_media.py \"https://www.bilibili.com/video/BV...\" --course 示例课程\n"
            "  python fetch_media.py \"https://www.youtube.com/playlist?list=...\" --limit 5\n"
            "  python fetch_media.py --bvid-list bvids.txt --no-keep-video\n"
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument("url", nargs="?", help="视频或播放列表网址")
    parser.add_argument("--course", help="课程名称（默认：合集或播放列表标题）")
    parser.add_argument("--project-root", dest="project_root", help="项目根目录")
    parser.add_argument("--out", help="直接指定输出目录（不再拼接课程名称）")
    parser.add_argument("--no-keep-video", action="store_true",
                        help="抽取 MP3 后删除视频文件")
    parser.add_argument("--video-quality", choices=("worst", "best", "720p"),
                        default="worst",
                        help="视频质量：worst（默认）/ best / 720p")
    parser.add_argument("--audio-bitrate", default="192k",
                        help="MP3 码率（默认：192k）")
    parser.add_argument("--proxy", help="仅显式给出时使用代理；默认直连")
    parser.add_argument("--cookies-from-browser",
                        choices=("chrome", "edge", "firefox"),
                        help="仅显式给出时从指定浏览器读取 Cookie")
    parser.add_argument("--bvid-list", dest="bvid_list",
                        help="bvid 列表文件（一行一个 bvid）")
    parser.add_argument("--skip-existing", action="store_true",
                        help="目标序号已有 MP3 时跳过")
    parser.add_argument("--dry-run", action="store_true",
                        help="只解析并打印计划，不下载、不转换")
    parser.add_argument("--limit", type=positive_int,
                        help="最多处理前 N 个条目")
    parser.add_argument("-h", "--help", action="help",
                        help="显示本帮助")

    args = parser.parse_args(argv)

    if args.url and args.bvid_list:
        parser.error("URL 与 --bvid-list 只能提供一个")
    if not args.url and not args.bvid_list:
        parser.error("请提供 <URL> 或 --bvid-list FILE")
    if args.url and not re.match(r"^https?://", args.url.strip(), re.I):
        parser.error(f"URL 需要以 http:// 或 https:// 开头：{args.url}")
    if not BITRATE_RE.match(args.audio_bitrate):
        parser.error(f"--audio-bitrate 需要形如 192k / 320k / 1M，收到：{args.audio_bitrate}")
    return args


def find_ytdlp():
    """定位 yt-dlp 可执行文件。"""
    found = shutil.which("yt-dlp")
    if found:
        return found
    if os.name == "nt":
        return shutil.which("yt-dlp.exe")
    return None


def find_ffmpeg():
    """定位 ffmpeg：优先环境变量 FFMPEG_PATH，否则查 PATH。"""
    env_value = os.environ.get("FFMPEG_PATH", "").strip()
    if env_value:
        candidate = Path(env_value).expanduser()
        return str(candidate) if candidate.is_file() else None
    return shutil.which("ffmpeg")


def require_tools():
    """前置检查 yt-dlp 与 ffmpeg；缺失时打印安装命令并以退出码 3 结束。"""
    ytdlp = find_ytdlp()
    ffmpeg = find_ffmpeg()
    missing = []
    if not ytdlp:
        missing.append((
            "yt-dlp",
            "  pip install -U yt-dlp\n"
            "  （或按发行版用 winget / brew / 系统包管理器安装）",
        ))
    if not ffmpeg:
        missing.append((
            "ffmpeg",
            "  可通过环境变量 FFMPEG_PATH 指定可执行文件路径；安装命令：\n"
            "  Windows: winget install Gyan.FFmpeg\n"
            "  macOS:   brew install ffmpeg\n"
            "  Linux:   sudo apt install ffmpeg",
        ))
    if missing:
        for name, hint in missing:
            print(f"[失败] 未找到 {name}，请先安装：\n{hint}", file=sys.stderr)
        raise FetchError(3, "缺少必需依赖")
    return ytdlp, ffmpeg


# ------------------------------------------------------------
# B 站接口与列表
# ------------------------------------------------------------

def fetch_bilibili_view(bvid, timeout=15):
    """调用 B 站公开视图接口；失败返回 None。"""
    url = BILI_API + urllib.parse.quote(bvid)
    req = urllib.request.Request(
        url,
        headers={"User-Agent": BILI_UA, "Referer": BILI_REFERER},
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            payload = json.loads(resp.read().decode("utf-8", errors="replace"))
    except Exception as exc:  # 网络失败、超时、返回非 JSON 等
        warn(f"B 站接口读取失败（{bvid}）：{exc}")
        return None
    if payload.get("code") != 0 or not isinstance(payload.get("data"), dict):
        warn(f"B 站接口返回异常（{bvid}）：{payload.get('code')} "
             f"{payload.get('message') or payload.get('msg') or ''}".strip())
        return None
    return payload["data"]


def parse_bili_episodes(data):
    """从视图接口数据中解析合集标题与分集列表（兼容 episodes 与 sections）。"""
    if not isinstance(data, dict):
        return "", []
    season = data.get("ugc_season") or {}
    title = str(season.get("title") or "").strip()

    raw_episodes = season.get("episodes")
    if not isinstance(raw_episodes, list) or not raw_episodes:
        raw_episodes = []
        for section in season.get("sections") or []:
            if isinstance(section, dict):
                raw_episodes.extend(section.get("episodes") or [])

    items = []
    for episode in raw_episodes:
        if not isinstance(episode, dict):
            continue
        bvid = episode.get("bvid")
        if not bvid:
            arc = episode.get("arc")
            if isinstance(arc, dict):
                bvid = arc.get("bvid")
        bvid = str(bvid or "").strip()
        if not BV_RE.fullmatch(bvid):
            continue
        items.append({
            "bvid": bvid,
            "title": str(episode.get("title") or "").strip(),
        })
    return title, items


def read_bvid_list(path):
    """读取一行一个 bvid 的列表文件，忽略空行与 # 注释。"""
    file_path = Path(path).expanduser()
    if not file_path.is_file():
        raise FetchError(1, f"bvid 列表文件不存在：{file_path}")
    items = []
    for lineno, raw in enumerate(file_path.read_text(encoding="utf-8-sig").splitlines(), 1):
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        match = BV_RE.search(line)
        if not match:
            warn(f"bvid 列表第 {lineno} 行没有识别到 BV 号，已忽略：{line}")
            continue
        items.append({"bvid": match.group(0), "title": ""})
    if not items:
        raise FetchError(1, f"bvid 列表文件中没有有效的 bvid：{file_path}")
    return items


def extract_bvid(text):
    match = BV_RE.search(text or "")
    return match.group(0) if match else ""


# ------------------------------------------------------------
# yt-dlp 调用
# ------------------------------------------------------------

def build_ytdlp_common(ytdlp, args):
    """组装所有 yt-dlp 调用共用的基础参数。

    默认加 --ignore-config，确保未显式给出的代理、Cookie 等不会从用户配置中带入。
    """
    cmd = [
        ytdlp,
        "--ignore-config",
        "--no-warnings",
        "-f", QUALITY_FORMATS[args.video_quality],
        "--merge-output-format", "mp4",
    ]
    if args.proxy:
        cmd.extend(["--proxy", args.proxy])
    if args.cookies_from_browser:
        cmd.extend(["--cookies-from-browser", args.cookies_from_browser])
    return cmd


def query_playlist_title(ytdlp, args, url):
    """用 yt-dlp 读取播放列表标题；取不到时返回空串。"""
    cmd = build_ytdlp_common(ytdlp, args) + [
        "--flat-playlist",
        "--skip-download",
        "--playlist-items", "1",
        "--print", "%(playlist_title|)s",
        url,
    ]
    try:
        result = subprocess.run(
            cmd, capture_output=True, text=True,
            encoding="utf-8", errors="replace", timeout=90,
        )
    except Exception as exc:
        warn(f"读取播放列表标题失败：{exc}")
        return ""
    for line in reversed(result.stdout.splitlines()):
        title = line.strip()
        if title and title not in ("NA", "None"):
            return title
    return ""


def run_ytdlp(ytdlp, args, extra_args, url):
    """执行一次 yt-dlp 下载，返回 (returncode, 输出文件路径列表, stderr 文本)。"""
    cmd = build_ytdlp_common(ytdlp, args) + extra_args + [url]
    try:
        result = subprocess.run(
            cmd, capture_output=True, text=True,
            encoding="utf-8", errors="replace",
        )
    except OSError as exc:
        raise FetchError(2, f"无法启动 yt-dlp：{exc}")
    if result.stderr:
        sys.stderr.write(result.stderr if result.stderr.endswith("\n") else result.stderr + "\n")
    paths = []
    seen = set()
    for line in result.stdout.splitlines():
        text = line.strip()
        if not text:
            continue
        path_obj = Path(text)
        if not path_obj.is_absolute():
            path_obj = (Path.cwd() / path_obj).resolve()
        key = str(path_obj)
        if key not in seen:
            seen.add(key)
            paths.append(path_obj)
    return result.returncode, paths, result.stderr


def count_ytdlp_errors(stderr_text):
    return sum(1 for line in (stderr_text or "").splitlines()
               if line.lstrip().startswith("ERROR:"))


# ------------------------------------------------------------
# 下载与转码
# ------------------------------------------------------------

def extract_mp3(ffmpeg, video_path, bitrate, keep_video):
    """用 ffmpeg 从视频抽取 MP3；成功返回 MP3 路径，失败返回 None。"""
    mp3_path = video_path.with_suffix(".mp3")
    cmd = [
        ffmpeg,
        "-hide_banner", "-loglevel", "error", "-y",
        "-i", str(video_path),
        "-vn",
        "-codec:a", "libmp3lame",
        "-b:a", bitrate,
        "-ar", "44100",
        "-ac", "2",
        str(mp3_path),
    ]
    try:
        result = subprocess.run(cmd)
    except OSError as exc:
        warn(f"无法启动 ffmpeg：{exc}")
        return None
    if result.returncode != 0 or not mp3_path.is_file() or mp3_path.stat().st_size == 0:
        warn(f"ffmpeg 抽取音频失败：{video_path.name}")
        if mp3_path.is_file() and mp3_path.stat().st_size == 0:
            try:
                mp3_path.unlink()
            except OSError:
                pass
        return None
    if not keep_video:
        try:
            video_path.unlink()
        except OSError as exc:
            warn(f"删除视频失败（{video_path.name}）：{exc}")
    return mp3_path


def existing_audio(out_dir, index):
    matches = sorted(out_dir.glob(f"{index:02d}-*.mp3"))
    return matches[0] if matches else None


def existing_media(out_dir, index):
    """查找该序号已存在的非音频媒体文件（视频），用于断点续跑时补抽 MP3。"""
    ignored = {".mp3", ".part", ".ytdl", ".temp", ".tmp"}
    for path in sorted(out_dir.glob(f"{index:02d}-*")):
        if path.is_file() and path.suffix.lower() not in ignored:
            return path
    return None


def process_downloaded_video(video_path, ffmpeg, args, keep_video):
    """对下载得到的视频执行抽取；成功返回 MP3 路径，失败返回 None。"""
    if video_path is None or not video_path.is_file():
        return None
    if video_path.suffix.lower() == ".mp3":
        if video_path.stat().st_size > 0:
            log(f"音频：{video_path}")
            return video_path
        return None
    mp3 = extract_mp3(ffmpeg, video_path, args.audio_bitrate, keep_video)
    if mp3 is None:
        return None
    log(f"音频：{mp3}")
    return mp3


def handle_single_item(item, index, ytdlp, ffmpeg, args, out_dir, archive_path):
    """处理单个 B 站条目，返回 success / failed / skipped。"""
    label = f"{index:02d} {item.get('title') or item['bvid']}"
    existing_a = existing_audio(out_dir, index)
    existing_v = existing_media(out_dir, index)
    if args.skip_existing and (existing_a or existing_v):
        log(f"{label}：已有同名文件，跳过（{(existing_a or existing_v).name}）")
        return "skipped"
    if args.dry_run:
        log(f"[dry-run] 计划下载：{label}（https://www.bilibili.com/video/{item['bvid']}）")
        return "skipped"

    url = f"https://www.bilibili.com/video/{item['bvid']}"
    out_template = str(out_dir / f"{index:02d}-%(title)s.%(ext)s")
    extra = [
        "--download-archive", str(archive_path),
        "--no-simulate",
        "--ignore-errors",
        "--print", "after_move:filepath",
        "-o", out_template,
    ]
    log(f"开始下载：{label}")
    code, paths, stderr = run_ytdlp(ytdlp, args, extra, url)

    video_path = None
    for path in paths:
        if path.is_file():
            video_path = path
            break
    if video_path is None:
        video_path = existing_media(out_dir, index)
    if video_path is None:
        if existing_audio(out_dir, index):
            log(f"{label}：已有音频，跳过（归档命中）")
            return "skipped"
        warn(f"{label}：未得到可处理的文件（yt-dlp 退出码 {code}）")
        return "failed"

    if process_downloaded_video(video_path, ffmpeg, args, not args.no_keep_video) is not None:
        log(f"{label}：完成")
        return "success"
    return "failed"


def handle_generic_url(url, ytdlp, ffmpeg, args, out_dir, archive_path):
    """处理通用 URL（YouTube 等播放列表交给 yt-dlp）。返回统计字典。"""
    stats = {"success": 0, "failed": 0, "skipped": 0}
    if args.dry_run:
        log(f"[dry-run] 计划下载（yt-dlp 处理播放列表）：{url}")
        stats["skipped"] += 1
        return stats

    out_template = str(out_dir / "%(playlist_index)02d-%(title)s.%(ext)s")
    extra = [
        "--download-archive", str(archive_path),
        "--no-simulate",
        "--ignore-errors",
        "--print", "after_move:filepath",
        "--output-na-placeholder", "01",
        "-o", out_template,
    ]
    if args.limit:
        extra.extend(["--playlist-end", str(args.limit)])

    log(f"开始下载播放列表：{url}")
    code, paths, stderr = run_ytdlp(ytdlp, args, extra, url)
    for video_path in paths:
        if process_downloaded_video(video_path, ffmpeg, args, not args.no_keep_video) is not None:
            stats["success"] += 1
        else:
            stats["failed"] += 1
    error_count = count_ytdlp_errors(stderr)
    stats["failed"] += error_count
    if code != 0 and not paths and error_count == 0:
        stats["failed"] += 1
    if stats["success"] == 0 and stats["failed"] == 0:
        log("没有新下载的文件（可能已全部在归档中）")
        stats["skipped"] += 1
    return stats


# ------------------------------------------------------------
# 主流程
# ------------------------------------------------------------

def resolve_course_and_items(args, ytdlp):
    """确定课程名称与 B 站条目；通用 URL 返回 None 表示交给 yt-dlp。"""
    course = (args.course or "").strip()
    items = None

    if args.bvid_list:
        items = read_bvid_list(args.bvid_list)
        if not course and not args.out:
            data = fetch_bilibili_view(items[0]["bvid"])
            season_title, _ = parse_bili_episodes(data)
            course = season_title
    else:
        url = args.url.strip()
        bvid = extract_bvid(url)
        if bvid:
            data = fetch_bilibili_view(bvid)
            season_title, episodes = parse_bili_episodes(data)
            if not course:
                course = season_title
            if episodes:
                items = episodes
            else:
                # 接口失败或没有合集字段：回退为单个 bvid
                items = [{"bvid": bvid, "title": ""}]
        else:
            if not course and not args.out:
                course = query_playlist_title(ytdlp, args, url)
            return (course or UNNAMED_COURSE), None, url

    if args.limit:
        items = items[:args.limit]
    return (course or UNNAMED_COURSE), items, None


def main(argv=None):
    # Windows 控制台默认可能是 GBK，强制 UTF-8 避免中文输出乱码
    for stream in (sys.stdout, sys.stderr):
        if stream and hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")

    args = parse_args(argv)

    try:
        ytdlp, ffmpeg = require_tools()
        project_root = resolve_project_root(args.project_root)
        archive_path = project_root / TASK_SUBDIR / ARCHIVE_FILENAME
        course, items, generic_url = resolve_course_and_items(args, ytdlp)
        if args.out:
            out_dir = Path(args.out).expanduser().resolve()
        else:
            out_dir = (project_root / ARCHIVE_SUBDIR / course).resolve()

        if not args.dry_run:
            out_dir.mkdir(parents=True, exist_ok=True)
            archive_path.parent.mkdir(parents=True, exist_ok=True)

        log(f"输出目录：{out_dir}")
        log(f"断点归档：{archive_path}")

        stats = {"success": 0, "failed": 0, "skipped": 0}

        if items is None:
            # 通用网址 / YouTube：直接交给 yt-dlp
            result = handle_generic_url(generic_url, ytdlp, ffmpeg, args, out_dir, archive_path)
            for key in stats:
                stats[key] += result[key]
        else:
            log(f"课程：{course}，共 {len(items)} 个条目（--limit={args.limit or '无'}）")
            for index, item in enumerate(items, 1):
                outcome = handle_single_item(
                    item, index, ytdlp, ffmpeg, args, out_dir, archive_path)
                stats[outcome] += 1

        log(
            f"汇总：成功={stats['success']} 失败={stats['failed']} "
            f"跳过={stats['skipped']} 输出目录={out_dir}"
        )
        return 0 if stats["failed"] == 0 else 2
    except FetchError as exc:
        print(f"[失败] {exc.message}", file=sys.stderr)
        return exc.code


if __name__ == "__main__":
    sys.exit(main())
