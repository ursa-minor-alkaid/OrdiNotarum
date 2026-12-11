# 图片配文（caption）

## 功能定义

为笔记中的图片批量生成简洁描述（默认 2~3 句），写回图片链接的紧下方。适用于提取出的课件笔记中"图片没有配文"的情况：`extract_docx.py` / `extract_html.py` 落盘的本地图片、自带 assets 图片目录的课程笔记等。脚本调用 OpenAI 兼容视觉接口，系统提示词在 TOML 配置中可直接修改。本功能**只插入图片描述，不改动笔记任何其他内容**；笔记正文的整理仍走 `ordinotarum-wash` / `ordinotarum-standardize`。

---

## 调用脚本

```bash
# 首次生成项目配置
python scripts/caption_images.py --init-config "<run>/caption.toml"

# 之后直接运行，自动读取 <run>/caption.toml
python scripts/caption_images.py <笔记.md 或目录> [更多...]

# 也可显式指定其他配置
python scripts/caption_images.py <笔记.md 或目录> [更多...] --config "其他配置.toml"
```

- `<project_root>` 为当前 IDE 打开的文件夹（项目根目录），不要按脚本位置推导；`<run>` 默认为 `<project_root>/ai/ordi`，不存在时自动创建
- 用户明确声明路径时以用户声明为准
- 首次运行用 `--init-config "<run>/caption.toml"` 生成配置模板（不覆盖已有文件），修改 `[api]`、`[model]`、`[prompt]` 后使用
- 不传 `--config` 时按以下顺序读取：显式 `--config` → `<run>/caption.toml` → 内建默认值
- 项目根识别变量按优先级：`AI_PROJECT_ROOT`、`CODEBUDDY_PROJECT_DIR`、`CLAUDE_PROJECT_DIR`、`CURSOR_CWD`、`GEMINI_PROJECT_DIR`、`VSCODE_CWD`、`IDEA_INITIAL_DIRECTORY`、`OPENCODE_PROJECT_DIR`、`QWEN_PROJECT_DIR`、`TRAE_PROJECT_DIR`、`TRAESOLO_WORKSPACE`、`PI_WORKSPACE_DIR`、`PI_PROJECT_DIR`、`WORKSPACE_FOLDER_PATHS`；都取不到时用当前工作目录
- 目录输入处理其下所有 `.md`（不递归）；单个图片失败不中断其他图片
- 建议流程：先 `--dry-run` 核对扫描结果（引用数、缺失文件），再 `--limit 2` 试跑两张检查描述质量，最后全量运行
- 图片配文统一走脚本批量处理，主 agent 不逐张手工写描述

### 常用选项

| 选项 | 说明 |
|---|---|
| `--config <路径>` | TOML 配置路径；省略时读取 `<run>/caption.toml`，不存在则用内建默认值 |
| `--init-config [路径]` | 生成配置模板后退出（默认 `<run>/caption.toml`） |
| `--dry-run` | 只扫描与分类，输出预览报告；不调 API、不写笔记、不需要密钥 |
| `--limit <N>` | 本次最多调用 API 的图片数（0 为不限），其余延后，下次运行自动续跑 |
| `--force` | 忽略账本跳过逻辑，全部重新生成；旧描述原位替换 |
| `--no-auto-install` | 缺少依赖库（openai）时不自动安装 |
| `--install-deps` | 只安装依赖后退出 |

---

## 配置（TOML）

模板见 `assets/caption.example.toml`（与脚本内建模板一致）：

- `[api]`：`base_url`（空则 OpenAI 官方地址，中转填完整 `/v1` 地址）、`api_key_env`（密钥环境变量名，默认 `OPENAI_API_KEY`）、`timeout`、`max_retries`、`backoff_base`、`backoff_cap`
- `[model]`：`name`（**必须支持图片输入**）、`temperature`、`max_output_tokens`（0 为不传该参数；**思考类模型的推理 token 也计入该预算**，默认 4096，设太小会导致空内容或截断，脚本会如实报错）
- `[prompt]`：`system` 内联多行字符串，简短、可直接修改；`system_file` 填文件路径则整份覆盖内联版本
- `[run]`：`max_concurrency`（并发数，遇 429 调低）、`context_chars`（随图发送的前后文窗口长度，0 为只发图片）
- `[output]`：`dir`（账本、报告、备份目录，相对当前工作目录，默认 `ai/ordinotarum/caption`）、`cache`、`report`

密钥只读环境变量，不写进配置文件。用 PowerShell 永久写入（重开终端后生效）：

```powershell
[Environment]::SetEnvironmentVariable("OPENAI_API_KEY", "你的密钥", "User")
```

已验证可用的视觉接口示例：DeepSeek `deepseek-flash`（`base_url = "https://api.deepseek.com/v1"`，`api_key_env = "DEEPSEEK_API_KEY"`）；OpenAI 系视觉模型（如 `gpt-4o-mini`）按默认配置即可。

---

## 扫描与请求

- 识别两种图片语法：HTML `<img src>` 与 markdown `![alt](src)`；代码块与 HTML 注释内的图片引用不处理
- 相对路径按笔记所在目录解析；本地文件缺失或超过 15MB 的跳过并计数上报；http(s) 与 data URI 直接透传给接口
- 按图片内容 sha1 去重：同一图片 + 同一提示词/模型只调一次 API，描述复用到所有引用处（含跨笔记复用）
- 每次请求发送：系统提示词（system）+ 最近标题链与前后各 `context_chars` 字符的正文窗口 + base64 图片；窗口排除标题行、图片行与分隔线
- 429 / 5xx / 超时按指数退避重试；并发受 `max_concurrency` 控制

## 写回规则

- 描述为纯文本段落，插入图片行紧下方（空行分隔）；行内图片插入所在整行的下方
- 默认用 `<mark style="background-color:#e6f4ea">` 包裹描述（浅绿高亮底），可用 `[output] highlight = false` 关闭、`highlight_color` 改色；`<mark>` 在 `md2docx.py` 中转为 Word 文字底色，在 `md2pdf.py` 中按内联 HTML 原样渲染
- 公式定界在写回前统一为 `$...$`（`\(...\)` 转 `$...$`，`\[...\]` 转 `$$...$$`），保证 `md2pdf.py` / `md2docx.py` 能识别为公式
- 只插入描述或原位替换本脚本先前生成的描述，不改动任何既有内容；课件原有图注（如斜体行）原样保留
- 描述不带前缀、标题、署名或任何生成来源字样（默认提示词已约束，修改提示词时须保持）
- 首次修改前备份原笔记到 `{output.dir}/backup/{名}-{时间戳}.md`；临时文件 + 原子替换写回；保留原文件 BOM 与换行风格（CRLF/LF）

## 幂等与账本

账本 `{output.dir}/caption_cache.jsonl` 按（笔记、src、引用序号）记录图片哈希、提示词指纹、已写描述与写入标记：

- 重跑时描述仍在图片下方 → 跳过，不重复写入
- 上次运行中断（未写入）→ 用账本中的描述补写，不再调 API
- 图片内容或提示词/模型变更 → 重新生成，旧描述原位替换
- **人工修改保护**：账本记录已写入但图片下方文本对不上 → 视为人工修改，跳过并在报告提示；`--force` 也不覆盖无法识别的人工文本（新描述插在其上方）
- 提示词指纹只含系统提示词与模型名：笔记正文改动不会使已写描述失效

## 失败处理（必须遵守）

- API 失败、图片缺失、文件超大 → 如实告知用户具体原因与数量，不得编造描述
- 部分失败不中断其他图片；运行报告列出全部失败项
- 不得声称已完成配文而实际未写回

## 退出码

`0` 全部成功（含 dry-run）；`1` 用法错误 / 输入不存在；`2` 配文失败或图片缺失；`3` 缺少依赖 / 未配置密钥 / Python 低于 3.11；`4` 配置文件错误
