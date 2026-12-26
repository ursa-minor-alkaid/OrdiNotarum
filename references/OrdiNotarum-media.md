# B站/YouTube 音视频下载与通义听悟转写

## 功能定义

给定 B 站或 YouTube 网址，默认下载音频到本地（需要视频时加 `--with-video`），经通义听悟网页端转写为文字稿并导出 docx，再通过本地 Word 提取与可选清洗产出每讲一个 Markdown 文件。本功能负责下载、转码、转写、格式转换与归档，不负责翻译，也不负责把转写稿重组为规范化笔记。

下载与转码由 `scripts/fetch_media.py` 完成，转写与导出由 `scripts/tingwu_transcribe.js` 完成，docx 到 Markdown 的转换复用已有脚本 `scripts/extract_docx.py` 与 `references/OrdiNotarum-wash.md`。

---

## 适用范围

### 适用

- 给出 B 站或 YouTube 网址，要求下载音视频并转成文字稿
- 要求把课程音视频批量转成文字稿（通义听悟网页端转写）
- 已有下载好的 MP3，要求批量转写并导出 docx 或整理成 Markdown

### 不适用

- 仅需从 PDF/PPT/Word/图片/HTML 提取文字：改用 `references/OrdiNotarum-extract.md`
- 已有 docx 只需转 Markdown 或清洗：按本文件「docx → Markdown 流程」调用提取与清洗，不需要下载与转写
- 把转写稿或已有笔记初始化为规范笔记：在提取与清洗后改用 `references/OrdiNotarum-wash.md`
- 把已有笔记重组为标准化笔记：改用 `references/OrdiNotarum-standardize.md`
- 把笔记导出为 PDF 或 Word：改用 `references/OrdiNotarum-export.md`
- 向已有笔记增补内容、为图片生成描述：改用 `NovumVolume` 技能
- 文件夹结构与文件归类：改用 `TexturaNexus` 技能
- 翻译、字幕翻译、跨语言改写：本功能不提供，如实告知用户

---

## 路径与产物约定

`<project_root>` 为使用插件的项目根目录，识别顺序为：环境变量 `SYNTACIS_PROJECT_ROOT` → 命令行参数 `--project-root` → 当前工作目录。

| 用途 | 路径 |
|---|---|
| 音频（需要视频时含视频） | `<project_root>/archives/视频、音频资料下载/{课程名称}/` |
| 转写导出的 docx | `<project_root>/archives/视频文字提取稿/` |
| 最终 Markdown | `<project_root>/resources/{课程名称}-视频文字提取稿/`，每讲一个 `.md` |
| 中间产物 | `<project_root>/local/tingwu/extract/` |
| 登录态、状态、日志与续跑记录 | `<project_root>/local/tingwu/`（`chrome-profile`、`state.json`、`logs/`、`fetch-archive.txt`） |

`<project_root>/local/tingwu/` 已被仓库忽略，不入库；登录态、状态与日志不得写入仓库其他目录。

---

## 前置确认

执行前必须明确以下信息，未指定的按缺省值处理并在方案中写明：

| 确认项 | 说明 | 缺省处理 |
|---|---|---|
| 网址 | B 站或 YouTube 链接 | 缺失时询问用户，不猜测 |
| 课程名称 | 用于输出目录与资源目录命名 | 未给出时按链接的合集名或视频标题提出建议，由用户确认 |
| 是否清洗 | 提取后是否按 `OrdiNotarum-wash` 规则清洗 | 默认清洗；用户明确表示不清洗时跳过 |
| 是否需要下载视频 | 默认只下载音频；需要视频时才下载视频文件 | 默认不下载视频（只下载最佳音频流，保留音频原文件如 `.m4a`）；用户明确需要视频时使用 `--with-video`（下载视频与音频并合并 mp4、抽 MP3 并保留视频，配合 `--no-keep-video` 抽完删除视频） |
| 转写范围 | 全部讲次或指定序号、数量上限 | 默认处理全部讲次 |

首次使用通义听悟需要用户在浏览器中人工扫码登录，应在本阶段提醒，不得由脚本代填凭据或绕过登录。

---

## 流程（强制两阶段）

本模块按两阶段执行，第一阶段只读检查并给出方案，第二阶段在用户明确确认后才执行；未确认前不得下载、转码、登录、上传、生成或移动任何文件。

### 阶段一：方案（只读，汇报后暂停）

1. 确认前置确认表中的各项信息，缺项按缺省值写入方案并标注。
2. 只读检查前置依赖是否可用（yt-dlp、ffmpeg、Node、playwright、系统 Chrome、已保存的登录态是否存在），可用 `--dry-run` 查看待处理的讲次清单；不执行下载、转码、转写或登录。
3. 汇报方案，字段包括：网址与来源平台、课程名称、讲次与范围、是否需要下载视频、是否清洗、三个产物目录与中间目录、前置依赖状态、首次登录提示、风险与待确认事项。
4. 汇报后暂停，等待用户确认、调整或挑选讲次；不得输出执行结果或提前创建产物。

### 阶段二：确认后执行

1. **下载音频**：运行 `scripts/fetch_media.py`，默认只下载最佳音频流并保留音频原文件（如 `.m4a`），不下载视频、不做转码，产物落到 `archives/视频、音频资料下载/{课程名称}/`；需要视频时加 `--with-video` 下载视频与音频并抽取 MP3。
2. **听悟转写导出 docx**：运行 `scripts/tingwu_transcribe.js`，把 MP3 转写并导出到 `archives/视频文字提取稿/`；首次登录或登录过期时暂停等待人工扫码。检测到额度不足或未登录超时后停止，按实际状态汇报。
3. **docx 转 Markdown**：按「docx → Markdown 流程」执行提取、可选清洗与归档。
4. **自检**：核对视频音频目录、docx 目录、最终 md 目录与课程名称目录的命名，核对讲次数量与失败清单，确认中间产物已移到 `local/tingwu/extract/`。
5. **汇报**：按「完成后汇报」逐项反馈；失败或中止时如实说明具体讲次、原因与已完成部分。

只执行确认范围内的讲次与产物，不扩展到方案之外的网址或文件。

---

## 通义听悟登录、额度与网页端判据

- **登录**：首次使用需要人工扫码登录。登录态保存在 `<project_root>/local/tingwu/chrome-profile`，跨天复用；会话过期时脚本暂停、响铃并等待人工扫码（默认最多等待 `--wait-login-min` 分钟），不绕过登录。
- **额度**：每日登录获得 10 小时转写时长，时长可累积，上限 400 小时。提交前比较剩余额度与当前讲次时长，额度不足以覆盖当前讲次时停止提交后续讲次。额度用尽时页面提示「转写时长已用完，可前往权益加油站获取转写时长」，脚本检测到即停止，不点击任何付费入口。失败的提交不扣额度。
- **完成判据**：轮询以听悟网页端接口 `getTransResult` 为权威，`status === 0`、`result` 非空且 `wordCount > 0` 才判定转写完成；`status === 4` 表示上传中，不属于失败；`status === 2` 才是失败。
- **卡死判据**：详情接口没有任何结果字段，连续 `--stall-confirm` 次，且当前时间超过 `forecastTransDoneTime` 加 `--stall-grace-min` 分钟，或超过 `--stall-max-min` 分钟，判定卡死；忽略该 taskId 并重新上传一次。
- **判据来源与脆弱点**：完成判定与卡死判定依赖听悟网页端接口 `getTransResult` 与 `getTransList`，页面改版或接口变更时选择器与判据可能失效；轮询请求必须带超时，否则会静默挂起。

---

## 脚本一：音视频下载与转音频（scripts/fetch_media.py）

### 前置条件

- 需要 `yt-dlp` 与 `ffmpeg`；`ffmpeg` 可通过环境变量 `FFMPEG_PATH` 指定可执行文件或所在目录，未设置时从 PATH 查找。解析到的 ffmpeg 目录会同时通过 `--ffmpeg-location` 传给 yt-dlp，保证 yt-dlp 合并音视频时能找到 ffmpeg。缺失时脚本打印安装命令并以退出码 3 结束。
- 默认直连；网络受限时用 `--proxy` 指定代理，需要浏览器登录态才能访问的内容用 `--cookies-from-browser` 读取本机浏览器 Cookie。

### 运行

```bash
python scripts/fetch_media.py <URL> [--course 课程名称] [--project-root PATH]
    [--out DIR] [--with-video] [--no-keep-video] [--audio-only] [--season]
    [--video-quality worst|best|720p] [--audio-bitrate 192k]
    [--proxy URL] [--cookies-from-browser chrome|edge|firefox]
    [--bvid-list FILE] [--skip-existing] [--dry-run] [--limit N]
```

### 输出内容

- 默认只下载最佳音频流（`bestaudio/best`），跳过视频下载、合并与转码，直接保留音频原文件（B 站通常为 `.m4a`），不产出视频，耗时明显低于视频模式。`--audio-only` 保留为兼容别名，等同默认行为。
- `--with-video` 下载最低画质的视频（`--video-quality`，默认 `worst`）与最佳音频并合并为 mp4，再用 ffmpeg 抽取 MP3（`--audio-bitrate`，默认 `192k`），默认保留视频；配合 `--no-keep-video` 在抽取 MP3 后删除视频文件。未加 `--with-video` 时 `--no-keep-video`、`--video-quality`、`--audio-bitrate` 均不生效（不报错）。`--with-video` 与 `--audio-only` 同时给出按参数无效处理，退出码 1。
- 默认输出到 `<project_root>/archives/视频、音频资料下载/{课程名称}/`，文件按 `{序号}-{标题}` 命名；标题中的 `/` 在 Windows 下由 yt-dlp 转义。
- 单视频网址默认只处理 URL 指定的那个 bvid；该视频属于合集时，需要加 `--season` 才通过 `view` 接口内嵌的 `ugc_season`（优先 `episodes`，兼容 `sections`）展开整个合集，接口失败或没有合集字段时回退为单个 bvid。B 站空间合集/列表页网址通过合集列表接口枚举分集，失败时回退为交给 yt-dlp 处理该网址。
- 下载后校验产物：默认模式必须是单个音频文件，`--with-video` 模式必须是单个同时含音视频流的 mp4；未合并的分片、缺流或类型不符都按失败处理，并清理不合格文件与断点归档记录。
- 续跑记录写入 `<project_root>/local/tingwu/fetch-archive.txt`，支持断点续跑；`--bvid-list` 可从文件读取待下载的 bvid 列表，逐条下载。
- 打印每讲的下载结果、音频路径与失败项，供核对。

### 常用选项

| 选项 | 说明 |
|---|---|
| `--course <名称>` | 课程名称，决定输出子目录 |
| `--project-root <PATH>` | 指定 `<project_root>`，优先于环境变量与当前工作目录 |
| `--out <DIR>` | 显式指定输出目录，覆盖默认的课程子目录 |
| `--with-video` | 下载视频与音频并合并为 mp4，再抽取 MP3；默认保留视频，仅默认模式不需视频时省略 |
| `--no-keep-video` | 配合 `--with-video` 使用：抽取 MP3 后删除视频文件；默认模式下忽略且不报错 |
| `--audio-only` | 兼容别名，等同默认的只下载最佳音频流行为；与 `--with-video` 同时给出按参数无效处理（退出码 1） |
| `--season` | B 站视频网址属于合集时，展开并处理整个合集；默认只处理 URL 指定的 bvid |
| `--video-quality <档位>` | 视频画质：`worst`（默认）、`best`、`720p`；仅 `--with-video` 生效 |
| `--audio-bitrate <码率>` | MP3 码率，默认 `192k`；仅 `--with-video` 生效 |
| `--proxy <URL>` | 指定代理；默认直连 |
| `--cookies-from-browser <浏览器>` | 从 `chrome`、`edge` 或 `firefox` 读取 Cookie |
| `--bvid-list <FILE>` | 从文件读取 bvid 列表逐条下载；与 `<URL>` 二选一，两者都缺或都给按参数无效处理（退出码 1） |
| `--skip-existing` | 跳过已存在的同名音频或视频 |
| `--dry-run` | 只列出待处理的讲次，不下载 |
| `--limit <N>` | 最多处理 N 个讲次 |

退出码：`0` 全部成功；`1` 用法错误或参数无效；`2` 下载、合并、转码或产物校验失败（含部分讲次失败）；`3` 缺少 `yt-dlp` 或 `ffmpeg`。

---

## 脚本二：通义听悟转写与导出（scripts/tingwu_transcribe.js）

### 前置条件

- Node.js ≥ 18；`playwright` 通过 `NODE_PATH` 指定，使其指向 playwright 所在的 `node_modules` 目录；需要系统已安装 Chrome。
- `ffprobe` 为可选：采用默认的 `.m4a` 产物或 MP3 帧头估算失败时用于读取 `format=duration` 估算时长，以支持额度预检与 `--max-hours` 统计；查找顺序为环境变量 `FFMPEG_PATH`（文件或目录）同目录下的 `ffprobe(.exe)`，其次 PATH 中的 `ffprobe`。未找到时按时长未知处理。
- 首次使用需人工扫码登录；登录态与运行状态保存在 `<project_root>/local/tingwu/`，跨天复用。
- 脚本固定将导出格式设为 docx，只导出听悟原文，语言固定为「中英文自由说」；转写后的 Markdown 由「docx → Markdown 流程」生成。

### 运行

```bash
node scripts/tingwu_transcribe.js [--course 课程名称] [--project-root PATH] [--in DIR] [--out DIR]
    [--only 01,02] [--dry-run] [--force] [--limit N] [--max-hours N]
    [--speaker 单人演讲] [--stall-grace-min 15] [--stall-confirm 3] [--stall-max-min 60]
    [--transcribe-timeout-min 360] [--wait-login-min 15] [--keep-open]
```

### 输出内容

- 默认输入 `<project_root>/archives/视频、音频资料下载/{课程名称}/*.mp3` 与 `*.m4a`；MP3 按帧头估算时长，m4a 改用 ffprobe 读取 `format=duration` 换算分钟（MP3 帧头估算失败时同样回退 ffprobe），用于额度预检与 `--max-hours` 统计。
- 默认输出 `<project_root>/archives/视频文字提取稿/{序号}-{标题}.docx`。
- 运行状态、日志与错误记录保存在 `<project_root>/local/tingwu/`（`state.json` 与 `logs/`）。
- 轮询以 `getTransResult` 为权威判据，按「完成判据」与「卡死判据」执行；判定卡死后忽略该 taskId 并重新上传一次。提交失败与重传情况写入日志并计入汇报。
- 未登录时响铃等待人工扫码；等待超过 `--wait-login-min` 分钟未完成则停止。额度不足以覆盖当前讲次时停止提交后续讲次。
- 打印每讲耗时、成功或失败结果与额度消耗，供汇总汇报。

### 常用选项

| 选项 | 说明 |
|---|---|
| `--course <名称>` | 课程名称，决定默认输入目录 |
| `--project-root <PATH>` | 指定 `<project_root>` |
| `--in <DIR>` | 覆盖输入目录（默认按课程名称取 `archives/视频、音频资料下载/{课程名称}/`）；`--course` 与 `--in` 必须给出其一，否则按参数无效处理（退出码 1） |
| `--out <DIR>` | 覆盖 docx 输出目录（默认 `archives/视频文字提取稿/`） |
| `--only <序号列表>` | 只处理指定序号，如 `01,02` |
| `--dry-run` | 只列出待转写队列，不提交转写 |
| `--force` | 对已有同名 docx 的讲次重新转写 |
| `--limit <N>` | 最多处理 N 个讲次 |
| `--max-hours <N>` | 本次任务的时长上限（小时），用于控制额度消耗 |
| `--speaker <身份>` | 说话人身份，默认 `单人演讲` |
| `--stall-grace-min <分钟>` | 卡死判定相对 `forecastTransDoneTime` 的宽限期，默认 15 |
| `--stall-confirm <次数>` | 连续无结果字段的次数阈值，默认 3 |
| `--stall-max-min <分钟>` | 卡死判定的绝对时长上限，默认 60 |
| `--transcribe-timeout-min <分钟>` | 单讲轮询超时，默认 360；轮询请求必须带超时 |
| `--wait-login-min <分钟>` | 等待人工扫码登录的时长，默认 15 |
| `--keep-open` | 结束后保留浏览器窗口供查看 |

退出码：`0` 全部成功；`1` 用法错误或参数无效；`2` 转写或导出失败（含部分讲次失败、等待登录超时、额度不足中止）；`3` 缺少 Node、playwright 或系统 Chrome。

---

## docx → Markdown 流程

1. **提取**：用已有脚本把 docx 目录转为 Markdown，必须显式传 `--suffix 提取`：

   ```bash
   python scripts/extract_docx.py <docx 目录> --out <输出目录> --suffix 提取
   ```

   脚本默认输出 `{stem}.md`，只有传入 `--suffix 提取` 才得到 `{stem}-提取.md`；`<stem>` 为 `{序号}-{标题}`。
2. **清洗**：默认按 `references/OrdiNotarum-wash.md` 对每个 `{stem}-提取.md` 执行清洗，产出 `{stem}-去噪.md`。清洗会在原文件上覆盖并改名为 `{stem}-去噪.md`，没有 dry-run，也没有开关；用户明确表示不需要清洗时跳过本步。对 docx 提取稿一般无需去噪，按错字修正、公式 LaTeX 转写与文内指代消歧规则核对即可，不得翻译。
3. **归档**：把最终 Markdown 落到 `<project_root>/resources/{课程名称}-视频文字提取稿/{序号}-{标题}.md`，每讲一个文件。清洗后的产物取 `{stem}-去噪.md` 并改名为 `{序号}-{标题}.md`；跳过清洗时取 `{stem}-提取.md` 并改名为 `{序号}-{标题}.md`。
4. **中间产物**：`{stem}-提取.md`、未清洗时保留的 docx 副本等中间产物放入 `<project_root>/local/tingwu/extract/`，不留在 `archives/` 里；`archives/视频文字提取稿/` 只保留导出的原始 docx。

---

## 硬约束与安全约束

- 方案未经用户明确确认，不得下载、转码、登录、上传、转写、提取、清洗或写入任何产物；确认后只执行已确认的范围与讲次。
- 不点击任何含「开通」「会员」「购买」「充值」「付费」「升级」「权益加油站」字样的按钮或入口。
- 不删除或修改听悟账号中已有的任务；只操作本次提交产生或 `state.json` 记录的任务。
- 不自动破解验证码或滑块，不绕过登录与额度限制；登录过期时暂停等待人工扫码。
- 听悟转写阶段不走代理；下载脚本默认直连，仅在网络不可达时由用户选择 `--proxy`。
- 登录态、状态文件、日志与中间产物只放 `<project_root>/local/tingwu/`；该目录不提交到仓库。
- 不记录、不输出、不写入任何凭据、Cookie 内容或账号敏感信息；不在文档、提示词与示例中写本机绝对路径或个人目录。
- 不写入任何 AI 生成标识。
- 新建与覆盖写入按 `<plugin_root>/shared/fileops/fileops.md` 执行；目标路径已存在时直接覆盖，不另存副本、不创建备份。
- 转写失败、额度不足、等待登录超时或导出为空时如实汇报具体讲次与原因，不得编造文字稿，不得声称已完成未完成的部分。
- 不翻译转写内容；不擅自改写原文语义。

---

## 完成后汇报

完成后向用户汇报：

- 处理结果：成功完成数、失败讲次与失败原因、跳过的讲次
- 每讲耗时
- 额度消耗与剩余情况；是否因额度不足中止
- 是否下载视频（默认只下载音频）、是否保留视频、是否执行清洗
- 产物路径：视频音频目录、docx 目录、最终 Markdown 目录、中间产物目录
- 脚本退出码与关键日志位置；发生登录等待、工具缺失或卡死重传时说明经过
- 提取或清洗未完成时说明原因，不省略失败项

---

## 注意事项

- 听悟网页端接口与页面结构可能变化，完成判定与卡死判定依赖 `getTransResult` 与 `getTransList`；接口或页面改版时选择器与判据可能失效，脚本应停止并给出清晰日志，不做盲试。
- `status === 4` 表示上传中，不应当作失败；`status === 2` 才是失败；轮询请求必须带超时，避免静默挂起。
- 首次扫码登录与登录过期都需要人工操作，脚本等待期间可能响铃；跨天复用登录态保存在 `local/tingwu/chrome-profile`。
- 额度每日登录增加 10 小时，可累积，上限 400 小时；失败的提交不扣额度；额度用尽时页面会提示前往权益加油站，检测到即停止，不点击付费入口。
- B 站单视频网址默认只处理该视频本身；`--season` 通过 `view` 接口的 `ugc_season` 枚举合集分集，失败时回退单个 bvid；B 站空间合集页通过合集列表接口枚举，失败时交给 yt-dlp 处理。`seasons_archives_list` 接口可能触发风控并返回 `-352`。
- `extract_docx.py` 默认输出 `{stem}.md`，必须显式传 `--suffix 提取` 才得到 `{stem}-提取.md`。
- 清洗会在原文件上覆盖并改名为 `{stem}-去噪.md`，没有 dry-run 与开关；用户明确不需要清洗时才跳过，并把最终文件命名为 `{序号}-{标题}.md`。
- 导出的 docx 是转写结果的原始凭证，不删除；中间提取稿与副本统一放到 `local/tingwu/extract/`，不留在 `archives/` 中。
- 默认（含 `--audio-only` 兼容别名）产出的 m4a 无法用 MP3 帧头估算时长，听悟脚本在有 ffprobe 时读取 `format=duration` 估算分钟数，用于额度预检与 `--max-hours` 统计；ffprobe 不可用时按时长未知处理，仍会提交转写，但额度预检与 `--max-hours` 统计不计入这一讲，额度是否够用依赖页面「转写时长已用完」文案兜底。
