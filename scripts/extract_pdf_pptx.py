#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
本地 PDF/PPTX 提取脚本（ordinotarum-extract 功能）

功能：
    从 PDF / PPTX 文件中提取全部文字与页内图片，生成 markdown 提取文件。
    提取文件是"原始素材"，后续按 references/ordinotarum-wash.md 的
    规则做整理（修错别字、去空格换行等）。

    - PDF 内嵌位图、PPT 图片形状（含 SVG 原件）写入
      {提取稿目录}/assets/images/{笔记序号}-figs/，SVG 写入
      {提取稿目录}/assets/svgs/{笔记序号}-svgs/，文件名为
      {笔记序号}-{序号}.{原扩展名}；正文写 ![](相对路径)。
    - 图片落盘后，按 skills/texturanexus 的 imgformat 规范计算显示宽度，
      并统一改写为 <img src="..." width = {宽度}px>（由调用方执行）。
    - 同时记录每张图在原始页面上的宽度占比，写入图片目录的 layout.json；
      img_size.py 据此还原图片在原文中的相对大小，避免小图被放大成整页宽。
    - PDF 内联图（xref 0）、jpx/jbig2 等无法直接查看的格式会跳过并计数。
    - 用户声明不插入图片时加 --no-images：不落盘，只输出文字。

用法：
    python extract_pdf_pptx.py <文件路径> [更多文件路径...] [选项]

选项：
    --no-images        不导出图片（正文保留纯文字，纯图片页以注释占位）
    --no-auto-install  缺依赖库（PyMuPDF / python-pptx）时不自动安装
    --install-deps     只安装依赖后退出（供交接前预热）
    --backfill-layout  补写版面占比：--backfill-layout <源 PDF> <图片目录>
                       用字节哈希匹配已落盘的图片，只写 layout.json，不改动图片

输出：
    在源文件同目录下生成 {原文件名}-提取.md
    - 各页 / 各张幻灯片之间以 --- 分隔线分开（保留源结构线索）
    - PPT 的演讲者备注以 "> 备注：" 形式附在对应幻灯片之后
    - 图片统一追加在对应页 / 幻灯片文字之后（PDF 无可靠的图文相对位置）
    - 空白页 / 无文字且无图片的页以 HTML 注释占位，便于核对缺页
    - 同名旧提取文件会被直接覆盖

退出码：
    0  全部提取成功
    1  用法错误 / 文件不存在 / 不支持的文件类型
    2  提取失败或结果为空（典型：既无文字也无图片的扫描版 PDF）
    3  缺少依赖库（PyMuPDF / python-pptx），且自动安装被拒绝或失败
"""

import hashlib
import json
import pathlib
import re
import subprocess
import sys
from datetime import datetime

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import img_assets  # noqa: E402

# ------------------------------------------------------------
# 常量
# ------------------------------------------------------------

# 各页（幻灯片）之间的分隔线；后续整理时会保留它作为结构线索
PAGE_SEPARATOR = "\n\n---\n\n"

# 文件头注释：记录来源信息。HTML 注释不会被渲染，仅供追溯
HEADER_TEMPLATE = (
    "<!-- 本文件由 extract_pdf_pptx.py 自动提取生成 -->\n"
    "<!-- 源文件：{name} | {kind}数：{count} | 提取时间：{time} -->\n"
)

# 图片形状里 svgBlip 的关系 id 属性（OOXML 固定命名空间）
R_EMBED = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}embed"

# 是否导出图片（--no-images 关闭）
WITH_IMAGES = True


class ExtractError(Exception):
    """单个文件提取失败时抛出，携带退出码与给用户看的说明。

    多文件批量提取时，单个文件失败只记录错误、不中断其他文件。
    """

    def __init__(self, code, message):
        super().__init__(message)
        self.code = code
        self.message = message


# ------------------------------------------------------------
# 依赖自动安装
# ------------------------------------------------------------

# 依赖表：(可导入模块名列表, pip 包名, 用途说明)
# pymupdf 旧版只注册 fitz 模块名，故两个名字都尝试
DEPENDENCIES = [
    (["pymupdf", "fitz"], "PyMuPDF", "PDF 提取"),
    (["pptx"], "python-pptx", "PPT 提取"),
]

# 是否允许缺依赖时自动安装（--no-auto-install 可关闭）
AUTO_INSTALL = True


def _confirm(prompt):
    """交互确认，直接回车默认为"是"；非交互终端（管道/无键盘）自动选"是"。"""
    if not sys.stdin or not sys.stdin.isatty():
        print(prompt + "（非交互终端，自动选择 Y）")
        return True
    try:
        return input(prompt).strip().lower() not in ("n", "no")
    except (EOFError, KeyboardInterrupt):
        print()
        return False


def _pip_install(pip_name):
    """用当前解释器调用 pip 安装，失败时抛 ExtractError。

    用 sys.executable 保证装进"正在运行本脚本的 Python"，
    避免电脑上有多个 Python 时装错环境的常见坑。
    """
    cmd = [sys.executable, "-m", "pip", "install", pip_name]
    print(f"[安装] 执行：{' '.join(cmd)}")
    try:
        result = subprocess.run(cmd)
    except OSError as e:
        raise ExtractError(3, f"调用 pip 失败：{e}；请手动执行：pip install {pip_name}")
    if result.returncode != 0:
        raise ExtractError(
            3, f"{pip_name} 安装失败（pip 退出码 {result.returncode}），"
               f"请检查网络/权限后手动执行：pip install {pip_name}")


def ensure_module(import_names, pip_name, purpose, ask=True):
    """导入第三方模块；未安装时（经确认后）自动 pip 安装再重试。

    已安装 → 直接返回模块，不调用 pip、不产生任何额外输出。
    """
    import importlib

    def _try_import():
        for name in import_names:
            try:
                return importlib.import_module(name)
            except ImportError:
                continue
        return None

    mod = _try_import()
    if mod:
        return mod

    if not AUTO_INSTALL and ask:
        raise ExtractError(3, f"缺少依赖库 {pip_name}（用于{purpose}），"
                              f"请先安装：pip install {pip_name}")
    if ask:
        print(f"[依赖] 未检测到 {pip_name}（用于{purpose}）。")
        if not _confirm(f"       是否现在自动安装？[Y/n] "):
            raise ExtractError(3, f"已取消安装 {pip_name}，"
                                  f"需要时请手动执行：pip install {pip_name}")

    _pip_install(pip_name)
    importlib.invalidate_caches()

    mod = _try_import()
    if mod is None:
        raise ExtractError(3, f"{pip_name} 已安装但仍无法导入，"
                              f"可能装到了其他 Python 环境（当前解释器：{sys.executable}）")
    print(f"[安装] {pip_name} 安装成功。")
    return mod


def _md_ref(rel):
    """Markdown 图片引用；路径含空格时用尖括号包裹。"""
    return f"![](<{rel}>)" if " " in rel else f"![]({rel})"


def _prose(text):
    """去掉图片引用与注释后的正文，用于判断纯图片页。"""
    text = re.sub(r"!\[[^\]]*\]\((?:<[^>]*>|[^)]*)\)", "", text)
    return re.sub(r"<!--.*?-->", "", text, flags=re.S).strip()


# ------------------------------------------------------------
# PDF 提取（依赖：PyMuPDF）
# ------------------------------------------------------------

def _pdf_page_fracs(doc):
    """统计每张图在页面上的宽度占比：{xref: 安置宽 / 页宽}。

    同一 xref 在页面上出现多次时取首次安置的尺寸。旋转放置的图片用外接矩形
    宽度近似，会略微高估占比。
    """
    fracs = {}
    for page in doc:
        page_width = page.rect.width or 0
        if page_width <= 0:
            continue
        for info in page.get_image_info(xrefs=True):
            xref = info.get("xref")
            if not xref or xref in fracs:
                continue
            bbox = info.get("bbox")
            if not bbox:
                continue
            width = bbox[2] - bbox[0]
            if width > 0:
                fracs[xref] = width / page_width
    return fracs


def extract_pdf(path, sink=None):
    """逐页提取 PDF 文字与内嵌位图，返回"每页内容"组成的列表。

    图片按 xref 去重，只在首次出现的页面插入一次引用；图片统一追加在该页
    文字之后（PDF 没有可靠的图文相对位置）。
    """
    # 优先新模块名 pymupdf；旧版只有 fitz，ensure_module 会依次尝试
    fitz = ensure_module(["pymupdf", "fitz"], "PyMuPDF", "PDF 提取")

    doc = fitz.open(path)
    seen = set()
    try:
        fracs = _pdf_page_fracs(doc) if sink is not None else {}
        blocks = []
        for page in doc:
            # "text" 模式按阅读顺序输出文字，是大多数场景的最佳选择
            text = page.get_text("text").strip()
            refs = []
            if sink is not None:
                for item in page.get_images(full=True):
                    xref = item[0]
                    if xref in seen:
                        continue
                    seen.add(xref)
                    if xref == 0:
                        sink.skip("PDF 内联图（xref 0）")
                        continue
                    try:
                        info = doc.extract_image(xref)
                        data = info.get("image")
                        ext = "." + (info.get("ext") or "png")
                    except Exception:
                        sink.failed += 1
                        continue
                    rel, is_new = sink.save(f"pdf:{xref}", data=data, ext=ext,
                                            page_frac=fracs.get(xref))
                    if rel and is_new:
                        refs.append(_md_ref(rel))
            parts = [p for p in [text, *refs] if p]
            blocks.append("\n\n".join(parts))
    finally:
        doc.close()

    # 整本既没有文字也没有图片 → 大概率是损坏或空文件
    if not any(blocks):
        raise ExtractError(
            2, "PDF 所有页面均未提取到文字或图片，可能是扫描件/空文件，"
               "请改用 MinerU API（scripts/mineru_api.py）处理"
        )
    return blocks


# ------------------------------------------------------------
# PPT 提取（依赖：python-pptx）
# ------------------------------------------------------------

def _svg_blip_part(shape):
    """取形状里 asvg:svgBlip 指向的 SVG 原件；没有则返回 None。"""
    for el in shape._element.iter():
        tag = el.tag
        if not isinstance(tag, str) or not tag.endswith("svgBlip"):
            continue
        rid = el.get(R_EMBED)
        if not rid:
            continue
        try:
            return shape.part.related_part(rid)
        except Exception:
            return None
    return None


def picture_ref(shape, sink, slide_width=None):
    """把图片形状落盘并返回引用；不是图片或落盘失败时返回空字符串。

    slide_width 为幻灯片宽度（EMU），用于算出图片在页面上的宽度占比。
    """
    if sink is None:
        return ""
    try:
        image = shape.image          # 非图片形状没有该属性或会抛异常
    except Exception:
        return ""
    svg_part = _svg_blip_part(shape)
    try:
        if svg_part is not None:
            blob = svg_part.blob
            ext = pathlib.Path(str(svg_part.partname)).suffix or ".svg"
        else:
            blob = image.blob
            ext = "." + image.ext
    except Exception:
        return ""
    # 组合形状内的图按顶层坐标近似，不做变换矩阵累积
    page_frac = None
    if slide_width:
        try:
            page_frac = float(shape.width) / float(slide_width)
        except (TypeError, ValueError, ZeroDivisionError):
            page_frac = None
    key = "ppt:sha1:" + hashlib.sha1(blob).hexdigest()
    rel, _ = sink.save(key, data=blob, ext=ext, page_frac=page_frac)
    return _md_ref(rel) if rel else ""


def walk_shapes(shapes, sink=None, slide_width=None):
    """深度优先遍历幻灯片上的形状，逐个产出文字或图片引用。

    - 组合形状：递归进入其子形状
    - 图片：落盘后产出 ![](相对路径)
    - 表格：每行拼成制表符分隔的文本（尽量保留表格结构）
    - 普通文本框：直接取文字内容
    """
    from pptx.enum.shapes import MSO_SHAPE_TYPE

    for shape in shapes:
        if shape.shape_type == MSO_SHAPE_TYPE.GROUP:
            yield from walk_shapes(shape.shapes, sink, slide_width)  # 组合形状 → 递归子形状
            continue
        ref = picture_ref(shape, sink, slide_width)
        if ref:
            yield ref
            continue
        if getattr(shape, "has_table", False):  # 仅表格形状有该属性
            rows = ("\t".join(cell.text.strip() for cell in row.cells)
                    for row in shape.table.rows)
            yield "\n".join(rows)
        elif shape.has_text_frame:
            yield shape.text_frame.text


def extract_pptx(path, sink=None):
    """逐张幻灯片提取文字与图片（含演讲者备注），返回"每张内容"列表。"""
    pptx = ensure_module(["pptx"], "python-pptx", "PPT 提取")
    Presentation = pptx.Presentation

    prs = Presentation(str(path))  # python-pptx 要求字符串路径
    slide_width = prs.slide_width
    blocks = []

    for slide in prs.slides:
        # 收集这张幻灯片上所有形状的文字与图片（已去除空段落）
        parts = [t.strip() for t in walk_shapes(slide.shapes, sink, slide_width) if t.strip()]

        # 演讲者备注里常有口头补充的内容，一并保留
        if slide.has_notes_slide:
            notes = slide.notes_slide.notes_text_frame.text.strip()
            if notes:
                parts.append(f"> 备注：{notes}")

        blocks.append("\n\n".join(parts))

    if not any(blocks):
        raise ExtractError(2, "PPT 所有幻灯片均未提取到文字或图片，文件可能损坏")
    return blocks


# ------------------------------------------------------------
# 拼装与写出
# ------------------------------------------------------------

def assemble(path, kind, blocks):
    """把逐页列表拼成最终的 markdown 文本。

    kind 为"页"或"幻灯片"，用于头部统计和空页占位注释的措辞。
    """
    header = HEADER_TEMPLATE.format(
        name=path.name,
        kind=kind,
        count=len(blocks),
        time=datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
    )
    # 空页用注释占位：不影响渲染，又能核对哪一页缺了内容
    filled = [
        text if text.strip() else f"<!-- 第 {i} {kind}未提取到文字或图片 -->"
        for i, text in enumerate(blocks, start=1)
    ]
    return header + "\n" + PAGE_SEPARATOR.join(filled) + "\n"


def process_one(arg):
    """处理单个文件：判定类型 → 提取（含落图）→ 写出 {原文件名}-提取.md。"""
    path = pathlib.Path(arg)
    if not path.is_file():
        raise ExtractError(1, f"文件不存在：{path}")

    suffix = path.suffix.lower()
    if suffix not in (".pdf", ".pptx"):
        if suffix == ".ppt":
            raise ExtractError(1, f"不支持旧版 .ppt（{path.name}），请先用 PowerPoint 另存为 .pptx")
        raise ExtractError(1, f"不支持的文件类型：{path.name}（仅支持 .pdf / .pptx）")

    out = path.with_name(f"{path.stem}-提取.md")  # 输出到源文件同目录
    sink = img_assets.ImageSink(out) if WITH_IMAGES else None

    if suffix == ".pdf":
        blocks, kind = extract_pdf(path, sink), "页"
    else:
        blocks, kind = extract_pptx(path, sink), "幻灯片"

    content = assemble(path, kind, blocks)
    out.write_text(content, encoding="utf-8")
    layout_paths = sink.flush_layout() if sink is not None else []

    # 汇报统计信息，供调用方（模型/用户）核对提取质量
    chars = sum(len(t) for t in blocks)
    extra = f"，{sink.summary()}" if sink else "，未插入图片"
    if layout_paths:
        extra += f"，版面占比 {len(sink.layouts)} 条已写入 layout.json"
    print(f"[成功] {path.name} → {out.name}（{len(blocks)} {kind}，共 {chars} 字{extra}）")
    empty = [i for i, t in enumerate(blocks, 1) if not t.strip()]
    if empty:
        print(f"[提醒] 以下{kind}未提取到文字或图片：{'、'.join(map(str, empty))}")
    if sink is not None and sink.saved and not any(_prose(t) for t in blocks):
        print("[提醒] 未提取到文字，可能为纯图片页；需要文字时建议改用 MinerU API")


# ------------------------------------------------------------
# 主入口
# ------------------------------------------------------------

def backfill_layout(pdf_path, figs_dir):
    """为已落盘的图片补写版面占比：只写 layout.json，不改动任何图片。

    用 extract_image 取出的字节哈希匹配文件——落盘时是原始字节直写，
    命中即为同一张图，不存在按尺寸猜测的歧义。
    """
    fitz = ensure_module(["pymupdf", "fitz"], "PyMuPDF", "版面补写")
    source = pathlib.Path(pdf_path)
    directory = pathlib.Path(figs_dir)
    if not source.is_file():
        print(f"[失败] 源文件不存在：{source}")
        return 1
    if not directory.is_dir():
        print(f"[失败] 图片目录不存在：{directory}")
        return 1

    existing = {}
    file_count = 0
    for item in directory.iterdir():
        if not item.is_file() or item.suffix.lower() == ".json":
            continue
        file_count += 1
        existing.setdefault(hashlib.md5(item.read_bytes()).hexdigest(), []).append(item.name)

    matched = {}
    doc = fitz.open(str(source))
    try:
        for xref, frac in _pdf_page_fracs(doc).items():
            try:
                data = doc.extract_image(xref).get("image")
            except Exception:
                continue
            for name in existing.get(hashlib.md5(data).hexdigest(), []) if data else []:
                matched[name] = {"page_frac": frac, "origin": "pdf"}
    finally:
        doc.close()

    if not matched:
        print(f"[失败] {source.name} 未匹配到 {directory} 中的图片（可能源文件不符或图片被替换）")
        return 2
    path = img_assets.write_layout(directory, matched)
    if path is None:
        print(f"[失败] 无法写入 {directory / 'layout.json'}")
        return 2
    print(f"[成功] 已写入 {path.name}：匹配 {len(matched)} 张 / 目录内 {file_count} 张")
    missing = file_count - len(matched)
    if missing > 0:
        print(f"[提醒] 有 {missing} 张未匹配，重算宽度时这些图会退回像素规则")
    return 0


def install_all_deps():
    """--install-deps：把全部依赖一次装齐（已安装的自动跳过），供交接前预热。"""
    for import_names, pip_name, purpose in DEPENDENCIES:
        ensure_module(import_names, pip_name, purpose)
    print("[完成] 全部依赖已就绪。")


def main():
    global AUTO_INSTALL, WITH_IMAGES

    # Windows 控制台默认可能是 GBK，强制 UTF-8 避免中文输出乱码/报错
    for stream in (sys.stdout, sys.stderr):
        if stream and hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")

    args = sys.argv[1:]

    # 解析开关参数（与文件路径可混写）
    if "--no-auto-install" in args:
        AUTO_INSTALL = False
        args = [a for a in args if a != "--no-auto-install"]
    if "--no-images" in args:
        WITH_IMAGES = False
        args = [a for a in args if a != "--no-images"]
    if "--install-deps" in args:
        try:
            install_all_deps()
        except ExtractError as e:
            print(f"[失败] {e.message}")
            sys.exit(e.code)
        sys.exit(0)

    if "--backfill-layout" in args:
        rest = [a for a in args if a != "--backfill-layout"]
        if len(rest) != 2:
            print("[失败] 用法：--backfill-layout <源 PDF> <图片目录>")
            sys.exit(1)
        sys.exit(backfill_layout(rest[0], rest[1]))

    if not args:
        print(__doc__)  # 打印用法说明
        print("[失败] 请提供至少一个 PDF/PPTX 文件路径")
        sys.exit(1)

    worst = 0  # 记录最严重的退出码；全部成功时保持 0
    for arg in args:
        try:
            process_one(arg)
        except ExtractError as e:
            print(f"[失败] {e.message}")
            worst = max(worst, e.code)
    sys.exit(worst)


if __name__ == "__main__":
    main()
