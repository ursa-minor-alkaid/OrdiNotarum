<h1 align="center">OrdiNotarum: General Note Organizer</h1>

<p align="center">
  <img src="https://img.shields.io/badge/version-2.1.1-blue" alt="version">
  <img src="https://img.shields.io/badge/update-2026.12.26-green" alt="update">
</p>

通用笔记整理技能，处理 OCR 识别笔记、课堂笔记、读书笔记等各类 markdown 笔记的整理与归档。

## 功能

| # | 功能      | 说明                                                                | 定义文件                                  |
| - | ------- | ----------------------------------------------------------------- | ------------------------------------- |
| 1 | PDF/PPT/Word/图片/HTML提取 | 调用脚本提取 PDF/PPT/DOC/图片/HTML 文字为提取稿（本地或 MinerU API；所有提取方式默认把页内图片落盘并插入提取稿，提取后按 imgformat 规范统一引用）；Word（.docx）本地转换为保留格式的 markdown；自包含 HTML 幻灯片用 `extract_html.py` 逐页提取文字并把图片、内联 SVG 与表格内图片落盘；只负责提取，后续整理与核对交由 `OrdiNotarum-wash`；提取失败如实告知，不编造 | `references/OrdiNotarum-extract.md`        |
| 2 | 噪音清理     | 清理原始文字稿（OCR 识别 / 录音转文字 / Word 提取稿 / PDF/PPT 提取稿 / HTML 提取稿）：修错别字、修口音、公式转 LaTeX、去除提取噪音与署名权属信息，并用本篇前文已出现的实体消解跨句跨段悬空指代（仅本地消歧、不联网，无法判定时用 `<mark>` 标注）；按正文体量估算约 6000 至 7000 字/词为一个分割单位，超过时按章节与小节标题边界切分、同一条回复内并行派出全部窗口的子智能体，主 agent 派发前备齐跨窗实体追踪表、全部返回后归并并拼装校验，子智能体不可用时降级分批并如实汇报；在原文件上修改后重命名为 `{原文件名}-去噪.md`；不添加内容，除上述指代还原与噪音删除外不改动正文             | `references/OrdiNotarum-wash.md`         |
| 3 | 规范化整理   | 将笔记重组为结构清晰的标准化笔记（`{原文件名}-标准化.md`）：有以往整理笔记则参考其格式，否则按笔记逻辑自行组织；仅调序不改内容，疑点用 `<mark>` 标注 | `references/OrdiNotarum-standardize.md`    |
| 4 | 导出 PDF / Word | 把单个笔记或整个目录批量导出为 PDF 或 Word：PDF 版式复用本机 MPE 扩展自带的样式与 mermaid 资源，分普通与紧凑两档（普通档默认，正文 10pt、标题 H1~H6 20/18/16/14/13/12pt、文档标题 24pt、标题行距 1.3、正文行距 2 倍、上下边距 1cm、图片显式宽度收为 90%）；紧凑档沿用原紧凑字号（正文 9pt、标题 14/13/12/11.5/11/10.5pt、文档标题 19pt），行距 1.75、上下边距 0.5cm、图片显式宽度收为 70%，代码块自动换行并使用浅灰底；Word 由 python-docx 生成，忠实还原标题等级、文字高亮与背景色、图片、表格、列表等；源笔记只读 | `references/OrdiNotarum-export.md`       |
| 5 | B站/YouTube 音视频下载与通义听悟转写 | 给定 B 站或 YouTube 网址，经 `fetch_media.py` 默认只下载最佳音频流并保留音频原文件（如 `.m4a`，不下载视频、不转码；需要视频时加 `--with-video` 下载视频与音频并抽 MP3），经 `tingwu_transcribe.js` 驱动通义听悟网页端转写并导出 docx，再由 `extract_docx.py` 与 `OrdiNotarum-wash` 生成每讲一个 Markdown 归档到 `resources/{课程名称}-视频文字提取稿/`；登录态与状态保存在 `local/tingwu/`，不点击付费入口、不改动已有任务、不破解验证码、不走代理 | `references/OrdiNotarum-media.md` |

向已有笔记中添加内容（add）与为图片生成描述（depict）由 `NovumVolume` 技能负责；本技能只处理从原始材料到整理稿、提取稿和导出成品的流程。

## 脚本

| 脚本                         | 说明                                                                                                                                                                                                                                              |
| -------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `scripts/extract_pdf_pptx.py` | 本地提取 PDF/PPTX 全部文字与页内图片（PDF 内嵌位图、PPT 图片形状，SVG 优先取原件），生成 `{原文件名}-提取.md`；图片写入 `assets/images/{前缀}-figs/` 与 `assets/svgs/{前缀}-svgs/`，同图只落一份；分页/分幻灯片以 `---` 分隔，保留 PPT 演讲者备注；`--no-images` 关闭图片；既无文字也无图片时退出码 2 |
| `scripts/extract_docx.py`   | 本地提取 Word（.docx）为 markdown，保留标题层级、列表、行内格式、表格与内嵌图片；图片写入 `assets/images/{前缀}-figs/`（SVG 为 `assets/svgs/{前缀}-svgs/`），同图只落一份；楷体批注转淡灰色 mark，霞鹜文楷正文不误伤；支持目录批量、去文件名版本号、指定输出目录与后缀；旧版 .doc 不支持，退出码 1 并提示另存为 .docx |
| `scripts/extract_html.py`   | 本地提取自包含 HTML 幻灯片的逐页文字，生成 `{原文件名}-提取.md`；`class` 含独立单词 `slide` 的 `section` / `div` / `article` 视为一页，页间以 `---` 分隔；表格单元格以 ` \| ` 分隔；图片（含 data URI、相对路径与表格内图片）与内联 SVG 落盘到 `assets/images/{前缀}-figs/` 与 `assets/svgs/{前缀}-svgs/`，正文写 `![](...)`；支持 `--no-images` / `--assets` / `--prefix`；只依赖标准库 |
| `scripts/mineru_api.py`    | MinerU 精准解析 API（云端备选），适用于扫描件、复杂版式；支持 PDF/PPT/DOC 及图片（png/jpg/jpeg/jp2/webp/gif/bmp）OCR，支持多文件批量（每批 ≤ 50 个）与指定页码解析；默认输出 Markdown 并把结果包中正文引用的图片落盘到 `assets/images/{笔记序号}-figs/`（SVG 为 `assets/svgs/{笔记序号}-svgs/`）、正文引用改写为相对路径，`--no-images` 关闭图片输出；`--save-json` 时额外保存 `content_list.json` 与 `layout.json`；Token 通过 PowerShell 配置到环境变量 `MINERU_API_TOKEN` |
| `scripts/md2pdf.py`        | 批量把 markdown 笔记导出为 PDF，版式复用本机 MPE 扩展样式：无头 Chrome 打印，样式与 mermaid 取自本机 MPE 扩展，公式用 KaTeX 渲染并内嵌字体；普通档为默认（正文 10pt、标题 20/18/16/14/13/12pt、文档标题 24pt、标题行距 1.3、正文行距 2 倍、图片宽度 90%），`--compact` 切紧凑档（正文 9pt、标题 14/13/12/11.5/11/10.5pt、文档标题 19pt、行距 1.75、上下页边距减半、图片宽度 70%）；代码块自动换行并使用浅灰底；导出后自检整页缩放并在汇总中单独提示；需要本机已装 MPE 扩展与 Chrome/Edge，不下载依赖，源笔记只读 |
| `scripts/md2docx.py`       | 批量把 markdown 笔记导出为 Word（.docx）：python-docx 原生构建，还原 Heading 1-6 标题样式、加粗/斜体/删除线/下划线、`<mark>` 与 span 的任意背景色文字底纹、行内代码与代码块、引用、嵌套列表、表格、超链接与图片（本地/远程/data URI，按版心缩放）；公式转成 Word 原生公式对象（OMML），转换失败时退回 LaTeX 原文；基础依赖 `python-docx`、`markdown-it-py`，公式的附加依赖见“导出 Word”；源笔记只读 |
| `scripts/fetch_media.py`   | 下载 B 站或 YouTube 单视频、合集或播放列表：默认只下载最佳音频流，跳过视频下载、合并与转码，保留音频原文件（如 `.m4a`）；`--with-video` 才下载最低画质视频与最佳音频并合并 mp4，ffmpeg 抽取 MP3（默认 192k）并默认保留视频，`--no-keep-video` 在抽完 MP3 后删除视频；`--audio-only` 为兼容别名，与 `--with-video` 同时给出退出码 1；单视频网址默认只处理该 bvid，`--season` 才用 `view` 接口内嵌 `ugc_season` 展开合集（失败回退单个 bvid），B 站空间合集页通过合集列表接口枚举；下载后校验产物（默认须为单个音频文件，`--with-video` 须为含音视频流的单个 mp4）；续跑记录写入 `<project_root>/local/tingwu/fetch-archive.txt`；依赖 `yt-dlp` 与 `ffmpeg`（可用环境变量 `FFMPEG_PATH` 指定文件或目录，路径同时以 `--ffmpeg-location` 传给 yt-dlp），缺失时退出码 3 |
| `scripts/tingwu_transcribe.js` | 驱动通义听悟网页端批量转写 MP3/M4A 并导出 docx（默认输入 `archives/视频、音频资料下载/{课程名称}/*.mp3` 与 `*.m4a`，默认输出 `archives/视频文字提取稿/{序号}-{标题}.docx`）：Node.js ≥ 18 与 playwright 驱动系统 Chrome，登录态与状态保存在 `<project_root>/local/tingwu/`；固定语言「中英文自由说」、固定导出 docx；首次与过期需人工扫码，额度不足停止提交，轮询以 `getTransResult` 为权威并带超时 |

## 使用

### 安装

- 从本仓库的 GitHub Release 下载 `OrdiNotarum.zip`，上传到 Agent 客户端的技能上传/安装界面
- 或直接把 `OrdiNotarum.zip` 发送给模型，由其在客户端完成安装
- 在仓库根目录生成安装包：`python -c "import zipfile,pathlib; z=zipfile.ZipFile('OrdiNotarum.zip','w',zipfile.ZIP_DEFLATED); files=[pathlib.Path('SKILL.md'),*sorted(pathlib.Path('references').rglob('*.md')),*sorted(pathlib.Path('scripts').rglob('*.py'))]; [z.write(p,p.as_posix()) for p in files if '__pycache__' not in p.parts]; z.close()"`

### 在对话中激活

对模型说"整理笔记"、"把这个 PPT 整理成文档"等即可触发对应功能；技能入口与各功能的详细规范见 `SKILL.md` 与 `references/`

MinerU 提取默认把结果包中正文引用的图片落盘并插入提取稿（写入提取稿同目录的 `assets/images/{笔记序号}-figs/`，SVG 为 `assets/svgs/{笔记序号}-svgs/`），本地脚本（PDF/PPT、Word、HTML）同样落盘；落盘后按 `TexturaNexus` 技能的 imgformat 规范计算显示宽度，并把引用统一为 `<img src="..." width = {显示宽度}px>`。用户声明不插入图片时才加 `--no-images`。需要保留版式 JSON 时，必须在对话中明确说明（如"保留版式信息""同时保留 JSON"），否则不会生成。

文件夹结构与文件归类的整理已独立为 `TexturaNexus` 技能，此类请求在其下处理。

笔记的补充完善与逻辑调整不在本技能范围内；需要向已有笔记增补内容时改用 `NovumVolume`。

### 配置 MinerU API

云端提取（`scripts/mineru_api.py`）需配置 Token；本地提取（`extract_pdf_pptx.py`、`extract_docx.py`、`extract_html.py`）无需配置。

Token 由环境变量 `MINERU_API_TOKEN` 提供，脚本不读磁盘上的 Token 文件。创建 Token、用 PowerShell 写入环境变量、验证与常见报错的完整步骤见 Syntacis 仓库根 `docs/接口配置.md` 的「MinerU 云端提取（OrdiNotarum）」一节。

### 导出 PDF（需自行安装 MPE 扩展）

PDF 导出复用本机 Markdown Preview Enhanced（MPE）扩展自带的主题样式与 mermaid 渲染库，使用前需要准备：

1. **在本地的类 VS Code 客户端中自行安装 [Markdown Preview Enhanced](https://marketplace.visualstudio.com/items?itemName=shd101wyy.markdown-preview-enhanced) 扩展**（Trae / VS Code / Cursor 等任一即可）。脚本会自动搜索该扩展的安装目录并复用其中的样式与图表资源；未安装时脚本直接报错，并提示安装扩展或手动指定路径。
2. 本机需装有 Chrome / Edge / Chromium 之一，用于无头打印。

使用方式：

```bash
python scripts/md2pdf.py <文件或目录> [--out 输出目录] [--theme github-light] [--paper A4]
```

输出默认放在源文件同目录、与源文件同名；完整选项与降级行为见 `references/OrdiNotarum-export.md`。

已知差异：公式与 mermaid 图正常渲染；代码块无语法高亮；`tikz` 代码块不渲染（MPE 的 tikz 引擎在扩展内部，外部脚本无法调用），在 PDF 中以代码文本呈现。

#### 注意：整页字号缩放

Chrome 打印时会先按文档所需宽度排版，再整页等比缩到纸面。笔记里一旦出现「无法再压缩」的宽内容，整页字号会一起缩小（实测 0.68 ~ 0.88 倍，10pt 正文变成 6.8 ~ 8.8pt）。此时边距、页数、排版都正常，单独看一份 PDF 很难察觉。

脚本已处理最常见的情况：KaTeX 隐藏的 MathML 副本、宽表、超长行内代码。仍可能触发缩放的场景：

- 多层缩进列表中的行间公式 `$$...$$`，且公式本身较宽
- 不含空格的超长单词、路径、哈希或 base64 串
- 其他不可断行、总宽度超过 658 px（A4、左右 1.8cm 边距下的版心宽度）的内容

每次导出结束后，脚本会读取 PDF 内容流反推缩放系数；受影响的文件标记为 `[缩放]`，并给出实际倍数与正文字号。看到该标记时，按对应内容处理后再重跑：宽公式移出列表或拆成多行，宽表拆成两张或缩短单元格文字，长串手动断行。缩放消失后页数会明显增加，这是字号恢复到设计值后的预期结果，不是导出异常。

### 导出 Word

Word 导出不依赖 MPE 扩展，基础依赖为两个 Python 库（缺失时脚本会提示安装）：

```bash
pip install python-docx markdown-it-py
```

公式转换需要 `latex2mathml`（首次运行时脚本自动安装）和本机 Office 的 `MML2OMML.XSL`（自动查找，可用 `--omml-xsl` 指定）；缺少任一条件时公式退回 LaTeX 原文。

使用方式：

```bash
python scripts/md2docx.py <文件或目录> [--out 输出目录] [--skip-existing] [--exclude 正则] [--omml-xsl 路径]
```

输出默认放在源文件同目录、与源文件同名的 .docx。还原效果：

- 标题 `#` ~ `######` 对应 Word 内置 Heading 1-6 样式，可直接生成导航目录
- `<mark>` 与 `<span style="background-color:...">` 按原色还原为文字底纹（淡粉、淡灰、黄色等均可），同时支持 span 字体颜色
- 图片内嵌插入（相对路径、远程 URL、data URI）；尊重 markdown 中 `<img width=...>` / `style="width:..."` 指定的尺寸（px/%/cm 等单位），未指定时按原生大小、超版心自动等比缩放；实际插入宽度取该尺寸的 85%
- 加粗 / 斜体 / 删除线 / 下划线、行内代码与代码块、引用、嵌套有序无序列表、表格、超链接均按 Word 原生格式构建
- 正文 8.5 号字、1.1 倍行距、段后 3pt，代码 8 号字；标题字号 13 ~ 9.5，全文第一个一级标题居中并放大到 18 号加粗；页边距左右 1.8cm、上下 1cm；表格文字与正文同号
- 公式转成 Word 原生公式对象（OMML），多行 `aligned` 环境按行拆分；无法转换时以 Cambria Math 保留 LaTeX 原文并在汇总中计数
- mermaid 与 `tikz` 代码块保留为代码文本；缺失图片以红色提示文字占位并在汇总中计数

完整说明见 `references/OrdiNotarum-export.md`。

### 音视频下载与通义听悟转写

依赖：`yt-dlp`、`ffmpeg`（下载与转音频；`tingwu_transcribe.js` 可选依赖同目录或 PATH 中的 `ffprobe`，用于估算 m4a 时长），Node.js ≥ 18、`playwright`（通过 `NODE_PATH` 指向其所在 `node_modules`）与系统 Chrome（听悟网页端转写）。

- 下载默认只取最佳音频流（B 站通常为 `.m4a`），不下载视频也不转码；需要视频或 mp3 时加 `--with-video`（下载最低画质视频并抽取 mp3，默认保留视频，配合 `--no-keep-video` 删除视频）
- 首次使用需要人工扫码登录通义听悟；登录态保存在 `<project_root>/local/tingwu/chrome-profile`，跨天复用，会话过期时脚本暂停并等待再次扫码
- 每日登录获得 10 小时转写时长，可累积，上限 400 小时；额度不足时停止提交后续讲次，页面提示额度用完时脚本停止且不点击付费入口；失败的提交不扣额度
- 转写固定导出 docx，默认输出到 `<project_root>/archives/视频文字提取稿/`；随后用 `extract_docx.py --suffix 提取` 提取，并按 `OrdiNotarum-wash` 规则默认清洗，归档到 `<project_root>/resources/{课程名称}-视频文字提取稿/`

完整流程、脚本选项与安全约束见 `references/OrdiNotarum-media.md`。

### 笔记工作流

- 圆柱：输入资料
- 平行四边形：人工处理
- 圆角矩形：LLM + skill 处理
- 长 D 形：其他 skill

```mermaid
---
config:
  theme: redux
  layout: dagre
---
flowchart TB
    n1["待OCR资料"] --> n2["extract"]
    n2 --> n3["wash"]
    n4["录音文件"] --> n5["转文字"]
    n5 --> n3
    n3 --> n6["standardize"] & n11["NovumVolume-add"]
    n7["临时电子笔记"] --> n6 & n11
    n6 --> n8>"核心笔记文件"]
    n8 --> n17["resenote"] & n12["自行整理"]
    n11 --> n8
    n17 --> n12
    n13["补充图片"] --> n8
    n12 --> n14["export"] & n15["部分手动导出"]
    n16["code-fig"] --> n8

    n1@{ shape: cyl}
    n2@{ shape: rounded}
    n3@{ shape: rounded}
    n4@{ shape: cyl}
    n5@{ shape: lean-r}
    n6@{ shape: rounded}
    n11@{ shape: delay}
    n7@{ shape: cyl}
    n17@{ shape: delay}
    n12@{ shape: lean-r}
    n13@{ shape: lean-r}
    n14@{ shape: rounded}
    n15@{ shape: lean-r}
    n16@{ shape: delay}
    style n1 fill:#BBDEFB,stroke:#2962FF
    style n4 stroke:#2962FF,fill:#BBDEFB
    style n5 fill:#C8E6C9,stroke:#00C853
    style n7 stroke:#2962FF,fill:#BBDEFB
    style n8 fill:#FFCDD2,stroke:#D50000
    style n17 fill:#FFF9C4,stroke:#FFD600
    style n12 stroke:#00C853,fill:#C8E6C9
    style n13 stroke:#00C853,fill:#C8E6C9
    style n15 stroke:#00C853,fill:#C8E6C9
    style n16 fill:#FFF9C4,stroke:#FFD600
```

### 作为子模块使用

本仓库以 Git 子模块形式纳入 Syntacis 插件（路径 `skills/OrdiNotarum`），自身保留独立仓库与完整历史。

- 克隆父仓库：`git clone --recurse-submodules https://github.com/ursa-minor-alkaid/Syntacis.git`
- 已克隆的父仓库：`git submodule update --init --recursive`
- 在子模块内提交并推送后，回到父仓库执行 `git add skills/OrdiNotarum` 并提交，以更新 gitlink

