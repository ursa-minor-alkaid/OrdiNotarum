---
name: "OrdiNotarum"
description: "通用笔记整理相关技能，包括：初始化并整理笔记（OCR结果）、将笔记规范化整理、提取PDF/PPT/Word/图片/HTML内容并整理成文、将笔记批量导出为 PDF 或 Word、B站/YouTube 音视频下载与通义听悟转写等；用户说有关笔记整理时，使用该技能"
---

# 通用笔记整理助手

这个技能帮助用户处理各类笔记相关的事项，包括整理、规范化和格式化

## 路径默认值与共享规范

| 占位 | 含义 |
|---|---|
| `<plugin_root>` | 插件安装根目录，即同时包含 `plugin.json` 与 `skills/` 的目录；由本技能 `SKILL.md` 所在目录上溯两级定位 |
| `<project_root>` | 使用插件的项目根目录；识别顺序为环境变量 `SYNTACIS_PROJECT_ROOT` → 命令行参数 `--project-root` → 当前工作目录 |

- 写入文件时读取 `<plugin_root>/shared/fileops/fileops.md`：目标不存在时新建，已存在时覆盖写入，不另存副本、不创建备份。
- 只有 `wash`、`standardize` 在体量超过约 7000 字/词时调用 `<plugin_root>/shared/fileops/divide&conquer.md` 分块处理，由主 agent 用 LLM 判断切分，不调用脚本、不按行数切分；其余模块不调用分块处理逻辑。

## 触发条件/使用场景

当用户需要：

- 整理一个或多个原始markdown笔记文档（通常是OCR识别结果）
- 要求整理笔记
- 要求将笔记规范化整理 / 生成整理版
- 要求将 PDF/PPT/Word/图片/HTML 的内容提取或整理出来（形成整理文档）
- 要求把笔记导出为 PDF 或 Word（单个文件或整个目录批量导出）；只说"导出笔记"未指定格式时，先询问需要 PDF、Word 还是两者都要
- 给出 B 站或 YouTube 网址，要求下载音视频并转成文字稿
- 要求把课程音视频批量转成文字稿（通义听悟转写）

---

## 功能与引用指引

本 Skill 包含五个核心功能模块，分别定义在 `references/` 目录下的独立文件中。请根据用户的具体需求，查阅对应文件并按其规范执行。

模块选择判据：已有文档（PDF/PPT/Word/图片/HTML）提取文字选 `extract`；原始文字稿或提取稿需要清洗去噪选 `wash`；需要重组为规范化笔记选 `standardize`；需要导出 PDF 或 Word 选 `export`；提供 B 站或 YouTube 网址、或要求把课程音视频批量转成文字稿（通义听悟转写）选 `media`。无法判断时先询问用户；需求不属于任一模块时说明依据并指向正确模块或技能。

文件夹结构与文件归类的整理已独立为 `TexturaNexus` 技能，本 Skill 不再涉及；遇到此类请求时改用该技能。

向已有笔记中添加内容（add）与为图片批量生成描述（depict）已独立为 `NovumVolume` 技能，本 Skill 不再涉及；遇到此类请求时改用该技能。

### 1. 初始化并整理笔记

适用于：用户要求从零整理原始笔记文字稿（OCR 识别结果或录音转文字内容），生成规范的笔记文档。

请查阅 `references/OrdiNotarum-wash.md`，其中详细定义了：

- 输入来源说明（OCR 识别结果 / 录音转文字内容 / Word 提取稿 / HTML 提取稿，各自的典型错误类型与预处理情况）
- 处理流程与规模判定（按 `<plugin_root>/shared/fileops/divide&conquer.md` 用 LLM 估算正文体量，约 6000 至 7000 字/词为一个分割单位；超过时按章节与小节标题边界切分，全部窗口在同一条回复内并行派出子智能体，不设每波数量上限，全部返回后统一汇总；主 agent 负责估算与切分、派发前备齐跨窗实体与术语追踪表、跨窗归并、拼装写回与跨窗校验；不支持子智能体或调用失败时降级为主 agent 分批处理，并如实汇报）
- 输出文件命名规则（`{原文件名}-去噪.md`）
- 错别字与口音修正原则（仅修正明显错误，保持原文意思不变，不调整原文顺序）
- 公式的 LaTeX 转写、去除提取噪音、去除署名与权属信息的规则与示例
- 文内指代消歧规则（只用本篇前文已出现的实体替换跨句、跨段悬空指代，禁止联网与外部补全；无法判定的用 `<mark>` 标注）
- 完整性核对（元素计数与章节窗口覆盖率）与内容完整性等注意事项

### 2. 笔记规范化整理（标准化）

适用于：用户要求将已有笔记重新组织为结构清晰、逻辑完整的标准化笔记（格式自适应）。

请查阅 `references/OrdiNotarum-standardize.md`，其中详细定义了：

- 输出文件命名规则（`{原文件名称}-标准化.md`）
- 格式确定规则（有以往整理好的笔记则参考其格式；没有或用户没说，则按笔记逻辑内容自行组织）
- 规模判定与处理流程（按 `<plugin_root>/shared/fileops/divide&conquer.md` 用 LLM 估算正文体量，约 6000 至 7000 字/词为一个分割单位；超过时按章节与小节标题边界切分，全部窗口在同一条回复内并行派出子智能体，不设每波数量上限，全部返回后统一汇总；主 agent 负责估算与切分、全局大纲与约定表、片段合并与跨窗校验；不支持子智能体或调用失败时改为主 agent 分批处理，并如实汇报处理方式）
- 通用模板、分类标准与分层要求、标题粒度与板块合并规则（层级不超过 `###`、`##`/`###` 的最小内容量阈值、单链消除与空壳标题禁止、输出前自检清单）
- 完整性核对（计数对比与章节窗口覆盖率）与内容处理约束（不得删改已有内容，仅调整顺序和逻辑）

### 3. PDF/PPT/Word/图片/HTML 内容提取（extract）

适用于：用户要求将 PDF/PPT/Word/图片/HTML 的内容提取、整理出来（如"把这个 PPT 整理成文档""提取这个 PDF 的内容""把这张图片里的文字提取出来""把 Word 笔记转成 markdown""把这个 HTML 幻灯片提取成笔记"）。

请查阅 `references/OrdiNotarum-extract.md`，其中详细定义了：

- 提取脚本调用（先本地脚本，失败或效果差时改用 MinerU API）；整理环节交由 `OrdiNotarum-wash` 完成（HTML 提取稿与 PDF/PPT 提取稿同样按提取噪音规则整理）
- 提取脚本说明（`scripts/` 下的本地 PDF/PPT 脚本、本地 Word 脚本、本地 HTML 提取脚本、MinerU API 四种方式；均已实现）
- Word 本地提取（`extract_docx.py`：`.docx` 转 markdown，保留标题层级、列表、行内格式、表格与内嵌图片；楷体批注转淡灰色 `<mark>`，霞鹜文楷正文不误伤；支持目录批量、`--strip-version` 去版本号、`--out` 指定输出目录）
- HTML 本地提取（`extract_html.py`：自包含 HTML 幻灯片逐页提取文字，图片（含 data URI）、内联 SVG 与表格内图片落盘，直接产出 `{原文件名}-提取.md`；只依赖标准库）
- 图片落盘规则（本地脚本与 MinerU 一致：位图写入 `assets/images/{笔记序号}-figs/`，SVG 写入 `assets/svgs/{笔记序号}-svgs/`，文件名为 `{笔记序号}-{序号}.{原扩展名}`，同图只落一份；用户声明不插入图片时才加 `--no-images`）
- MinerU 支持的输入类型（PDF/PPT/DOC 及图片 png/jpg/jpeg/jp2/webp/gif/bmp；可直接上传图片做 OCR 提取文字）
- MinerU 支持一次上传多个文件批量提取（PDF 与图片可混用，每批 ≤ 50 个、官方单批上限 200 个，各文件分别输出）
- MinerU Token 配置（用 PowerShell 把 Token 写入用户环境变量 `MINERU_API_TOKEN`；脚本不读磁盘 Token 文件，未配置时会给出配置指引）
- MinerU 图片输出的特有边界（只落盘正文实际引用的图片，结果包中未被引用的只提示数量；`--no-images` 时不改写正文，保持 MinerU 原始相对路径）
- MinerU 的可选 JSON 输出（默认不保存任何 JSON；仅当用户显式要求保留版式/结构信息时才加 `--save-json`，额外保存 `content_list.json` 与 `layout.json` 旁证文件，不保存 `model.json`）
- 提取后的图片引用标准化（图片落盘后，读取 `skills/TexturaNexus` 下的 `references/TexturaNexus-imgformat.md`，用 `scripts/img_size.py` 计算显示宽度，把引用统一为 `<img src="相对路径" width = {显示宽度}px>`；本地脚本与 MinerU 提取均适用；该规范无法读取或标准化未能完成时，如实告知用户与原因，不得静默跳过）
- 提取失败处理（无法提取或结果为空时必须如实告知，不得编造）
- 提取文件命名规则（`{原文件名}-提取.md`）与不删除原始提取文件等注意事项

### 4. 笔记批量导出 PDF / Word（export）

适用于：用户要求把笔记导出为 PDF 或 Word，或要求把某个目录下的笔记批量导出为 PDF / Word；只说"导出"未指定格式时先确认格式。

请查阅 `references/OrdiNotarum-export.md`，其中详细定义了：

- 两种导出脚本：`scripts/md2pdf.py`（PDF；版式复用本机 MPE 扩展自带的样式与 mermaid 资源，分普通与紧凑两档：普通档为默认，正文 10pt、标题 H1~H6 20/18/16/14/13/12pt、文档标题 24pt、标题行距 1.3、正文行距 2 倍、图片显式宽度 90%；`--compact` 为紧凑档，正文 9pt、标题 14/13/12/11.5/11/10.5pt、文档标题 19pt、行距 1.75、上下页边距减半、图片显式宽度 70%；代码块自动换行并使用浅灰底）与 `scripts/md2docx.py`（Word；python-docx 生成 .docx，还原标题等级、`<mark>` / span 文字高亮与背景色、图片插入、表格、列表、引用等；公式转 Word 原生公式对象；源笔记只读）
- 前置条件（PDF 需用户自行安装 Markdown Preview Enhanced 扩展且本机有 Chrome/Edge；Word 需 `pip install python-docx markdown-it-py`，公式另需 latex2mathml（首次运行自动安装）与本机 Office 的 `MML2OMML.XSL`，不需要扩展）
- 常用选项（通用：`--out`、`--skip-existing`、`--exclude`；PDF 专有：`--compact`、`--theme`、`--paper`、`--margin`、`--wait` 等；Word 专有：`--omml-xsl`）
- 渲染情况与降级行为（PDF：公式在解析前抽取并由 KaTeX 渲染，支持 `array` 等多行环境；Word：公式经 latex2mathml + MML2OMML.XSL 转为 OMML，多行环境按行拆分，转换失败时以 Cambria Math 按原 LaTeX 文本呈现并计数；`tikz` 两种格式均不渲染；mermaid 仅 PDF 渲染；Word 中缺失图片插入红色提示并计数；未装基础依赖时报错退出）
- 失败处理要求（如实告知，不得声称已完成导出）

### 5. B站/YouTube 音视频下载与通义听悟转写（media）

适用于：给出 B 站或 YouTube 网址，要求下载音视频并转成文字稿；或要求把课程音视频批量转成文字稿（通义听悟转写）。

请查阅 `references/OrdiNotarum-media.md`，其中详细定义了：

- 前置确认（网址、课程名称、是否清洗默认清洗、是否需要下载视频默认只下载音频）与强制两阶段流程（先出方案并暂停，确认后再执行）
- 目录与产物约定（视频音频在 `<project_root>/archives/视频、音频资料下载/{课程名称}/`，docx 在 `<project_root>/archives/视频文字提取稿/`，Markdown 在 `<project_root>/resources/{课程名称}-视频文字提取稿/`，登录态与状态在 `<project_root>/local/tingwu/`）
- 下载脚本（`scripts/fetch_media.py`：默认只下载最佳音频流，跳过视频下载、合并与转码，保留音频原文件如 `.m4a`；`--with-video` 才下载最低画质视频与最佳音频并合并 mp4、ffmpeg 抽 MP3，`--no-keep-video` 在 `--with-video` 下抽完删除视频；`--audio-only` 为兼容别名；单视频网址默认只处理该 bvid，`--season` 才用 `view` 接口内嵌讲次枚举合集，失败回退单个 bvid；下载后校验产物；断点续跑与常用选项）
- 转写脚本（`scripts/tingwu_transcribe.js`：Node 与 playwright 驱动通义听悟网页端，首次人工扫码登录与登录态复用，额度规则与守卫，MP3 帧头估算失败时用可选 ffprobe 读取 m4a 时长，`getTransResult` 完成判据、卡死判定与重传一次，固定导出 docx）
- 通义听悟登录、额度与网页端判据，以及不点击付费入口、不改动已有任务、不破解验证码、不走代理等安全护栏
- docx → Markdown 流程（`extract_docx.py --suffix 提取` 提取、默认按 `OrdiNotarum-wash` 清洗、归档到 `resources/` 与中间产物归档）
- 汇报项（完成数、失败项与原因、每讲耗时、额度消耗、产物路径）

---

## 文字输出风格全局约束

**修改或写入新内容**时（不写入和修改时，要求遵循各个功能模块的规范），要求：

<important>

- 禁止使用以下句式或类似的句式：
  - `一句话/一句话总结`
  - `先说结论`
  - `不是……而是`
- 禁止过度口语化，禁止反复累赘
- 减少第二人称（如“你”、“你的”、“你的”等）的使用
- 用语清晰，非必要不使用比喻
- 非必要不使用破折号 `——`，需要使用破折号的地方考虑能否使用别的符号代替
- 不是引用的部分不要使用引用代码块 `>`

</important>

