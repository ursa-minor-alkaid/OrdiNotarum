#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""提取阶段的图片落盘工具（ordinotarum 各提取脚本共用）。

职责是图片资产的书账：目录与文件名的确定、序号分配、同一图片去重，以及
记录图片在原始页面上的宽度占比。显示宽度仍由 skills/texturanexus 的
imgformat 规范负责，本模块不做宽度计算。

版面占比写入 {图片目录}/layout.json，供 img_size.py 还原图片的相对大小：
    {"version": 1, "images": {"L2-5.jpeg": {"page_frac": 0.308, "origin": "pdf"}}}
没有占比数据的图片不写键；整批都没有占比时不创建该文件。

目录与命名规则（与 imgformat 一致）：
    位图  {提取稿目录}/assets/images/{笔记序号}-figs/{笔记序号}-{序号}.{原扩展名}
    SVG   {提取稿目录}/assets/svgs/{笔记序号}-svgs/{笔记序号}-{序号}.{原扩展名}
笔记序号取提取稿文件名第一个 "-" 之前；序号按首次保存顺序从 1 连续，
位图与 SVG 共用一套序号；同一 key 只落一份。
"""

import hashlib
import json
import os
import shutil
from pathlib import Path

IMAGE_EXTS = {
    ".png", ".jpg", ".jpeg", ".webp", ".gif", ".bmp",
    ".tif", ".tiff", ".avif", ".svg",
}


def detect_prefix(name):
    """笔记序号：文件名第一个 "-" 之前；不含 "-" 时取完整主名。"""
    path = Path(str(name))
    stem = path.stem or path.name
    return stem.split("-")[0] or stem


def rel_posix(target, base):
    """相对 base 的路径，统一正斜杠；跨盘时回退 os.path.relpath。"""
    try:
        return Path(target).resolve().relative_to(Path(base).resolve()).as_posix()
    except ValueError:
        return Path(os.path.relpath(str(target), str(base))).as_posix()


def svg_key(text):
    """内联 SVG 的去重键：按序列化文本取哈希。"""
    return "svg:sha1:" + hashlib.sha1(text.encode("utf-8")).hexdigest()


class ImageSink:
    """把图片写进提取稿的资源目录，并给出相对引用路径。"""

    def __init__(self, out_md, assets_root=None, prefix=None):
        self.out_md = Path(out_md)
        self.assets_root = (Path(assets_root) if assets_root
                            else self.out_md.parent / "assets")
        self.prefix = prefix or detect_prefix(self.out_md)
        self.img_dir = self.assets_root / "images" / f"{self.prefix}-figs"
        self.svg_dir = self.assets_root / "svgs" / f"{self.prefix}-svgs"
        self.counter = 0
        self.paths = {}      # key -> 相对路径
        self.saved = []      # 按写出顺序记录相对路径
        self.layouts = {}    # 文件名 -> {"page_frac", "origin"}
        self.layout_dirs = {}  # 文件名 -> 落盘目录（位图与 SVG 目录各自写 layout.json）
        self.skipped = {}    # 原因 -> 次数
        self.failed = 0
        self.last_error = ""

    def skip(self, reason):
        self.skipped[reason] = self.skipped.get(reason, 0) + 1

    def save(self, key, data=None, source=None, ext=None, page_frac=None):
        """落盘一张图片，返回 (相对路径, 是否新写出)。

        同一 key 重复调用只落一份，返回首次的路径且 is_new 为 False。
        格式不支持或写入失败时返回 (None, False)，由调用方决定如何占位。
        page_frac 为该图片在原始页面上的宽度占比（0~1），传入后记入 layout.json。
        """
        if key in self.paths:
            return self.paths[key], False

        if ext is None and source is not None:
            ext = Path(source).suffix
        ext = (ext or "").strip()
        if ext and not ext.startswith("."):
            ext = "." + ext
        if not ext:
            ext = ".png"
        if ext.lower() not in IMAGE_EXTS:
            self.skip(f"不支持的格式 {ext.lower()}")
            return None, False
        if data is None and source is None:
            self.skip("没有可写内容")
            return None, False

        target_dir = self.svg_dir if ext.lower() == ".svg" else self.img_dir
        self.counter += 1
        name = f"{self.prefix}-{self.counter}{ext}"
        target = target_dir / name
        try:
            target_dir.mkdir(parents=True, exist_ok=True)
            if data is not None:
                target.write_bytes(data)
            else:
                shutil.copy2(source, target)
        except OSError as exc:
            self.counter -= 1          # 保持序号连续
            self.failed += 1
            self.last_error = str(exc)
            return None, False

        rel = rel_posix(target, self.out_md.parent)
        self.paths[key] = rel
        self.saved.append(rel)
        self._remember_layout(name, key, page_frac, target_dir)
        return rel, True

    def _remember_layout(self, name, key, page_frac, directory):
        """记录版面占比；越界或缺失的值直接忽略。"""
        try:
            frac = float(page_frac)
        except (TypeError, ValueError):
            return
        if not 0 < frac <= 1:
            return
        origin = key.split(":", 1)[0] if ":" in key else "image"
        self.layouts[name] = {"page_frac": round(frac, 4), "origin": origin}
        self.layout_dirs[name] = directory

    def flush_layout(self):
        """把本批版面占比按落盘目录分别写入 layout.json；无数据时返回空列表。"""
        groups = {}
        for name, entry in self.layouts.items():
            directory = self.layout_dirs.get(name, self.img_dir)
            groups.setdefault(directory, {})[name] = entry
        return [p for p in (write_layout(d, e) for d, e in groups.items()) if p]

    def counts(self):
        """返回 (位图数量, SVG 数量)。"""
        svgs = sum(1 for p in self.saved if p.lower().endswith(".svg"))
        return len(self.saved) - svgs, svgs

    def summary(self):
        """给各脚本汇报用的简短说明。"""
        images, svgs = self.counts()
        parts = [f"图片 {images} 张", f"SVG {svgs} 个"]
        if self.skipped:
            detail = "、".join(f"{k} {v} 个" for k, v in self.skipped.items())
            parts.append(f"跳过 {detail}")
        if self.failed:
            parts.append(f"写入失败 {self.failed} 个")
        return "，".join(parts)


def write_layout(directory, entries):
    """把 {文件名: 占比} 合并写入 directory/layout.json。

    已存在的其他键原样保留；entries 为空时不创建文件，返回 None。
    """
    if not entries:
        return None
    path = Path(directory) / "layout.json"
    images = {}
    if path.is_file():
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except Exception:
            data = {}
        if isinstance(data, dict) and isinstance(data.get("images"), dict):
            images = data["images"]
    for name, entry in entries.items():
        frac = entry.get("page_frac") if isinstance(entry, dict) else entry
        try:
            frac = float(frac)
        except (TypeError, ValueError):
            continue
        if 0 < frac <= 1:
            images[name] = {
                "page_frac": round(frac, 4),
                "origin": (entry.get("origin") if isinstance(entry, dict) else None) or "image",
            }
    if not images:
        return None
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(
            json.dumps({"version": 1, "images": images},
                       ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
    except OSError:
        return None
    return path
