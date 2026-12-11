#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""提取阶段的图片落盘工具（ordinotarum 各提取脚本共用）。

职责只有三件事：目录与文件名的确定、序号分配、同一图片去重。
显示宽度与 <img src="..." width = Npx> 的改写由 skills/texturanexus 的
imgformat 规范负责，本模块不做宽度计算。

目录与命名规则（与 imgformat 一致）：
    位图  {提取稿目录}/assets/images/{笔记序号}-figs/{笔记序号}-{序号}.{原扩展名}
    SVG   {提取稿目录}/assets/svgs/{笔记序号}-svgs/{笔记序号}-{序号}.{原扩展名}
笔记序号取提取稿文件名第一个 "-" 之前；序号按首次保存顺序从 1 连续，
位图与 SVG 共用一套序号；同一 key 只落一份。
"""

import hashlib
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
        self.skipped = {}    # 原因 -> 次数
        self.failed = 0
        self.last_error = ""

    def skip(self, reason):
        self.skipped[reason] = self.skipped.get(reason, 0) + 1

    def save(self, key, data=None, source=None, ext=None):
        """落盘一张图片，返回 (相对路径, 是否新写出)。

        同一 key 重复调用只落一份，返回首次的路径且 is_new 为 False。
        格式不支持或写入失败时返回 (None, False)，由调用方决定如何占位。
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
        return rel, True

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
