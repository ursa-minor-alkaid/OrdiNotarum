# PDF/PPT/Word/图片/HTML 内容提取

## 功能定义

将 PDF/PPT/Word/图片/HTML 文件中的文字内容提取出来，生成提取稿（中间文档）。本功能**只负责提取**：提取稿**不是最终笔记**，后续通过 `OrdiNotarum-wash`（初始化整理，含修错别字、去噪、公式转写等整理规则）将其转化为笔记，或通过 `NovumVolume-add`（添加内容）归入已有母笔记。Word（.docx）由 `extract_docx.py` 本地转换并保留格式；HTML 幻灯片由 `extract_html.py` 逐页提取文字并把图片与内联 SVG 落盘；PDF/PPT 由 `extract_pdf_pptx.py` 提取文字与内嵌图片。MinerU 云端提取默认把结果包中正文引用的图片一并落盘并改写引用，仅当用户声明不插入图片时才加 `--no-images` 跳过；JSON 版式信息为可选项，仅在用户显式要求时接收。

所有提取方式共用同一套图片规则：图片落盘到 `assets/images/{笔记序号}-figs/`（SVG 为 `assets/svgs/{笔记序号}-svgs/`），正文写 `![](相对路径)`；能取得版面尺寸的提取方式（PDF/PPT）同时把每张图在原始页面上的宽度占比写入图片目录的 `layout.json`。提取完成后按 `TexturaNexus` 技能的 imgformat 规范计算宽度并统一改写为 `<img src="..." width = {显示宽度}px>`。

---

## 调用脚本提取（文字提取）

1. **选择提取方式**：`scripts/` 目录下提供以下脚本：
   - `scripts/extract_pdf_pptx.py`：本地 Python 脚本直接提取（适用于**文字版** PDF/PPT，含内嵌图片；详见下文「PDF/PPT 提取」一节）
   - `scripts/extract_docx.py`：本地 Python 脚本把 **Word（.docx）** 转换为 markdown（保留格式信息与内嵌图片；详见下文「Word 提取」一节）
   - `scripts/extract_html.py`：本地 Python 脚本逐页提取 **HTML 幻灯片**的文字，并把图片与内联 SVG 落盘（详见下文「HTML 提取」一节）
   - `scripts/mineru_api.py`：调用 MinerU 精准解析 API 提取（适用于扫描件、复杂版式；支持 PDF/PPT/DOC 及**图片**，且支持**一次上传多个文件批量提取**；需先配置 Token；默认输出 Markdown 并把正文引用的图片落盘、改写引用，`--no-images` 关闭图片输出，JSON 需显式开启）
   - 默认先尝试本地脚本；失败或效果差时再改用 MinerU API（旧版 `.doc` 本地脚本不支持：请先用 Word 另存为 `.docx`，或改用 MinerU API）
2. **运行脚本提取文字**，生成提取文件：
   - 输出位置：与源文件同一目录
   - 命名规则：`{原文件名}-提取.md`（或 .txt）
   - 可选 JSON 旁证：MinerU 默认不保存 JSON；仅当用户显式要求保留版式/结构信息时，调用时加 `--save-json`，额外生成 `{原文件名}-提取-content_list.json` 与 `{原文件名}-提取-layout.json`
   - 图片：默认把正文引用的图片落盘到提取稿同目录的 `assets/images/{笔记序号}-figs/`（SVG 为 `assets/svgs/{笔记序号}-svgs/`），并把正文引用改写为相对路径；用户声明不插入图片时加 `--no-images`（各脚本的具体语义见「图片落盘规则」）
3. **图片引用标准化（所有提取方式必做）**：图片落盘后，读取 `TexturaNexus` 技能的 `references/TexturaNexus-imgformat.md`，按其规则计算显示宽度，把提取稿中的图片引用统一为 `<img src="相对引用路径" width = {显示宽度}px>`。该规范无法读取或标准化未能完成时，如实告知用户与原因，不得静默跳过（详见下文「提取后的图片引用标准化」）
4. **写入与覆盖规则**：按 `<plugin_root>/shared/fileops/fileops.md` 执行，目标路径已存在时直接覆盖写入，不另存副本、不创建备份；脚本显式 `--skip-existing` 保留为跳过已存在同名输出的选项。
5. **失败处理（必须遵守）**：
   - 脚本无法运行、无法提取、或提取结果为空 → **必须如实告知用户**，说明具体原因
   - 如实告知用户，不要试图用其他方式替代提取
   - 不得编造、猜测或凭记忆补写文件内容
   - 可向用户建议排查方向：文件是否为扫描件、加密、损坏，路径或格式是否有误

---

## 图片落盘规则（通用）

本地提取脚本与 MinerU 使用同一套规则，由 `scripts/img_assets.py` 统一实现：

- 位图写入提取稿同目录的 `assets/images/{笔记序号}-figs/`，SVG 写入 `assets/svgs/{笔记序号}-svgs/`
- 文件名为 `{笔记序号}-{序号}.{原扩展名}`，扩展名保持原样，不改大小写
- 笔记序号取提取稿（或输出稿）文件名第一个 `-` 之前的内容；文件名不含 `-` 时取完整文件名；`extract_html.py` 可用 `--prefix` 覆盖
- 序号按图片在正文中首次出现的顺序从 1 连续编号，位图与 SVG 共用一套序号
- 同一图片被多次引用时只落盘一份，所有引用指向同一路径
- 正文引用写相对提取稿的相对路径，统一使用正斜杠 `/`；路径含空格时用 `![](<路径>)` 形式
- 版面占比写入 `{图片目录}/layout.json`：`{"version": 1, "images": {"L2-5.jpeg": {"page_frac": 0.308, "origin": "pdf"}}}`，`page_frac` 为该图在原始页面上的宽度占比（安置宽 ÷ 页宽）；无占比数据的图不写键，整批都无数据时不创建该文件。imgformat 的 `img_size.py` 会自动读取它还原图片相对大小，不需要额外参数
- `--no-images` 关闭图片输出，各脚本的占位方式：
  - `extract_pdf_pptx.py`：不落盘，纯图片页以 HTML 注释占位
  - `extract_docx.py`：按张输出 `<!-- 图片未提取 -->`
  - `extract_html.py`：正文只记 `[IMG]` / `[IMG:alt]` / `[SVG]`
  - `mineru_api.py`：不写出图片，正文引用保持 MinerU 原始相对路径

失败与边界：

- 图片落盘失败（磁盘权限、路径异常等）不中断文字提取，脚本打印提醒，对应位置写占位注释；不得声称图片已插入
- 本地图片文件缺失时，`extract_html.py` 写 `<!-- 图片缺失：原路径 -->` 并计数
- PDF 内联图（xref 0）、jpx/jbig2 等无法直接查看的格式会跳过并计数；PDF 没有可靠的图文相对位置，图片统一追加在该页文字之后
- 只落盘正文实际引用的图片；MinerU 结果包中未被引用的图片不写出，脚本在汇总中提示数量

---

## 提取后的图片引用标准化（必做）

图片落盘完成后，读取 `TexturaNexus` 技能的 `references/TexturaNexus-imgformat.md`，按其规则对刚生成的提取稿执行一遍图片引用整理。显示宽度由该技能的 `scripts/img_size.py` 计算，在 `skills/TexturaNexus` 目录执行：

```bash
python scripts/img_size.py <图片路径> [更多图片路径...]
```

- 图片已在 `assets/images/{笔记序号}-figs/`、文件名已符合规则时，不再移动或重命名，按 imgformat 的宽度规则计算显示宽度，并统一为 `<img src="相对引用路径" width = {显示宽度}px>`
- 图片目录内存在 `layout.json` 时，脚本自动按版面占比计算宽度（`rule` 为 `layout`）；没有该文件或其中无该图记录时按像素规则计算。两种情况的上限都是 650px（A4 版心宽），超过就会被渲染端的 `max-width:100%` 压成整页宽
- `width = ...px` 的空格写法逐字保留，不改写为 `width=...px`
- 提取稿里的 `![](<路径>)`（路径含空格）在改写时取尖括号内的路径写入 `src`，最终不再保留尖括号
- 只替换图片引用本身，不动缩进、列表符号、表格结构与正文其他内容
- 该规范文件无法读取、路径无法确定或标准化未能完成时，如实告知用户与具体原因，不得静默跳过，也不得声称已完成标准化
- 未插入图片（`--no-images`）或提取稿中没有图片引用时，跳过本步骤并在汇报中说明

---

## PDF/PPT 提取（本地 · scripts/extract_pdf_pptx.py）

从 PDF / PPTX 文件中提取全部文字与内嵌图片，生成 markdown 提取稿。适用于**文字版** PDF 与 PPT；扫描版 / 图片型 PDF 提取不到文字与图片时（退出码 2）改用 MinerU API。提取稿是「原始素材」，后续按 `OrdiNotarum-wash` 规则整理。脚本只读源文件，不改动源文件。

### 运行

```bash
python scripts/extract_pdf_pptx.py <文件路径> [更多文件路径...] [选项]
```

- 可一次传入多个文件逐个提取；单个文件失败只记录错误，不中断其他文件
- 仅支持 `.pdf` / `.pptx`；旧版 `.ppt` 不支持（退出码 1，提示先用 PowerPoint 另存为 `.pptx`）

### 输出内容

- 输出到源文件同目录，命名为 `{原文件名}-提取.md`（同名旧提取文件会被直接覆盖）
- 各页 / 各张幻灯片之间以 `---` 分隔线分开（保留源结构线索，整理时保留）
- PPT 的演讲者备注以 `> 备注：` 形式附在对应幻灯片之后；表格按制表符分隔保留结构，组合形状内的文字递归提取
- 图片：PDF 内嵌位图按 xref 去重后落盘；PPT 图片形状（优先取 SVG 原件）按形状顺序落盘；引用写 `![](相对路径)`
- 版面占比：同时记录每张图在页面上的宽度占比，写入图片目录的 `layout.json`（PDF 取安置矩形宽 ÷ 页宽，PPT 取形状宽 ÷ 幻灯片宽）
- 空白页 / 无文字且无图片的页以 HTML 注释占位，便于核对缺页；文件头以 HTML 注释记录来源与提取时间
- 提取完成后打印字符数、图片数量、版面占比条数与跳过项，供核对提取质量

图片落盘后按「提取后的图片引用标准化」一节执行（与 MinerU 相同）。

### 常用选项

| 选项 | 说明 |
|---|---|
| `--no-images` | 不导出图片（纯图片页以 HTML 注释占位） |
| `--no-auto-install` | 缺少依赖库（PyMuPDF / python-pptx）时不自动安装 |
| `--install-deps` | 只安装依赖后退出（供交接前预热） |
| `--backfill-layout` | 维护用：`--backfill-layout <源 PDF> <图片目录>`，用字节哈希匹配已有图片，只补写 `layout.json`、不改动图片；用于给旧提取稿补齐版面数据 |

退出码：`0` 全部成功；`1` 用法错误 / 文件不存在 / 不支持的类型（含旧版 `.ppt`）；`2` 提取失败或结果为空（典型：既无文字也无图片的扫描版 PDF）；`3` 缺少依赖库 PyMuPDF / python-pptx，且自动安装被拒绝或失败

---

## Word 提取（本地 · scripts/extract_docx.py）

将 Word（.docx）转换为 markdown，尽可能保留 Word 的格式信息。适用于**AI 生成正文、楷体手写批注**的 Word 笔记（如各版本纵向笔记）。脚本只读源文件，不修改 Word 文档。

### 运行

```bash
python scripts/extract_docx.py <文件或目录> [更多...] [选项]
```

- 目录输入会处理其下所有 `.docx`（不递归）；单个文件失败只记录错误，不中断其他文件
- 旧版 `.doc` 不支持（退出码 1，提示先用 Word 另存为 `.docx`，或改用 MinerU API）

纵向笔记场景常用组合（批量转换存档目录、去除版本号、输出到正式笔记目录）：

```bash
python scripts/extract_docx.py "archives\纵向笔记（临时）" --strip-version --out "纵向笔记"
```

### 格式保留与项目约定

- 标题：首段为「无缩进 / No Spacing / Title / 标题」样式时作为文档主标题输出 `#`，其余标题样式顺延一级（`Heading 1` → `##`）
- 生成信息行：第二段整行斜体（本项目约定）
- 行内格式：加粗、斜体、粗斜、删除线、下划线 `<u>`、荧光高亮 `<mark>`
- 批注字体（默认 楷体/KaiTi/SimKai）→ 淡灰色 `<mark>` 包裹；本项目约定**霞鹜文楷为 AI 生成正文、楷体为手写批注**，精确匹配不误伤霞鹜文楷
- Cambria Math 公式字体中的粗体/斜体视为数学排版样式，不转为强调
- 列表（多级嵌套与编号计数）、表格（pipe 表格，合并单元格去重）、超链接、引用样式（相邻引用段合并）、软回车 `<br>`
- 内嵌图片写入输出目录 `assets/images/{笔记序号}-figs/`（SVG 为 `assets/svgs/{笔记序号}-svgs/`），文件名为 `{笔记序号}-{序号}.{原扩展名}`，正文以相对路径引用；同一图片只落一份
- 不保留 / 不提取：字号、颜色、对齐等 markdown 无法表达的格式；页眉页脚、脚注尾注、文本框、审阅批注；修订删除的内容

图片落盘后按「提取后的图片引用标准化」一节执行（与 MinerU 相同）。

### 常用选项

| 选项 | 说明 |
|---|---|
| `--out <目录>` | 输出目录（默认：源文件所在目录） |
| `--suffix <后缀>` | 输出文件名后缀：`{名}-{后缀}.md`（默认：无） |
| `--strip-version` | 去除文件名末尾 `_v` / `_v0.5` 之类版本号 |
| `--annotation-fonts <字体>` | 批注字体，逗号分隔（默认：楷体,KaiTi,SimKai） |
| `--no-annotation` | 不做批注字体标记 |
| `--no-title-shift` | 首段不作为文档主标题，标题保持原层级 |
| `--no-meta-italic` | 第二段不做整行斜体处理 |
| `--no-images` | 不导出内嵌图片（以 HTML 注释占位） |
| `--no-auto-install` | 缺少 python-docx 时不自动安装 |

退出码：`0` 全部成功；`1` 用法错误 / 不支持的类型（含旧版 `.doc`）；`2` 转换失败或结果为空；`3` 缺少依赖 python-docx，且自动安装被拒绝或失败

---

## HTML 提取（本地 · scripts/extract_html.py）

从自包含 HTML 幻灯片中逐页提取文字，并把页内图片与内联 SVG 落盘，生成 markdown 提取稿。适用于 HTML 导出的演示文稿（每页由独立容器包裹）；脚本只读源文件，只依赖标准库。结构清洗与去噪不在提取阶段完成，后续按 `OrdiNotarum-wash` 的规则整理。

### 运行

```bash
python scripts/extract_html.py <文件路径> [更多文件路径...] [选项]
```

- 可一次传入多个 `.html` / `.htm` 文件逐个提取；单个文件失败只记录错误，不中断其他文件

### 识别规则与输出内容

- 容器：`class` 中含有独立单词 `slide` 的 `section` / `div` / `article` 视为一张幻灯片；找不到时整份 `body` 作为单页输出
- 忽略内容：`style` / `script` / `noscript` / `template` 中的内容不提取
- 文本结构：块级元素换行；表格单元格以 ` | ` 分隔
- 图片：data URI（含 `svg+xml`）、相对路径图片复制落盘，内联 `<svg>` 存为独立 `.svg`，远程图片保留原 URL；正文写 `![](相对路径)`，缺失图片写 `<!-- 图片缺失：原路径 -->`
- 输出到源文件同目录，命名为 `{原文件名}-提取.md`；各张幻灯片之间以 `---` 分隔线分开（保留源结构线索，整理时保留）
- 无文字且无图片的幻灯片以 HTML 注释占位；文件头以 HTML 注释记录来源、页数与提取时间
- 提取完成后打印页数、字符数与图片统计，供核对提取质量

图片落盘后按「提取后的图片引用标准化」一节执行（与 MinerU 相同）。

### 常用选项

| 选项 | 说明 |
|---|---|
| `--no-images` | 不落盘图片，正文只记 `[IMG]` / `[IMG:alt]` / `[SVG]` |
| `--assets <目录>` | 图片与 SVG 的资源根目录，默认提取稿目录下的 `assets` |
| `--prefix <前缀>` | 资源命名前缀，默认取提取稿文件名第一个 `-` 之前 |

退出码：`0` 全部成功；`1` 用法错误 / 文件不存在 / 不支持的类型（仅支持 `.html` / `.htm`）；`2` 提取失败或结果为空

---

## MinerU API 提取（云端备选 · scripts/mineru_api.py）

当本地脚本无法提取（典型：扫描版 / 图片型 PDF）或提取效果差时，改用 MinerU 精准解析 API。

### Token 配置（首次使用必做）

1. 登录 <https://mineru.net/apiManage/docs>，进入「API 管理」页，自行创建一个 Token
2. 用 **PowerShell 命令**把 Token 配置为环境变量（脚本只从环境变量读 Token，不在磁盘上留明文 Token 文件）：

   **永久配置（推荐，一次性）**——写入用户环境变量，重开终端 / Trae 后生效：
   ```powershell
   [Environment]::SetEnvironmentVariable("MINERU_API_TOKEN", "你的token", "User")
   ```

   仅当前会话有效（临时测试用）：
   ```powershell
   $env:MINERU_API_TOKEN = "你的token"
   ```

   验证是否配置成功：
   ```powershell
   [Environment]::GetEnvironmentVariable("MINERU_API_TOKEN", "User")
   ```

   macOS / Linux（写入 shell 配置，永久生效）：
   ```bash
   echo 'export MINERU_API_TOKEN="你的token"' >> ~/.zshrc   # 或 ~/.bashrc
   ```

- 也支持临时参数 `--token 你的token` 覆盖环境变量（不推荐长期使用：会遗留在命令历史里）
- 优先级：`--token` > 环境变量 `MINERU_API_TOKEN`

- 如果上述任务无法完成，则将对应步骤告知用户

### 运行

```bash
python mineru_api.py <文件路径> [更多文件路径...]
```

常用选项：

| 选项 | 说明 |
|---|---|
| `--token <token>` | 临时指定 Token，覆盖环境变量（不推荐长期使用，会留在命令历史里） |
| `--model <name>` | 模型版本：`vlm`（脚本默认，推荐）/ `pipeline` / `MinerU-HTML` |
| `--pages <范围>` | 只解析指定页码，如 `1-200`、`2,4-6`；用于超长/超页文档分批解析 |
| `--no-ocr` | 关闭 OCR（默认开启；扫描件建议保持开启） |
| `--no-images` | 不导出图片，正文引用保持 MinerU 原始相对路径（默认导出并改写引用） |
| `--save-json` | 额外保存 `content_list.json` 与 `layout.json` 旁证文件（默认关闭；仅用户显式要求版式信息时使用） |
| `--timeout <秒>` | 等待解析结果的超时，默认 900 秒 |
| `--no-auto-install` | 缺依赖库（requests）时不自动安装 |
| `--install-deps` | 只安装依赖后退出 |

### JSON 旁证输出（默认关闭）

MinerU 结果压缩包里除 `full.md` 外还有 `content_list.json`、`layout.json`、`model.json`。本脚本默认只取 `full.md`，不保存任何 JSON，行为与旧版一致。

只有用户显式要求保留版式/结构信息（例如「同时保留 JSON」「保留版式信息」）时，才加 `--save-json`：

```bash
python mineru_api.py 讲义.pdf --save-json
```

此时每个源文件除 `{原文件名}-提取.md` 外，还会在同目录写出：

- `{原文件名}-提取-content_list.json`：按阅读顺序的内容列表，含 `page_idx`、内容类型、`text_level`、bbox、表格 HTML、图注表注
- `{原文件名}-提取-layout.json`：即 middle.json，含页内块与行的几何、字号、页眉页脚等 discarded 块

约定：

- 不保存 `model.json`：模型原始推理结果体积大，对整理没有直接价值
- JSON 只作旁证文件，不并入提取稿正文；整理时按需查阅，不整份读入上下文
- 未显式要求时不得自行加 `--save-json`

### 图片输出（默认开启）

MinerU 结果压缩包中的 `images/` 默认解压落盘，正文引用同步改写；用户声明不插入图片时才加 `--no-images`。落盘目录、命名、序号与去重规则见「图片落盘规则（通用）」，与本地脚本完全一致。

MinerU 特有边界：

- 只落盘正文实际引用的图片；结果包中未被正文引用的图片不写出，脚本在汇总中提示数量
- `--no-images` 时不改写正文，保持 MinerU 原始相对路径
- 图片落盘失败不中断文字提取，正文引用保持原始相对路径，脚本打印提醒
- 正文含图片引用但结果包中没有可落盘的图片文件时，脚本打印提醒，按实际结果汇报，不得声称图片已插入

图片落盘后按「提取后的图片引用标准化」一节执行。

### 支持的文件类型与批量上传

**一、支持图片（可直接上传图片提取文字）**

MinerU 不仅能解析 PDF/PPT，还能**直接上传图片**提取文字（等价于对图片做 OCR）。支持的输入格式：

- 文档：`pdf` / `doc` / `docx` / `ppt` / `pptx`
- 图片：`png` / `jpg` / `jpeg` / `jp2` / `webp` / `gif` / `bmp`

把图片路径当成普通文件传给脚本即可（OCR 默认开启，正适合图片/扫描件；如需关闭用 `--no-ocr`）：

```bash
python mineru_api.py 扫描页1.png 扫描页2.jpg
```

**二、支持一次上传多个文件（批量）**

脚本可接收多个文件路径，**一次性批量提交解析**，PDF 与图片可混在一起；每个文件各自生成 `{原文件名}-提取.md`。文件较多时会自动分批（脚本每批 ≤ 50 个，官方单批上限 200 个）：

```bash
python mineru_api.py 第一章.pdf 第二章.pdf 架构图.png
```

注意：

- 批量中的**每个文件都各自遵守 200 MB / 600 页上限**（不是合计上限）
- 批量上传与图片解析不影响 Token 配置和输出命名规则
- 若同一批里存在同名文件，结果可能互相覆盖，脚本会给出提醒

### 与本地脚本的差异

- 输出同样为 `{原文件名}-提取.md`，但**正文中没有 `---` 分页线**：MinerU 只返回整篇 Markdown（取自结果压缩包的 `full.md`），不返回逐页文字；需要页码时显式加 `--save-json`，从 `content_list.json` 的 `page_idx` 获取
- JSON 为可选输出：默认不接收任何 JSON；显式 `--save-json` 时保存 `content_list.json` 与 `layout.json`（不保存 `model.json`）
- 图片导出与本地脚本一致：默认把结果包中正文引用的图片写入 `assets` 并改写引用，`--no-images` 关闭；`extract_pdf_pptx.py`、`extract_docx.py`、`extract_html.py` 都按同一套目录与命名落盘
- Word（`.docx`）提取优先用本地 `scripts/extract_docx.py`；旧版 `.doc`、扫描件或复杂版式的 Word 文档可改用 MinerU API
- 内容为 MinerU 解析后的干净 Markdown（含公式 LaTeX、表格等）；后续用 `OrdiNotarum-wash` 整理时仍要检查有无缺页
- 单文件大小上限 200 MB、页数上限 600 页（精准解析 API 官方限制）；多个文件会自动分批（每批 ≤ 50 个）上传解析
- 超过 600 页的超长文档：用 `--pages` 按页范围多次提取（如 `--pages 1-600`、`--pages 601-1200`），再人工/后续功能合并
- 注意：网上常见的"10 MB / 20 页"限制属于 **Agent 轻量解析 API**（免登录那个），与我们使用的精准解析 API 无关

---

## 注意事项

1. **不删除原始提取文件**（`{原文件名}-提取.md`）：它是核对提取质量的依据；`assets` 下已落盘的图片/SVG 同样不删除，用户要求时才删除
2. **汇报义务**：完成后向用户汇报：提取方式、生成的文件、提取质量（是否完整、有无乱码或缺页）；说明落盘的图片数量与 `assets` 目录、跳过或缺失的图片数量、图片引用标准化是否完成（未完成时说明具体原因）；MinerU 提取另需说明结果包中未被正文引用的图片数量；启用 `--save-json` 时一并说明生成的 JSON 文件
3. **JSON 旁证文件为可选产物**：未显式要求时不生成；**已生成时也不并入提取稿正文**，整理时按需查阅，不整份读入上下文
