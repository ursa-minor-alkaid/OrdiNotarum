#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""本地 HTML 幻灯片提取脚本（ordinotarum-extract 功能）

功能：
    从自包含 HTML 幻灯片中逐页提取文字，并把页内图片落盘、改写为相对引用，
    生成 markdown 提取稿。提取稿是"原始素材"，后续按
    references/ordinotarum-wash.md 的规则整理。

    - 图片（含 data URI、相对路径、表格单元格内的图片）写入
      {提取稿目录}/assets/images/{笔记序号}-figs/，内联 SVG 写入
      {提取稿目录}/assets/svgs/{笔记序号}-svgs/，文件名为
      {笔记序号}-{序号}.{原扩展名}；正文写 ![](相对路径)。
    - 图片落盘后，按 skills/texturanexus 的 imgformat 规范计算显示宽度，
      并统一改写为 <img src="..." width = {宽度}px>（由调用方执行）。
    - 用户声明不插入图片时加 --no-images：不落盘，正文保留 [IMG] 标记。

用法：
    python extract_html.py <文件路径> [更多文件路径...] [选项]

选项：
    --no-images         不落盘图片，正文只记 [IMG] / [IMG:alt] / [SVG]
    --assets <目录>     图片与 SVG 的资源根目录，默认提取稿目录下的 assets
    --prefix <前缀>     资源命名前缀，默认取提取稿文件名第一个 "-" 之前

输出：
    在源文件同目录下生成 {原文件名}-提取.md
    - 各张幻灯片之间以 --- 分隔线分开（保留源结构线索）
    - 空白页与无文字页以 HTML 注释占位，便于核对缺页
    - 文件头以 HTML 注释记录来源与提取时间
    - 同名旧提取文件会被直接覆盖

识别规则：
    class 中含有独立单词 slide 的 section / div / article 视为一张幻灯片；
    style、script、noscript、template 的内容丢弃；
    块级元素换行，td/th 以 " | " 分隔；img 落盘后写 ![](...)。

只依赖标准库。

退出码：
    0  全部提取成功
    1  用法错误 / 文件不存在 / 不支持的文件类型
    2  提取失败或结果为空
"""

import base64
import hashlib
import re
import sys
from datetime import datetime
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import unquote, unquote_to_bytes

sys.path.insert(0, str(Path(__file__).resolve().parent))
import img_assets  # noqa: E402

SLIDE_TAGS = {"section", "div", "article"}
BLOCK_TAGS = {
    "address", "article", "aside", "blockquote", "dd", "div", "dl", "dt",
    "fieldset", "figcaption", "figure", "footer", "form", "h1", "h2", "h3",
    "h4", "h5", "h6", "header", "hr", "li", "main", "nav", "ol", "p", "pre",
    "section", "table", "tbody", "thead", "tfoot", "tr", "ul",
}
SKIP_TAGS = {"style", "script", "noscript", "template"}
VOID_TAGS = {
    "area", "base", "br", "col", "embed", "hr", "img", "input", "link",
    "meta", "param", "source", "track", "wbr",
}

# 各张幻灯片之间的分隔线；后续整理时会保留它作为结构线索
PAGE_SEPARATOR = "\n\n---\n\n"

# 文件头注释：记录来源信息。HTML 注释不会被渲染，仅供追溯
HEADER_TEMPLATE = (
    "<!-- 本文件由 extract_html.py 自动提取生成 -->\n"
    "<!-- 源文件：{name} | 页数：{count} | 提取时间：{time} -->\n"
)

# 是否落盘图片（--no-images 关闭）；资源根目录与前缀（--assets / --prefix）
WITH_IMAGES = True
ASSETS_ROOT = ""
PREFIX = ""


class ExtractError(Exception):
    """单个文件提取失败时抛出，携带退出码与给用户看的说明。

    多文件批量提取时，单个文件失败只记录错误、不中断其他文件。
    """

    def __init__(self, code, message):
        super().__init__(message)
        self.code = code
        self.message = message


class SlideProbe(HTMLParser):
    """只判断文档里是否存在幻灯片容器，用于决定是否退回整篇一页。"""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.found = False

    def handle_starttag(self, tag, attrs):
        if self.found:
            return
        cls = dict(attrs).get("class", "")
        if tag in SLIDE_TAGS and "slide" in cls.split():
            self.found = True


class SlideParser(HTMLParser):
    """按容器切分幻灯片，收集每页文本，并把图片写入资源目录。"""

    def __init__(self, html_path, sink=None, body_present=True,
                 force_single=False, with_images=True):
        super().__init__(convert_charrefs=True)
        self.html_path = Path(html_path)
        self.sink = sink
        self.with_images = with_images
        self.body_present = body_present
        self.force_single = force_single
        self.stack = []
        self.slides = []
        self.cur_tag = None
        self.cur_depth = 0
        self.cur_cls = ""
        self.buf = []
        self.skip_tag = None
        self.in_body = not body_present
        self.row_cells = 0
        self.placeholders = {}   # 占位符 -> 最终引用
        self.ph_seq = 0
        self.missing = []        # 缺失的本地图片
        self.svg_parts = None    # 正在累计的内联 SVG
        self.svg_depth = 0

    # ---- 标签处理 ----

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        cls = a.get("class", "")
        raw = self.get_starttag_text() or f"<{tag}>"

        # 内联 SVG：原样累计，闭合时整体落盘（no-images 时只记 [SVG]）
        if self.svg_parts is not None:
            if tag == "svg":
                self.svg_depth += 1
            self.svg_parts.append(raw)
            if tag not in VOID_TAGS:
                self.stack.append(tag)
            return
        if tag == "svg" and self.cur_tag is not None and self.skip_tag is None:
            self.svg_parts = [raw]
            self.svg_depth = 1
            self.stack.append(tag)
            return

        if tag in SKIP_TAGS:
            self.skip_tag = tag

        if tag == "body":
            self.in_body = True
            if self.force_single:
                self._start_slide("body", "body")

        active = self.in_body and self.skip_tag is None

        if active and self.cur_tag is None and not self.force_single:
            if tag in SLIDE_TAGS and "slide" in cls.split():
                self._start_slide(tag, cls)

        if tag == "br":
            self._emit("\n")
        elif tag == "img":
            if self.cur_tag is not None:
                self._emit(self._img_markup(a))
        elif tag == "tr":
            self.row_cells = 0
        elif tag in ("td", "th"):
            if self.cur_tag is not None:
                if self.row_cells:
                    self._emit(" | ")
                self.row_cells += 1
        elif tag in BLOCK_TAGS:
            self._emit("\n")

        if tag not in VOID_TAGS:
            self.stack.append(tag)

    def handle_startendtag(self, tag, attrs):
        if self.svg_parts is not None:
            self.svg_parts.append(self.get_starttag_text() or f"<{tag}/>")
            return
        if tag == "svg":
            if self.cur_tag is not None and self.skip_tag is None:
                self._save_svg(self.get_starttag_text() or "<svg/>")
            return
        self.handle_starttag(tag, attrs)
        if tag not in VOID_TAGS:
            self.handle_endtag(tag)

    def handle_endtag(self, tag):
        if self.svg_parts is not None:
            if tag == "svg":
                self.svg_depth -= 1
                self.svg_parts.append("</svg>")
                self._pop_tag(tag)
                if self.svg_depth <= 0:
                    raw = "".join(self.svg_parts)
                    self.svg_parts = None
                    self._save_svg(raw)
                return
            self.svg_parts.append(f"</{tag}>")
            self._pop_tag(tag)
            return

        if tag in VOID_TAGS:
            return
        if self.skip_tag == tag:
            self.skip_tag = None

        self._pop_tag(tag)

        if self.cur_tag is not None and tag == self.cur_tag and len(self.stack) == self.cur_depth:
            self._finish_slide()

        if tag == "body" and self.force_single and self.cur_tag is not None:
            self._finish_slide()

        if tag in BLOCK_TAGS:
            self._emit("\n")
        if tag == "tr":
            self.row_cells = 0

    def handle_data(self, data):
        if self.svg_parts is not None:
            self.svg_parts.append(data)
            return
        if self.skip_tag is None and self.cur_tag is not None:
            self.buf.append(data)

    def close(self):
        """收尾：处理文档末尾未闭合的 SVG 与幻灯片。"""
        super().close()
        if self.svg_parts is not None:
            raw = "".join(self.svg_parts)
            self.svg_parts = None
            self._save_svg(raw)
        if self.cur_tag is not None:
            self._finish_slide()

    def _pop_tag(self, tag):
        if tag in self.stack:
            while self.stack:
                if self.stack.pop() == tag:
                    break

    # ---- 状态维护 ----

    def _start_slide(self, tag, cls):
        self.cur_tag = tag
        self.cur_cls = cls
        self.cur_depth = len(self.stack)
        self.buf = []

    def _finish_slide(self):
        text = "".join(self.buf)
        text = text.replace("\r", "")
        text = re.sub(r"[ \t\u00a0]+", " ", text)
        lines = (line.strip() for line in text.split("\n"))
        text = "\n".join(line for line in lines if line)
        for token, replacement in self.placeholders.items():
            text = text.replace(token, replacement)
        self.slides.append((self.cur_cls, text))
        self.cur_tag = None
        self.cur_cls = ""
        self.buf = []

    def _emit(self, chunk):
        if self.cur_tag is not None and self.skip_tag is None:
            self.buf.append(chunk)

    def _placeholder(self, replacement):
        self.ph_seq += 1
        token = f"\x00img{self.ph_seq}\x00"
        self.placeholders[token] = replacement
        return token

    @staticmethod
    def _md_ref(rel):
        """Markdown 图片引用；路径含空格时用尖括号包裹。"""
        return f"![](<{rel}>)" if " " in rel else f"![]({rel})"

    # ---- 图片 ----

    def _img_markup(self, attrs):
        src = (attrs.get("src") or "").strip()
        if not self.with_images:
            alt = (attrs.get("alt") or "").strip()
            return f"[IMG:{alt}]" if alt else "[IMG]"
        if not src:
            return "<!-- 图片缺少 src -->"
        if src.startswith("data:"):
            return self._save_data_uri(src)
        if re.match(r"(https?:|ftp:)?//", src) or re.match(r"(https?|ftp):", src):
            return self._placeholder(self._md_ref(src))
        return self._save_local(src)

    def _save_data_uri(self, src):
        m = re.match(r"data:image/([a-z0-9.+-]+)(;base64)?,(.*)$", src, re.S | re.I)
        if not m:
            self._skip("无法解析的 data URI")
            return "<!-- 图片无法解析：data URI -->"
        subtype = m.group(1).lower()
        payload = m.group(3)
        ext = "svg" if subtype == "svg+xml" else subtype
        try:
            if m.group(2):
                data = base64.b64decode(payload, validate=False)
            else:
                data = unquote_to_bytes(payload)
        except Exception:
            self._skip("data URI 解码失败")
            return "<!-- 图片无法解码：data URI -->"
        key = "data:sha1:" + hashlib.sha1(src.encode("utf-8")).hexdigest()
        rel, _ = self.sink.save(key, data=data, ext=ext) if self.sink else (None, False)
        if not rel:
            return "<!-- 图片未保存：data URI -->"
        return self._placeholder(self._md_ref(rel))

    def _save_local(self, src):
        clean = unquote(src.split("?")[0].split("#")[0])
        source = (self.html_path.parent / clean).resolve()
        if not source.is_file():
            self.missing.append(src)
            return f"<!-- 图片缺失：{src} -->"
        ext = source.suffix or ".png"
        rel, _ = self.sink.save(f"file:{source}", source=source, ext=ext) if self.sink else (None, False)
        if not rel:
            return f"<!-- 图片未保存：{src} -->"
        return self._placeholder(self._md_ref(rel))

    def _save_svg(self, raw):
        if not self.with_images or self.sink is None:
            self._emit("[SVG]")
            return
        rel, _ = self.sink.save(img_assets.svg_key(raw),
                                data=raw.encode("utf-8"), ext="svg")
        self._emit(self._placeholder(self._md_ref(rel)) if rel else "<!-- SVG 未保存 -->")

    def _skip(self, reason):
        if self.sink is not None:
            self.sink.skip(reason)


def has_slide_container(html):
    probe = SlideProbe()
    probe.feed(html)
    probe.close()
    return probe.found


def extract(html, html_path, sink=None, with_images=True):
    """解析整份 HTML，返回 SlideParser（含 slides、missing 与落盘统计）。"""
    body_present = "<body" in html.lower()
    force_single = body_present and not has_slide_container(html)
    parser = SlideParser(html_path, sink=sink, body_present=body_present,
                         force_single=force_single, with_images=with_images)
    parser.feed(html)
    parser.close()
    return parser


def _prose(text):
    """去掉图片引用与注释后的正文，用于判断纯图片页。"""
    text = re.sub(r"!\[[^\]]*\]\((?:<[^>]*>|[^)]*)\)", "", text)
    return re.sub(r"<!--.*?-->", "", text, flags=re.S).strip()


def assemble(path, slides):
    """把逐页文本拼成最终的 markdown 文本。"""
    header = HEADER_TEMPLATE.format(
        name=path.name,
        count=len(slides),
        time=datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
    )
    # 空页用注释占位：不影响渲染，又能核对哪一页缺了内容
    parts = []
    for i, (_, text) in enumerate(slides, 1):
        text = text.strip()
        parts.append(text if text else f"<!-- 第 {i} 张幻灯片未提取到文字 -->")
    return header + "\n" + PAGE_SEPARATOR.join(parts) + "\n"


def process_one(arg):
    """处理单个文件：读入 → 提取（含落图）→ 写出 {原文件名}-提取.md。"""
    path = Path(arg)
    if not path.is_file():
        raise ExtractError(1, f"文件不存在：{path}")

    if path.suffix.lower() not in (".html", ".htm"):
        raise ExtractError(1, f"不支持的文件类型：{path.name}（仅支持 .html / .htm）")

    try:
        html = path.read_text(encoding="utf-8-sig", errors="replace")
    except OSError as e:
        raise ExtractError(2, f"读取失败：{path.name}（{e}）")

    out = path.with_name(f"{path.stem}-提取.md")  # 输出到源文件同目录
    sink = None
    if WITH_IMAGES:
        sink = img_assets.ImageSink(out, ASSETS_ROOT or None, PREFIX or None)

    parser = extract(html, path, sink=sink, with_images=WITH_IMAGES)
    slides = parser.slides
    if not any(text.strip() for _, text in slides):
        raise ExtractError(
            2, f"HTML 未提取到内容：{path.name}；"
               "若内容由脚本动态渲染，请改用浏览器打开后另存，或改用 MinerU API"
        )

    content = assemble(path, slides)
    try:
        out.write_text(content, encoding="utf-8")
    except OSError as e:
        raise ExtractError(2, f"写出失败：{out.name}（{e}）")

    # 汇报统计信息，供调用方（模型/用户）核对提取质量
    chars = sum(len(text) for _, text in slides)
    extra = f"，{sink.summary()}" if sink else "，未插入图片"
    print(f"[成功] {path.name} → {out.name}（{len(slides)} 页，共 {chars} 字{extra}）")
    if parser.missing:
        shown = "、".join(parser.missing[:5])
        print(f"[提醒] 缺失图片 {len(parser.missing)} 个：{shown}")
    if sink is not None and sink.saved and not any(_prose(t) for _, t in slides):
        print("[提醒] 未提取到文字，可能为纯图片页；需要文字时建议改用 MinerU API")


def main():
    global WITH_IMAGES, ASSETS_ROOT, PREFIX

    # Windows 控制台默认可能是 GBK，强制 UTF-8 避免中文输出乱码/报错
    for stream in (sys.stdout, sys.stderr):
        if stream and hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")

    args = sys.argv[1:]

    if "-h" in args or "--help" in args:
        print(__doc__)
        sys.exit(0)
    if "--no-images" in args:
        WITH_IMAGES = False
        args = [a for a in args if a != "--no-images"]

    rest = []
    i = 0
    while i < len(args):
        arg = args[i]
        if arg == "--assets" and i + 1 < len(args):
            ASSETS_ROOT = args[i + 1]
            i += 2
            continue
        if arg.startswith("--assets="):
            ASSETS_ROOT = arg.split("=", 1)[1]
            i += 1
            continue
        if arg == "--prefix" and i + 1 < len(args):
            PREFIX = args[i + 1]
            i += 2
            continue
        if arg.startswith("--prefix="):
            PREFIX = arg.split("=", 1)[1]
            i += 1
            continue
        rest.append(arg)
        i += 1

    if not rest:
        print(__doc__)  # 打印用法说明
        print("[失败] 请提供至少一个 HTML 文件路径")
        sys.exit(1)

    worst = 0  # 记录最严重的退出码；全部成功时保持 0
    for arg in rest:
        try:
            process_one(arg)
        except ExtractError as e:
            print(f"[失败] {e.message}")
            worst = max(worst, e.code)
    sys.exit(worst)


if __name__ == "__main__":
    main()
