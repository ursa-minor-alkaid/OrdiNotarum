'use strict';
/**
 * 通义听悟批量转写脚本（Playwright + 持久化 Chrome 配置目录）
 *
 * 功能：
 *   读取指定课程目录下的 MP3 或 M4A 音频，逐个上传到通义听悟网页端完成转写，等待完成后把
 *   原文导出为 Word（.docx）。状态与日志落在项目目录 local/tingwu 下，登录态保存在
 *   local/tingwu/chrome-profile，可断点续跑与复用已有任务。
 *
 * 用法：
 *   NODE_PATH=<playwright 所在 node_modules 路径> node scripts/tingwu_transcribe.js \
 *       --course 示例课程 [选项]
 *
 * 输入与输出：
 *   --in 未给时：<project_root>/archives/视频、音频资料下载/{课程名称}/*.mp3 或 *.m4a
 *   输出默认：<project_root>/archives/视频文字提取稿/{序号}-{标题}.docx
 *   状态文件：<project_root>/local/tingwu/state.json
 *   日志目录：<project_root>/local/tingwu/logs/
 *   登录配置：<project_root>/local/tingwu/chrome-profile/
 *   project_root 取值顺序：环境变量 SYNTACIS_PROJECT_ROOT > --project-root > 当前目录
 *
 * 选项：
 *   --course 名称              课程名称（与 --in 二选一，用于定位默认输入目录）
 *   --project-root PATH        项目根目录
 *   --in DIR                   输入目录（覆盖默认课程目录）
 *   --out DIR                  输出目录（默认 archives/视频文字提取稿）
 *   --only 01,02               只处理指定序号（可逗号分隔、可多次传入）
 *   --dry-run                  只做队列规划、额度与已有任务检查，不上传
 *   --force                    忽略 state 中已完成记录，重新处理
 *   --limit N                  最多处理前 N 讲
 *   --max-hours N              本次最多提交 N 小时音频（同时受账号剩余额度约束）
 *   --speaker 名称             区分发言人选项（默认：单人演讲）
 *   --stall-grace-min N        超过 forecastTransDoneTime 的宽限分钟数（默认 15）
 *   --stall-confirm N          连续 N 次（相邻间隔 >= 60 秒）详情无结果字段才判定卡死（默认 3）
 *   --stall-max-min N          无 forecast 时的绝对等待上限分钟数（默认 60）
 *   --transcribe-timeout-min N 单讲等待转写完成的超时分钟数（默认 360）
 *   --wait-login-min N         未登录时等待人工扫码的分钟数（默认 15）
 *   --keep-open                结束后不关闭浏览器窗口
 *   -h, --help                 显示本帮助
 *
 * 运行约束：
 *   - 不点击任何含「开通」「会员」「购买」「充值」「付费」「升级」「权益加油站」
 *     字样的按钮或链接；页面内也注入点击拦截。
 *   - 不删除或修改账号已有任务；已有进行中/已完成任务只复用。
 *   - 不自动破解验证码或滑块；需要时等待人工处理。
 *   - 不走代理：浏览器以 --no-proxy-server 启动。
 *   - ffprobe 为可选：非 MP3 音频（例如默认下载的 .m4a）或 MP3 帧头估算失败时调用
 *     ffprobe 读取 format=duration，用于额度预检与 --max-hours 统计；未找到时按时长未知处理。
 *
 * 退出码：
 *   0  全部完成
 *   1  用法错误 / 参数无效 / 文件不存在
 *   2  执行失败或部分失败（含登录超时、额度不足、任务卡死等）
 *   3  缺少依赖（Node / playwright / 系统 Chrome）
 */
const fs = require('fs');
const os = require('os');
const path = require('path');
const { spawnSync } = require('child_process');

// ---------------------------------------------------------------------------
// 常量
// ---------------------------------------------------------------------------

const HOME_URL = 'https://tingwu.aliyun.com/';
const ORIGIN = 'https://tingwu.aliyun.com';

// 语言固定为「中英文自由说」，不提供开关
const LANG = '中英文自由说';
const DEFAULT_SPEAKER = '单人演讲';

// 含这些字样的按钮/链接一律不点击
const FORBIDDEN_CLICK = /开通|会员|购买|充值|付费|升级|权益加油站|获取转写时长|加油包/;
// 页面出现这类文案视为额度耗尽，立即停止，不再继续提交
const QUOTA_EXHAUSTED_RE = /转写时长已用完|权益加油站|获取转写时长/;
const LOGIN_HINT = /扫码登录|获取验证码|立即登录/;

const UPLOAD_TIMEOUT_MS = 20 * 60 * 1000;
const UPLOAD_STALL_MS = 4 * 60 * 1000;
const UPLOAD_MAX_ATTEMPTS = 2;
const FETCH_LIST_TIMEOUT_MS = 20000;
const FETCH_LIST_RETRIES = 3;
const FETCH_RESULT_TIMEOUT_MS = 20000;
const FETCH_RESULT_RETRIES = 3;
const EVALUATE_OVERHEAD_MS = 15000;
const STALL_GRACE_MS = 15 * 60 * 1000;
const STALL_CONFIRM_COUNT = 3;
const STALL_CONFIRM_MIN_INTERVAL_MS = 60 * 1000;
const STALL_MAX_MS = 60 * 60 * 1000;
const MAX_STALL_RETRIES = 1;
const POLL_INTERVAL_MS = 10000;
const UPLOAD_POLL_MS = 3000;

class ArgError extends Error {}
class DepError extends Error {}

// ---------------------------------------------------------------------------
// 参数解析
// ---------------------------------------------------------------------------

function printHelp() {
  console.log(`用法：
  NODE_PATH=<playwright 所在 node_modules 路径> node scripts/tingwu_transcribe.js [选项]

选项：
  --course 名称                课程名称（与 --in 二选一，用于定位默认输入目录）
  --project-root PATH          项目根目录（优先取环境变量 SYNTACIS_PROJECT_ROOT）
  --in DIR                     输入目录（默认 <project_root>/archives/视频、音频资料下载/{课程名称}）
  --out DIR                    输出目录（默认 <project_root>/archives/视频文字提取稿）
  --only 01,02                 只处理指定序号（逗号分隔，可多次传入）
  --dry-run                    只做队列规划、额度与已有任务检查，不上传
  --force                      忽略 state 中已完成记录，重新处理
  --limit N                    最多处理前 N 讲
  --max-hours N                本次最多提交 N 小时音频
  --speaker 名称               区分发言人选项（默认：${DEFAULT_SPEAKER}）
  --stall-grace-min N          超过 forecastTransDoneTime 的宽限分钟数（默认 15）
  --stall-confirm N            连续无结果字段确认次数，间隔 >= 60 秒（默认 3）
  --stall-max-min N            无 forecast 时的绝对等待上限分钟数（默认 60）
  --transcribe-timeout-min N   单讲等待转写完成的超时分钟数（默认 360）
  --wait-login-min N           未登录时等待人工扫码的分钟数（默认 15）
  --keep-open                  结束后不关闭浏览器窗口
  -h, --help                   显示本帮助

说明：
  - 语言固定为「${LANG}」，导出格式固定为 docx（只导出原文）
  - 默认输入目录需要 --course 或 --in 之一；输出文件名取 {序号}-{标题}.docx
  - 状态与日志在 <project_root>/local/tingwu 下，登录态保存在同目录的 chrome-profile
  - 不点击任何付费/开通类按钮，不修改或删除账号已有任务，不自动处理验证码或滑块
  - 浏览器不走代理
  - ffprobe 为可选：非 MP3 音频（如默认下载的 .m4a）或 MP3 帧头估算失败时用 ffprobe
    估算时长，用于额度预检与 --max-hours 统计；未找到时按时长未知处理`);
}

function nextValue(argv, i, name) {
  if (i + 1 >= argv.length) throw new ArgError(`选项 ${name} 缺少取值`);
  return argv[i + 1];
}

function numberValue(raw, name) {
  const value = Number(raw);
  if (!Number.isFinite(value)) throw new ArgError(`选项 ${name} 需要数字，收到：${raw}`);
  return value;
}

function parseArgs(argv) {
  const args = {
    course: '',
    projectRoot: null,
    inDir: null,
    outDir: null,
    only: [],
    dryRun: false,
    force: false,
    limit: null,
    maxHours: null,
    speaker: DEFAULT_SPEAKER,
    stallGraceMs: STALL_GRACE_MS,
    stallConfirm: STALL_CONFIRM_COUNT,
    stallMaxMs: STALL_MAX_MS,
    transcribeTimeoutMs: 360 * 60 * 1000,
    waitLoginMs: 15 * 60 * 1000,
    keepOpen: false,
  };

  for (let i = 0; i < argv.length; i++) {
    const a = argv[i];
    if (a === '--course') {
      args.course = String(nextValue(argv, i, a) || '').trim();
      i++;
    } else if (a === '--project-root') {
      args.projectRoot = String(nextValue(argv, i, a));
      i++;
    } else if (a === '--in') {
      args.inDir = String(nextValue(argv, i, a));
      i++;
    } else if (a === '--out') {
      args.outDir = String(nextValue(argv, i, a));
      i++;
    } else if (a === '--only') {
      const raw = String(nextValue(argv, i, a) || '');
      i++;
      args.only = args.only.concat(raw.split(',').map((s) => s.trim()).filter(Boolean));
    } else if (a === '--dry-run') {
      args.dryRun = true;
    } else if (a === '--force') {
      args.force = true;
    } else if (a === '--limit') {
      const n = numberValue(nextValue(argv, i, a), a);
      i++;
      if (!Number.isInteger(n) || n < 1) throw new ArgError(`选项 --limit 需要正整数，收到：${n}`);
      args.limit = n;
    } else if (a === '--max-hours') {
      const n = numberValue(nextValue(argv, i, a), a);
      i++;
      if (n <= 0) throw new ArgError(`选项 --max-hours 需要正数，收到：${n}`);
      args.maxHours = n;
    } else if (a === '--speaker') {
      args.speaker = String(nextValue(argv, i, a) || '').trim() || DEFAULT_SPEAKER;
      i++;
    } else if (a === '--stall-grace-min') {
      const n = numberValue(nextValue(argv, i, a), a);
      i++;
      if (n < 0) throw new ArgError(`选项 --stall-grace-min 不能小于 0，收到：${n}`);
      args.stallGraceMs = n * 60 * 1000;
    } else if (a === '--stall-confirm') {
      const n = numberValue(nextValue(argv, i, a), a);
      i++;
      if (n < 1) throw new ArgError(`选项 --stall-confirm 不能小于 1，收到：${n}`);
      args.stallConfirm = Math.round(n);
    } else if (a === '--stall-max-min') {
      const n = numberValue(nextValue(argv, i, a), a);
      i++;
      if (n <= 0) throw new ArgError(`选项 --stall-max-min 需要正数，收到：${n}`);
      args.stallMaxMs = n * 60 * 1000;
    } else if (a === '--transcribe-timeout-min') {
      const n = numberValue(nextValue(argv, i, a), a);
      i++;
      if (n <= 0) throw new ArgError(`选项 --transcribe-timeout-min 需要正数，收到：${n}`);
      args.transcribeTimeoutMs = n * 60 * 1000;
    } else if (a === '--wait-login-min') {
      const n = numberValue(nextValue(argv, i, a), a);
      i++;
      if (n <= 0) throw new ArgError(`选项 --wait-login-min 需要正数，收到：${n}`);
      args.waitLoginMs = n * 60 * 1000;
    } else if (a === '--keep-open') {
      args.keepOpen = true;
    } else if (a === '--help' || a === '-h') {
      printHelp();
      process.exit(0);
    } else {
      throw new ArgError(`未知选项：${a}`);
    }
  }

  if (!args.inDir && !args.course) {
    throw new ArgError('需要 --course 或 --in 之一，用于确定输入目录');
  }
  return args;
}

// ---------------------------------------------------------------------------
// 依赖与运行目录
// ---------------------------------------------------------------------------

function expandHome(value) {
  if (!value) return value;
  if (value === '~') return os.homedir();
  if (value.startsWith('~/') || value.startsWith('~\\')) {
    return path.join(os.homedir(), value.slice(2));
  }
  return value;
}

function resolveProjectRoot(cliValue) {
  const envValue = (process.env.SYNTACIS_PROJECT_ROOT || '').trim();
  if (envValue) return path.resolve(expandHome(envValue));
  if (cliValue) return path.resolve(expandHome(cliValue));
  return process.cwd();
}

function loadPlaywright() {
  const major = Number(String(process.versions.node || '0').split('.')[0]);
  if (!Number.isFinite(major) || major < 18) {
    throw new DepError(
      `Node.js 版本过低（当前 ${process.versions.node}），请安装 Node.js 18 及以上：https://nodejs.org/`);
  }
  try {
    return require('playwright');
  } catch (e) {
    throw new DepError(
      '缺少依赖 playwright。安装方式：\n' +
      '  npm install playwright\n' +
      '运行时把 NODE_PATH 指向 playwright 所在 node_modules 目录，例如：\n' +
      '  NODE_PATH=<node_modules 路径> node scripts/tingwu_transcribe.js --course 示例课程');
  }
}

function findChromeExecutable() {
  const candidates = [];
  const envChrome = (process.env.CHROME_PATH || '').trim();
  if (envChrome) candidates.push(expandHome(envChrome));

  if (process.platform === 'win32') {
    const roots = [
      process.env.PROGRAMFILES,
      process.env['PROGRAMFILES(X86)'],
      process.env.LOCALAPPDATA,
    ].filter(Boolean);
    for (const root of roots) {
      candidates.push(path.join(root, 'Google', 'Chrome', 'Application', 'chrome.exe'));
    }
  } else if (process.platform === 'darwin') {
    candidates.push('/Applications/Google Chrome.app/Contents/MacOS/Google Chrome');
    candidates.push(path.join(os.homedir(), 'Applications', 'Google Chrome.app', 'Contents', 'MacOS', 'Google Chrome'));
  } else {
    for (const name of ['google-chrome', 'google-chrome-stable', 'chromium', 'chromium-browser']) {
      const found = spawnSync('which', [name], { encoding: 'utf8' });
      if (found.status === 0 && found.stdout && found.stdout.trim()) {
        candidates.push(found.stdout.trim());
      }
    }
  }
  return candidates.find((p) => {
    try { return fs.existsSync(p); } catch { return false; }
  }) || '';
}

function requireChrome() {
  const found = findChromeExecutable();
  if (!found) {
    throw new DepError('未检测到系统 Chrome。请安装 Google Chrome：https://www.google.com/chrome/');
  }
  return found;
}

function resolveRuntime(args, projectRoot) {
  const base = path.join(projectRoot, 'local', 'tingwu');
  const inDir = args.inDir
    ? path.resolve(expandHome(args.inDir))
    : path.join(projectRoot, 'archives', '视频、音频资料下载', args.course);
  const outDir = args.outDir
    ? path.resolve(expandHome(args.outDir))
    : path.join(projectRoot, 'archives', '视频文字提取稿');
  return {
    projectRoot,
    inDir,
    outDir,
    baseDir: base,
    stateFile: path.join(base, 'state.json'),
    logDir: path.join(base, 'logs'),
    profileDir: path.join(base, 'chrome-profile'),
    courseLabel: args.course || path.basename(inDir),
  };
}

// ---------------------------------------------------------------------------
// 日志与状态
// ---------------------------------------------------------------------------

let logStream = null;

function timestamp() {
  return new Date().toISOString().replace('T', ' ').slice(0, 19);
}

function initLogging(runtime, args) {
  // dry-run 只读：不创建输出目录与日志文件，仅打印到终端
  if (args && args.dryRun) return;
  fs.mkdirSync(runtime.logDir, { recursive: true });
  fs.mkdirSync(runtime.outDir, { recursive: true });
  const day = new Date().toISOString().slice(0, 10);
  logStream = fs.createWriteStream(path.join(runtime.logDir, `run-${day}.log`), { flags: 'a' });
}

function closeLogging() {
  if (logStream) {
    try { logStream.end(); } catch {}
    logStream = null;
  }
}

function log(msg) {
  const line = `[${timestamp()}] ${msg}`;
  console.log(line);
  if (logStream) logStream.write(line + '\n');
}

function loadState(file) {
  if (!fs.existsSync(file)) return { tasks: {} };
  try {
    const state = JSON.parse(fs.readFileSync(file, 'utf8'));
    if (!state || typeof state !== 'object') return { tasks: {} };
    if (!state.tasks || typeof state.tasks !== 'object') state.tasks = {};
    if (!Array.isArray(state.ignoreTaskIds)) state.ignoreTaskIds = [];
    return state;
  } catch (e) {
    return { tasks: {} };
  }
}

function saveState(state, file) {
  const tmp = `${file}.tmp`;
  fs.mkdirSync(path.dirname(file), { recursive: true });
  fs.writeFileSync(tmp, JSON.stringify(state, null, 2), 'utf8');
  fs.renameSync(tmp, file);
}

// ---------------------------------------------------------------------------
// 音频队列与时长估算
// ---------------------------------------------------------------------------

const SAMPLE_RATES = {
  1: [44100, 48000, 32000],
  2: [22050, 24000, 16000],
  25: [11025, 12000, 8000],
};

const BITRATE_TABLES = {
  '1-1': [0, 32, 64, 96, 128, 160, 192, 224, 256, 288, 320, 352, 384, 416, 448],
  '1-2': [0, 32, 48, 56, 64, 80, 96, 112, 128, 160, 192, 224, 256, 320, 384],
  '1-3': [0, 32, 40, 48, 56, 64, 80, 96, 112, 128, 160, 192, 224, 256, 320],
  '2-1': [0, 32, 48, 56, 64, 80, 96, 112, 128, 144, 160, 176, 192, 224, 256],
  '2-2': [0, 8, 16, 24, 32, 40, 48, 56, 64, 80, 96, 112, 128, 144, 160],
  '2-3': [0, 8, 16, 24, 32, 40, 48, 56, 64, 80, 96, 112, 128, 144, 160],
};

function parseMp3Header(buf, offset) {
  if (offset + 4 > buf.length) return null;
  const b0 = buf[offset];
  const b1 = buf[offset + 1];
  const b2 = buf[offset + 2];
  const b3 = buf[offset + 3];
  if (b0 !== 0xFF || (b1 & 0xE0) !== 0xE0) return null;
  const versionBits = (b1 >> 3) & 0x03;
  const layerBits = (b1 >> 1) & 0x03;
  if (versionBits === 1 || layerBits === 0) return null; // 保留值
  const versionKey = versionBits === 3 ? 1 : 2; // 2 同时涵盖 MPEG2 与 MPEG2.5
  const layer = 4 - layerBits; // 1 / 2 / 3
  const bitrateIndex = (b2 >> 4) & 0x0F;
  const sampleIndex = (b2 >> 2) & 0x03;
  if (bitrateIndex === 0 || bitrateIndex === 15 || sampleIndex === 3) return null;
  const table = BITRATE_TABLES[`${versionKey}-${layer}`];
  if (!table) return null;
  const bitrate = table[bitrateIndex];
  if (!bitrate) return null;
  const symbol = versionBits === 3 ? 1 : (versionBits === 2 ? 2 : 25);
  const sampleRate = SAMPLE_RATES[symbol][sampleIndex];
  let samplesPerFrame = 1152;
  if (layer === 1) samplesPerFrame = 384;
  else if (layer === 3) samplesPerFrame = versionBits === 3 ? 1152 : 576;
  const channelMode = (b3 >> 6) & 0x03;
  const mono = channelMode === 3;
  let sideInfoLen = 0;
  if (layer === 3) {
    if (versionBits === 3) sideInfoLen = mono ? 17 : 32;
    else sideInfoLen = mono ? 9 : 17;
  }
  return { versionBits, layer, bitrate, sampleRate, samplesPerFrame, sideInfoLen };
}

/**
 * 估算 MP3 时长（秒）。优先读 Xing/Info 头里的帧数，否则按首帧码率与音频数据字节估算；
 * 解析失败返回 null。
 */
function estimateMp3DurationSec(filePath) {
  let buf;
  try { buf = fs.readFileSync(filePath); } catch { return null; }
  if (buf.length < 16) return null;
  let start = 0;
  if (buf.toString('latin1', 0, 3) === 'ID3') {
    const size = ((buf[6] & 0x7F) << 21) | ((buf[7] & 0x7F) << 14) |
      ((buf[8] & 0x7F) << 7) | (buf[9] & 0x7F);
    start = 10 + size;
  }
  let end = buf.length;
  if (end >= start + 128 && buf.toString('latin1', end - 128, end - 125) === 'TAG') end -= 128;

  let first = null;
  const limit = Math.min(buf.length - 4, start + 65536);
  for (let i = start; i < limit; i++) {
    if (buf[i] !== 0xFF) continue;
    const header = parseMp3Header(buf, i);
    if (header) { first = { offset: i, ...header }; break; }
  }
  if (!first) return null;

  // Xing / Info 头位于帧头 + side info 之后
  if (first.layer === 3) {
    const xingOffset = first.offset + 4 + first.sideInfoLen;
    if (xingOffset + 12 <= buf.length) {
      const tag = buf.toString('latin1', xingOffset, xingOffset + 4);
      if (tag === 'Xing' || tag === 'Info') {
        const flags = buf.readUInt32BE(xingOffset + 4);
        if (flags & 1) {
          const frames = buf.readUInt32BE(xingOffset + 8);
          if (frames > 0) return (frames * first.samplesPerFrame) / first.sampleRate;
        }
      }
    }
  }

  const audioBytes = Math.max(0, end - first.offset);
  if (!audioBytes || !first.bitrate) return null;
  return (audioBytes * 8) / (first.bitrate * 1000);
}

let ffprobePathCache;
let ffprobeMissingNoted = false;

/**
 * 定位 ffprobe：先查环境变量 FFMPEG_PATH（文件或目录）同目录下的 ffprobe(.exe)，
 * 再查 PATH；未找到返回 null。
 */
function findFfprobe() {
  const names = process.platform === 'win32' ? ['ffprobe.exe', 'ffprobe'] : ['ffprobe'];
  const envValue = (process.env.FFMPEG_PATH || '').trim();
  if (envValue) {
    const expanded = expandHome(envValue);
    let dir;
    try {
      dir = fs.statSync(expanded).isDirectory() ? expanded : path.dirname(expanded);
    } catch {
      dir = path.dirname(expanded);
    }
    for (const name of names) {
      const candidate = path.join(dir, name);
      try {
        if (fs.statSync(candidate).isFile()) return candidate;
      } catch {}
    }
  }
  for (const name of names) {
    const probe = spawnSync(name, ['-version'], { stdio: 'ignore' });
    if (probe.status === 0) return name;
  }
  return null;
}

function resolveFfprobe() {
  if (ffprobePathCache === undefined) ffprobePathCache = findFfprobe();
  return ffprobePathCache;
}

/**
 * 用 ffprobe 读取 format=duration（秒）估算时长；ffprobe 不可用或解析失败返回 null。
 */
function estimateDurationWithFfprobe(filePath) {
  const ffprobe = resolveFfprobe();
  if (!ffprobe) return null;
  try {
    const result = spawnSync(ffprobe, [
      '-v', 'error',
      '-show_entries', 'format=duration',
      '-of', 'default=noprint_wrappers=1:nokey=1',
      filePath,
    ], { encoding: 'utf8', timeout: 30000 });
    if (result.status !== 0) return null;
    const seconds = parseFloat(String(result.stdout || '').trim());
    return Number.isFinite(seconds) && seconds > 0 ? seconds : null;
  } catch {
    return null;
  }
}

function listAudioFiles(runtime, args) {
  if (!fs.existsSync(runtime.inDir) || !fs.statSync(runtime.inDir).isDirectory()) {
    throw new ArgError(`输入目录不存在：${runtime.inDir}`);
  }
  const files = fs.readdirSync(runtime.inDir)
    .filter((name) => /\.(?:mp3|m4a)$/i.test(name))
    .sort((a, b) => a.localeCompare(b, 'en', { numeric: true }));

  let lessons = files.map((fileName) => {
    const stem = fileName.replace(/\.(?:mp3|m4a)$/i, '');
    const match = stem.match(/^(\d+)-(.*)$/);
    const index = match ? String(match[1]).padStart(2, '0') : stem;
    const title = match ? match[2].trim() || stem : stem;
    const filePath = path.join(runtime.inDir, fileName);
    let sizeMB = null;
    try { sizeMB = +(fs.statSync(filePath).size / (1024 * 1024)).toFixed(1); } catch {}
    // MP3 帧头估算仅适用于 .mp3；m4a 会误命中帧同步字，直接走 ffprobe 兜底
    let durationSec = /\.mp3$/i.test(fileName) ? estimateMp3DurationSec(filePath) : null;
    if (durationSec == null) {
      durationSec = estimateDurationWithFfprobe(filePath);
      if (durationSec == null && !resolveFfprobe() && !ffprobeMissingNoted) {
        ffprobeMissingNoted = true;
        log('未找到 ffprobe，无法估算非 MP3 音频时长，按时长未知处理（可设置 FFMPEG_PATH 指向 ffmpeg 所在目录）');
      }
    }
    return {
      index,
      title,
      fileName,
      stem,
      filePath,
      sizeMB,
      durationSec,
      durationMin: durationSec != null ? durationSec / 60 : null,
    };
  });

  if (args.only && args.only.length) {
    const wanted = new Set(args.only.map((s) => String(s).padStart(2, '0')));
    lessons = lessons.filter((lesson) => wanted.has(lesson.index));
  }
  if (args.limit) lessons = lessons.slice(0, args.limit);
  return lessons;
}

// ---------------------------------------------------------------------------
// 工具函数
// ---------------------------------------------------------------------------

const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

async function withTimeout(promise, ms, label) {
  let timer;
  try {
    return await Promise.race([
      promise,
      new Promise((_, reject) => {
        timer = setTimeout(() => reject(new Error(label)), ms);
        if (timer.unref) timer.unref();
      }),
    ]);
  } finally {
    clearTimeout(timer);
  }
}

function safeRegexEscape(text) {
  return String(text).replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
}

async function safeClick(locator, label, timeout = 8000) {
  const text = ((await locator.innerText({ timeout: 3000 }).catch(() => '')) || '').trim();
  if (FORBIDDEN_CLICK.test(text)) {
    throw new Error(`GUARD_FORBIDDEN_CLICK: ${label} "${text.slice(0, 30)}"`);
  }
  await locator.click({ timeout });
}

// ---------------------------------------------------------------------------
// 浏览器启动与页面护栏
// ---------------------------------------------------------------------------

async function launchBrowser(playwright, profileDir) {
  fs.mkdirSync(profileDir, { recursive: true });
  let context;
  try {
    context = await playwright.chromium.launchPersistentContext(profileDir, {
      channel: 'chrome',
      headless: false,
      acceptDownloads: true,
      viewport: { width: 1440, height: 900 },
      // --no-proxy-server 保证不走系统代理
      args: ['--no-proxy-server', '--disable-blink-features=AutomationControlled'],
    });
  } catch (e) {
    const msg = (e && e.message) || String(e);
    if (/distribution 'chrome' is not found|chrome.*not found|Missing Chrome/i.test(msg)) {
      throw new DepError('未检测到可用的系统 Chrome。请安装 Google Chrome：https://www.google.com/chrome/');
    }
    throw e;
  }
  context.setDefaultTimeout(60000);
  const pages = context.pages();
  const page = pages.length ? pages[0] : await context.newPage();

  // 页面内点击拦截：含付费/开通/权益字样的按钮与链接直接拦截
  await context.addInitScript((forbiddenSource) => {
    const re = new RegExp(forbiddenSource);
    window.addEventListener('click', (ev) => {
      let el = ev.target;
      for (let i = 0; i < 5 && el; i++, el = el.parentElement) {
        if (el.matches && el.matches('a,button,[role="button"]')) {
          const text = (el.innerText || el.textContent || '').trim();
          if (re.test(text)) {
            ev.preventDefault();
            ev.stopPropagation();
            console.warn('Blocked paid action: ' + text.slice(0, 30));
          }
        }
      }
    }, true);
  }, FORBIDDEN_CLICK.source);

  page.on('dialog', async (d) => {
    try { await d.dismiss(); } catch {}
  });

  return { context, page };
}

// ---------------------------------------------------------------------------
// 登录 / 额度 / 拦截
// ---------------------------------------------------------------------------

async function triggerLogin(page) {
  const modalQr = page.locator('text=扫码登录').first();
  if (await modalQr.isVisible().catch(() => false)) {
    return { clicked: false, reason: 'qr-visible' };
  }
  const candidates = [
    page.getByRole('button', { name: /^立即登录$/ }).first(),
    page.getByText('立即登录', { exact: true }).first(),
    page.getByText('登录', { exact: true }).first(),
  ];
  for (const loc of candidates) {
    if (await loc.isVisible().catch(() => false)) {
      const text = ((await loc.innerText().catch(() => '')) || '').trim();
      if (FORBIDDEN_CLICK.test(text)) continue;
      await loc.click({ timeout: 5000 }).catch(() => {});
      await sleep(1500);
      return { clicked: true, text };
    }
  }
  return { clicked: false, reason: 'no-login-button' };
}

async function checkLoginOnce(page) {
  try {
    const url = page.url();
    if (/login|passport|signin/i.test(url)) {
      return { loggedIn: false, reason: 'url-login:' + url };
    }
    const bodyText = (await page.locator('body').innerText({ timeout: 5000 }).catch(() => '')) || '';
    const avatarCount = await page.locator('.AvatarMarginLeft').count().catch(() => 0);
    for (let i = 0; i < avatarCount; i++) {
      if (await page.locator('.AvatarMarginLeft').nth(i).isVisible().catch(() => false)) {
        return { loggedIn: true, reason: 'avatar' };
      }
    }
    if (LOGIN_HINT.test(bodyText.slice(0, 4000))) {
      return { loggedIn: false, reason: 'login-text' };
    }
    return { loggedIn: false, reason: 'no-avatar' };
  } catch (e) {
    return { loggedIn: false, reason: 'err:' + String((e && e.message) || e).slice(0, 80) };
  }
}

async function waitForLoginWithBell(page, waitMs) {
  log('未登录：等待人工扫码登录（窗口保持打开）');
  await page.bringToFront().catch(() => {});
  const trig = await triggerLogin(page).catch((e) => ({ clicked: false, reason: e.message }));
  log('triggerLogin: ' + JSON.stringify(trig));
  const deadline = Date.now() + waitMs;
  let triggerTries = 0;
  while (Date.now() < deadline) {
    process.stdout.write('\x07');
    console.log(`[${timestamp()}] WAIT_LOGIN 请在 Chrome 窗口扫码登录，剩余 ${Math.max(0, Math.round((deadline - Date.now()) / 1000))}s`);
    await sleep(5000);
    if (page.isClosed()) throw new Error('PAGE_CLOSED_WHILE_WAITING_LOGIN');
    const st = await checkLoginOnce(page);
    if (st.loggedIn) {
      log('扫码登录成功: ' + st.reason);
      return true;
    }
    if (triggerTries < 6) {
      triggerTries++;
      const qr = await page.locator('text=扫码登录').first().isVisible().catch(() => false);
      if (!qr) await triggerLogin(page).catch(() => {});
    }
    const bodyText = await page.locator('body').innerText().catch(() => '');
    if (/二维码.{0,6}(失效|过期)|点击刷新|刷新二维码/.test(bodyText)) {
      const refresh = page.getByText(/点击刷新|刷新二维码|刷新/).first();
      if (await refresh.isVisible().catch(() => false)) {
        log('二维码过期，点击刷新');
        await refresh.click({ timeout: 3000 }).catch(() => {});
      }
    }
  }
  return false;
}

async function ensureLoggedInWithBell(page, waitMs) {
  let st = await checkLoginOnce(page);
  if (st.loggedIn) return true;
  log(`登录态检查: ${st.reason}，url=${page.url()}`);
  if (!/tingwu\.aliyun\.com/i.test(page.url()) || /login|passport/i.test(page.url())) {
    await page.goto(HOME_URL, { waitUntil: 'domcontentloaded', timeout: 60000 }).catch(() => {});
    for (let i = 0; i < 10; i++) {
      await sleep(1000);
      st = await checkLoginOnce(page);
      if (st.loggedIn) return true;
    }
  }
  const ok = await waitForLoginWithBell(page, waitMs);
  if (!ok) return false;
  await page.goto(HOME_URL, { waitUntil: 'domcontentloaded', timeout: 60000 }).catch(() => {});
  await sleep(3000);
  return (await checkLoginOnce(page)).loggedIn;
}

async function readQuotaOnce(page) {
  const avatar = page.locator('.AvatarMarginLeft').first();
  if (!(await avatar.isVisible().catch(() => false))) return { raw: '', remainingMinutes: null };
  await avatar.click({ timeout: 5000 }).catch(() => {});
  await sleep(1200);
  const body = (await page.locator('body').innerText().catch(() => '')) || '';
  const flat = body.replace(/\s+/g, ' ');
  const idx = flat.indexOf('剩余转写时长');
  let raw = '';
  let remainingMinutes = null;
  if (idx >= 0) {
    raw = flat.slice(Math.max(0, idx - 40), idx + 8).trim();
    const hoursMatch = raw.match(/(\d+(?:\.\d+)?)\s*小时(?:\s*(\d+(?:\.\d+)?)\s*分钟)?/);
    const minMatch = raw.match(/(\d+(?:\.\d+)?)\s*分钟/);
    if (hoursMatch) {
      remainingMinutes = parseFloat(hoursMatch[1]) * 60 +
        (hoursMatch[2] ? parseFloat(hoursMatch[2]) : 0);
    } else if (minMatch) {
      remainingMinutes = parseFloat(minMatch[1]);
    }
  }
  await page.keyboard.press('Escape').catch(() => {});
  await page.mouse.click(5, 5).catch(() => {});
  await sleep(400);
  return { raw, remainingMinutes };
}

async function openQuota(page, retries = 2) {
  for (let i = 0; i <= retries; i++) {
    const result = await readQuotaOnce(page);
    if (result.remainingMinutes != null) return result;
    if (i < retries) {
      log(`额度读取失败，回到首页重试 (${i + 1}/${retries})`);
      await page.goto(HOME_URL, { waitUntil: 'domcontentloaded', timeout: 60000 }).catch(() => {});
      await sleep(3000);
    }
  }
  return { raw: '', remainingMinutes: null };
}

async function checkPaidPopup(page) {
  const modalTexts = await page.locator('.ant-modal-body, .ant-modal-content, [role="dialog"]')
    .allInnerTexts().catch(() => []);
  for (const text of modalTexts) {
    if (/开通会员|立即开通|购买时长|充值|付费升级|套餐购买|权益加油站|获取转写时长|转写时长已用完/.test(text) &&
      !/登录/.test(text.slice(0, 20))) {
      throw new Error('PAID_POPUP_DETECTED: ' + text.slice(0, 120).replace(/\s+/g, ' '));
    }
  }
}

async function assertNotBlocked(page) {
  await checkPaidPopup(page);
  const text = ((await page.locator('body').innerText().catch(() => '')) || '').replace(/\s+/g, ' ');
  // 历史失败任务可能含「上传失败」，这里只匹配额度耗尽的文案
  if (QUOTA_EXHAUSTED_RE.test(text)) {
    const match = text.match(/.{0,30}(转写时长已用完|权益加油站|获取转写时长).{0,30}/);
    throw new Error('QUOTA_EXHAUSTED: ' + (match ? match[0] : ''));
  }
}

// ---------------------------------------------------------------------------
// 听悟接口（同源 fetch，复用登录态，只读）
// ---------------------------------------------------------------------------

async function fetchTransListOnce(page) {
  const timeoutMs = FETCH_LIST_TIMEOUT_MS;
  const res = await withTimeout(page.evaluate(async (ms) => {
    const body = {
      action: 'getTransList',
      version: '1.0',
      userId: '',
      filter: {
        status: [0, 1, 2, 3, 4],
        fileTypes: [],
        beginTime: '',
        mediaType: '',
        endTime: '',
        showName: '',
        read: '',
        dirId: 0,
        lang: '',
        shareUserId: '',
        client: '',
      },
      orderType: 0,
      orderDesc: true,
      preview: 1,
      pageNo: 1,
      pageSize: 100,
    };
    const ctrl = new AbortController();
    const timer = setTimeout(() => ctrl.abort(), ms);
    try {
      const r = await fetch('/api/trans/request?getTransList&c=web', {
        method: 'POST',
        headers: { 'content-type': 'application/json' },
        body: JSON.stringify(body),
        signal: ctrl.signal,
      });
      if (!r.ok) return { __err: 'HTTP_' + r.status };
      return await r.json();
    } catch (e) {
      const name = e && e.name;
      if (name === 'AbortError') return { __err: `FETCH_TIMEOUT_${ms}ms` };
      return { __err: String((e && e.message) || e) };
    } finally {
      clearTimeout(timer);
    }
  }, timeoutMs), timeoutMs + EVALUATE_OVERHEAD_MS, `EVALUATE_TIMEOUT_${timeoutMs + EVALUATE_OVERHEAD_MS}ms`);

  if (!res || res.__err) {
    throw new Error('TRANS_LIST_FETCH_FAILED: ' + ((res && res.__err) || 'empty response'));
  }
  if (res.code !== '0' || !Array.isArray(res.data)) {
    throw new Error(`TRANS_LIST_BAD_RESPONSE: code=${res && res.code} msg=${(res && (res.message || res.msg)) || ''}`);
  }
  return res.data.map((t) => ({
    taskId: t.taskId,
    transId: t.transId,
    status: t.status,
    statusMsg: t.statusMsg || '',
    showName: (t.tag && t.tag.showName) || t.showName || '',
    wordCount: t.wordCount,
    duration: t.duration,
    fileSize: t.fileSize,
    showTime: t.showTime,
    transStartTime: t.transStartTime,
    forecastTransDoneTime: t.forecastTransDoneTime,
    dirId: t.dir && t.dir.dirId,
  }));
}

async function fetchTransList(page, opts = {}) {
  const retries = opts.retries != null ? opts.retries : FETCH_LIST_RETRIES;
  let lastErr;
  for (let i = 0; i < retries; i++) {
    try {
      return await fetchTransListOnce(page);
    } catch (e) {
      lastErr = e;
      if (i < retries - 1) {
        log(`任务列表拉取失败 (${i + 1}/${retries}): ${String(e.message).slice(0, 160)}；5 秒后重试`);
        await sleep(5000);
      }
    }
  }
  throw lastErr;
}

async function fetchTransResultOnce(page, transId) {
  const timeoutMs = FETCH_RESULT_TIMEOUT_MS;
  const res = await withTimeout(page.evaluate(async ({ id, ms }) => {
    const ctrl = new AbortController();
    const timer = setTimeout(() => ctrl.abort(), ms);
    try {
      const r = await fetch('/api/trans/getTransResult?c=web', {
        method: 'POST',
        headers: { 'content-type': 'application/json' },
        body: JSON.stringify({ action: 'getTransResult', version: '1.0', transId: id }),
        signal: ctrl.signal,
      });
      if (!r.ok) return { __err: 'HTTP_' + r.status };
      return await r.json();
    } catch (e) {
      const name = e && e.name;
      if (name === 'AbortError') return { __err: `FETCH_TIMEOUT_${ms}ms` };
      return { __err: String((e && e.message) || e) };
    } finally {
      clearTimeout(timer);
    }
  }, { id: transId, ms: timeoutMs }), timeoutMs + EVALUATE_OVERHEAD_MS,
  `EVALUATE_TIMEOUT_${timeoutMs + EVALUATE_OVERHEAD_MS}ms`);

  if (!res || res.__err) {
    throw new Error('TRANS_RESULT_FETCH_FAILED: ' + ((res && res.__err) || 'empty response'));
  }
  if (res.code !== '0' || !res.data || typeof res.data !== 'object') {
    throw new Error(`TRANS_RESULT_BAD_RESPONSE: code=${res && res.code} msg=${(res && (res.message || res.msg)) || ''}`);
  }
  const d = res.data;
  return {
    taskId: d.taskId,
    transId: d.transId || transId,
    status: d.status,
    statusMsg: d.statusMsg || '',
    showName: (d.tag && d.tag.showName) || d.showName || '',
    wordCount: d.wordCount,
    duration: d.duration,
    fileSize: d.fileSize,
    showTime: d.showTime,
    transStartTime: d.transStartTime,
    forecastTransDoneTime: d.forecastTransDoneTime,
    serverCurrentTime: d.serverCurrentTime,
    result: d.result,
  };
}

async function fetchTransResult(page, transId, opts = {}) {
  const retries = opts.retries != null ? opts.retries : FETCH_RESULT_RETRIES;
  let lastErr;
  for (let i = 0; i < retries; i++) {
    try {
      return await fetchTransResultOnce(page, transId);
    } catch (e) {
      lastErr = e;
      if (i < retries - 1) {
        log(`任务详情拉取失败 (${i + 1}/${retries}) transId=${transId}: ${String(e.message).slice(0, 160)}；5 秒后重试`);
        await sleep(5000);
      }
    }
  }
  throw lastErr;
}

function resultPayloadLength(result) {
  if (typeof result === 'string') return result.trim().length;
  if (Array.isArray(result)) return result.length;
  if (result && typeof result === 'object') return Object.keys(result).length;
  return 0;
}

function hasResultPayload(detail) {
  if (!detail) return false;
  const r = detail.result;
  if (typeof r === 'string') return r.trim().length > 0;
  if (Array.isArray(r)) return r.length > 0;
  if (r && typeof r === 'object') return Object.keys(r).length > 0;
  return false;
}

// 详情接口的 result / wordCount / duration 是否全部为空（卡死判据使用）
function detailResultState(detail) {
  const wordCount = Number(detail && detail.wordCount);
  const duration = Number(detail && detail.duration);
  const hasResult = hasResultPayload(detail);
  const hasWordCount = Number.isFinite(wordCount) && wordCount > 0;
  const hasDuration = Number.isFinite(duration) && duration > 0;
  return {
    hasResult,
    hasWordCount,
    hasDuration,
    any: hasResult || hasWordCount || hasDuration,
    resultLen: resultPayloadLength(detail && detail.result),
  };
}

// 完成判据：详情 status === 0 且 result 非空 且 wordCount > 0
function isDetailComplete(detail) {
  if (!detail || detail.status !== 0) return false;
  const state = detailResultState(detail);
  return state.hasResult && state.hasWordCount;
}

function describeCompletionCriteria(detail) {
  const state = detailResultState(detail);
  const ok = isDetailComplete(detail);
  const wordCount = detail.wordCount == null ? '缺失' : detail.wordCount;
  const duration = detail.duration == null ? '缺失' : detail.duration;
  return {
    ok,
    state,
    text: `status=${detail.status} resultLen=${state.resultLen} wordCount=${wordCount} duration=${duration} => ` +
      `完成判据${ok ? '满足(status=0 且 result 非空 且 wordCount>0)' : '未满足'}`,
  };
}

function matchLessonTasks(tasks, lesson) {
  const stem = lesson.stem;
  const titleNorm = lesson.title.replace(/\s+/g, '');
  return tasks.filter((t) => t.showName === stem || t.showName === lesson.fileName ||
    (t.showName && t.showName.replace(/\s+/g, '').startsWith(titleNorm) &&
      t.showName.length <= stem.length + 2));
}

function pickReusableTask(tasks, lesson, ignoreSet) {
  const mine = matchLessonTasks(tasks, lesson)
    .filter((t) => !(ignoreSet && ignoreSet.has(t.taskId)))
    .filter((t) => t.status === 0 || t.status === 1)
    .sort((a, b) => (b.showTime || 0) - (a.showTime || 0));
  // 优先复用已完成任务，其次进行中任务
  return mine.find((t) => t.status === 0) || mine[0] || null;
}

function taskDetailUrl(task) {
  return `${ORIGIN}/doc/transcripts/${task.transId}`;
}

// ---------------------------------------------------------------------------
// 上传
// ---------------------------------------------------------------------------

async function openUploadModal(page) {
  const entry = page.locator('[data-e2e-test-id="home_fileTrans_div"]').first();
  await entry.waitFor({ state: 'visible', timeout: 15000 });
  await safeClick(entry, '上传入口', 8000);
  const localEntry = page.locator('[data-e2e-test-id="homepage_file_div"]').first();
  await localEntry.waitFor({ state: 'visible', timeout: 15000 });
  await safeClick(localEntry, '本地上传', 8000);
  await page.locator('[data-e2e-test-id="homeTransFile_upload_div"]').first()
    .waitFor({ state: 'visible', timeout: 15000 });
  await sleep(600);
}

async function pickOption(page, containerSel, optionText, label) {
  const box = page.locator(containerSel).first();
  const opt = box.locator('div')
    .filter({ hasText: new RegExp(`^\\s*${safeRegexEscape(optionText)}\\s*$`) })
    .first();
  if (!(await opt.count())) {
    const texts = await box.locator('div').allInnerTexts().catch(() => []);
    log(`${label}: 未找到选项 "${optionText}"，现有: ${texts.map((s) => s.trim()).filter(Boolean).join(' / ')}`);
    return false;
  }
  const cls = (await opt.getAttribute('class')) || '';
  if (!/\bbtnActive\b/.test(cls)) {
    log(`${label}: 点击 "${optionText}"`);
    await safeClick(opt, label, 5000);
    await sleep(500);
  } else {
    log(`${label}: 已是 "${optionText}"`);
  }
  const active = await box.locator('.btnActive').allInnerTexts().catch(() => []);
  log(`${label}: 当前选中 = ${active.map((s) => s.trim()).join(', ')}`);
  return true;
}

function describeTask(t) {
  return `taskId=${t.taskId} status=${t.status}` +
    (t.statusMsg ? ` statusMsg=${t.statusMsg}` : '') +
    (t.fileSize != null ? ` fileSize=${t.fileSize}` : '') +
    (t.transId ? ` transId=${t.transId}` : '');
}

function readUploadUi(flat, lesson) {
  const key = lesson.stem.slice(0, Math.min(lesson.stem.length, 14));
  const idx = flat.indexOf(key);
  if (idx < 0) return { progress: null, text: '' };
  let seg = flat.slice(idx, idx + 160);
  const posIdx = seg.indexOf('位置：');
  if (posIdx >= 0) seg = seg.slice(0, posIdx + 20);
  const pct = seg.match(/已上传\((\d+)%\)/);
  return { progress: pct ? Number(pct[1]) : null, text: seg.slice(0, 120) };
}

async function uploadLessonAttempt(page, lesson, args) {
  log(`${lesson.index} 开始上传: ${lesson.fileName}`);
  await page.goto(HOME_URL, { waitUntil: 'domcontentloaded', timeout: 60000 });
  await sleep(3000);
  await assertNotBlocked(page);

  // 记录提交前已有任务 id，只认本次新建的任务
  let beforeList;
  try {
    beforeList = await fetchTransList(page);
  } catch (e) {
    throw new Error(`UPLOAD_PRE_LIST_FAILED: ${e.message}`);
  }
  const beforeIds = new Set(beforeList.map((t) => t.taskId));

  await openUploadModal(page);
  await assertNotBlocked(page);
  log(`${lesson.index} 上传弹窗已打开`);

  await pickOption(page, '[data-e2e-test-id="homeTransFile_chooseLan_select"]', LANG, '语言');
  await pickOption(page, '[data-e2e-test-id="homeTransFile_speaker_div"]', args.speaker, '发言人');

  const input = page.locator('.ant-modal input[type="file"]').first();
  await input.waitFor({ state: 'attached', timeout: 10000 });
  log(`${lesson.index} setInputFiles: ${lesson.fileName} (${lesson.sizeMB != null ? lesson.sizeMB + 'MB' : '大小未知'})`);
  await input.setInputFiles(lesson.filePath);
  await sleep(1500);

  const btn = page.locator('.ant-modal button.ant-btn-primary:has-text("开始转写")').first();
  await btn.waitFor({ state: 'visible', timeout: 15000 });
  const deadline = Date.now() + 60000;
  let enabled = false;
  while (Date.now() < deadline) {
    if (!(await btn.isDisabled().catch(() => true))) { enabled = true; break; }
    await sleep(1000);
  }
  if (!enabled) throw new Error('SUBMIT_BUTTON_STILL_DISABLED');
  const submitStart = Date.now() - 3000;
  await safeClick(btn, '开始转写', 10000);
  log(`${lesson.index} 已点击「开始转写」，进入上传阶段（上传完成前任务 status=4 属正常，status=2 才是失败）`);

  for (let i = 0; i < 30; i++) {
    if (!(await page.locator('.ant-modal-content').first().isVisible().catch(() => false))) break;
    await sleep(1000);
  }
  log(`${lesson.index} 弹窗已关闭`);

  let localBytes = null;
  try { localBytes = fs.statSync(lesson.filePath).size; } catch {}

  const uploadDeadline = Date.now() + UPLOAD_TIMEOUT_MS;
  let newTask = null;
  let lastSeen = null;
  let lastProgress = null;
  let lastProgressAt = Date.now();
  let sizeMismatchSince = 0;

  while (Date.now() < uploadDeadline) {
    if (page.isClosed()) throw new Error('PAGE_CLOSED_WHILE_UPLOADING');
    await assertNotBlocked(page);
    let tasks;
    try {
      tasks = await fetchTransList(page, { retries: 1 });
    } catch (e) {
      log(`${lesson.index} 上传轮询: 任务列表拉取失败 ${String(e.message).slice(0, 160)}（心跳，继续等待）`);
      await sleep(UPLOAD_POLL_MS);
      continue;
    }
    const candidates = matchLessonTasks(tasks, lesson)
      .filter((t) => !beforeIds.has(t.taskId) && (t.showTime || 0) >= submitStart - 5000)
      .sort((a, b) => (b.showTime || 0) - (a.showTime || 0));
    const t = candidates[0] || null;

    const flat = ((await page.locator('body').innerText().catch(() => '')) || '').replace(/\s+/g, ' ');
    const ui = readUploadUi(flat, lesson);
    if (ui.progress != null && ui.progress !== lastProgress) {
      lastProgress = ui.progress;
      lastProgressAt = Date.now();
    }

    if (t) {
      lastSeen = t;
      if (t.status === 2) {
        throw new Error(`UPLOAD_FAILED: ${describeTask(t)}${t.statusMsg ? ' (' + t.statusMsg + ')' : ''}`);
      }
      if (t.status === 0 || t.status === 1) {
        if (localBytes != null && t.fileSize != null && Math.abs(t.fileSize - localBytes) <= 1024) {
          newTask = t;
          break;
        }
        // 已进入转写但文件大小缺失/不符：最多等待 20 秒让服务端记录落定
        if (!sizeMismatchSince) {
          sizeMismatchSince = Date.now();
          log(`${lesson.index} 任务已进入转写但文件大小待确认: server=${t.fileSize} local=${localBytes}，等待复核`);
        } else if (Date.now() - sizeMismatchSince > 20000) {
          throw new Error(`UPLOAD_SIZE_MISMATCH: ${describeTask(t)} localBytes=${localBytes}`);
        }
      }
      // status=4/3：上传尚未完成或待确认，继续等待
    }

    const note = [
      t ? describeTask(t) : '等待任务创建',
      ui.progress != null ? `已上传(${ui.progress}%)` : '',
    ].filter(Boolean).join(' ');
    log(`${lesson.index} 上传状态: ${note}`);

    if (lastProgress != null && Date.now() - lastProgressAt > UPLOAD_STALL_MS) {
      throw new Error(`UPLOAD_STALLED: 进度停留在 ${lastProgress}% 超过 ${Math.round(UPLOAD_STALL_MS / 60000)} 分钟` +
        (lastSeen ? ` (${describeTask(lastSeen)})` : ''));
    }

    await sleep(UPLOAD_POLL_MS);
  }
  if (!newTask) {
    throw new Error(`UPLOAD_TIMEOUT: ${Math.round(UPLOAD_TIMEOUT_MS / 60000)} 分钟内上传未完成` +
      (lastSeen ? ` (${describeTask(lastSeen)})` : ' (未在任务列表发现新任务)'));
  }
  log(`${lesson.index} 上传完成并进入转写队列: ${describeTask(newTask)} showTime=${newTask.showTime}`);
  return {
    taskId: newTask.taskId,
    transId: newTask.transId,
    status: newTask.status,
    url: taskDetailUrl(newTask),
    task: newTask,
  };
}

function isRetryableUploadError(msg) {
  if (/QUOTA_|PAID_POPUP|GUARD_FORBIDDEN|LOGIN_|PAGE_CLOSED/.test(msg)) return false;
  return /^UPLOAD_|^SUBMIT_|net::ERR_ABORTED|Timeout \d+ms exceeded/.test(msg);
}

async function uploadLesson(page, lesson, state, args, runtime) {
  let lastErr;
  for (let attempt = 1; attempt <= UPLOAD_MAX_ATTEMPTS; attempt++) {
    try {
      const info = await uploadLessonAttempt(page, lesson, args);
      if (attempt > 1) log(`${lesson.index} 第 ${attempt} 次上传成功`);
      return info;
    } catch (e) {
      lastErr = e;
      const msg = (e && e.message) || String(e);
      if (attempt >= UPLOAD_MAX_ATTEMPTS || !isRetryableUploadError(msg)) throw e;
      log(`${lesson.index} 第 ${attempt} 次上传失败: ${msg.slice(0, 240)}；5 秒后自动重试（共 ${UPLOAD_MAX_ATTEMPTS} 次）`);
      await sleep(5000);
    }
  }
  throw lastErr;
}

// ---------------------------------------------------------------------------
// 等待完成 + 导出
// ---------------------------------------------------------------------------

function parseTimeMs(value) {
  if (value == null || value === '') return 0;
  const n = Number(value);
  if (Number.isFinite(n) && n > 0) {
    if (n > 1e12) return n;
    if (n > 1e9) return n * 1000;
    return 0;
  }
  const parsed = Date.parse(String(value));
  return Number.isFinite(parsed) ? parsed : 0;
}

async function waitTranscribeDone(page, lesson, state, args, runtime) {
  let task = null;
  const waitStart = Date.now();
  const deadline = waitStart + args.transcribeTimeoutMs;
  const ignoreSet = new Set(state.ignoreTaskIds || []);
  let stallTaskId = '';
  let stallBase = 0;
  let emptyStreak = 0;
  let lastEmptyAt = 0;

  while (Date.now() < deadline) {
    await sleep(POLL_INTERVAL_MS);
    if (page.isClosed()) throw new Error('PAGE_CLOSED_WHILE_WAITING');
    await assertNotBlocked(page);
    let tasks;
    try {
      tasks = await fetchTransList(page, { retries: 2 });
    } catch (e) {
      const waitedMin = ((Date.now() - waitStart) / 60000).toFixed(1);
      log(`${lesson.index} 等待转写: 任务列表拉取失败 ${String(e.message).slice(0, 160)}（心跳，已等待 ${waitedMin}min，继续）`);
      continue;
    }
    const mine = matchLessonTasks(tasks, lesson)
      .filter((t) => !ignoreSet.has(t.taskId))
      .sort((a, b) => (b.showTime || 0) - (a.showTime || 0));
    // 列表接口只用于发现任务：优先 state 记录的任务，否则最新进行中/已完成任务
    const cur = state.tasks[lesson.index] || {};
    task = (cur.taskId && mine.find((t) => t.taskId === cur.taskId)) ||
      mine.find((t) => t.status === 0 || t.status === 1) || mine[0];
    if (!task) {
      const waitedMin = ((Date.now() - waitStart) / 60000).toFixed(1);
      log(`${lesson.index} 等待转写: 任务列表中暂未找到（心跳，已等待 ${waitedMin}min）`);
      continue;
    }
    if (task.status === 4) throw new Error(`TRANSCRIBE_FAILED: taskId=${task.taskId} status=4`);
    if (task.status === 2) {
      if (QUOTA_EXHAUSTED_RE.test(task.statusMsg || '')) {
        throw new Error('QUOTA_EXHAUSTED: ' + task.statusMsg);
      }
      throw new Error(`TRANSCRIBE_FAILED: ${describeTask(task)}${task.statusMsg ? ' (' + task.statusMsg + ')' : ''}`);
    }

    // 完成判定以 getTransResult 详情为权威，列表的 status=0 不作为完成依据
    const transId = task.transId || cur.transId || '';
    let detail = null;
    if (transId) {
      try {
        detail = await fetchTransResult(page, transId, { retries: 2 });
      } catch (e) {
        const waitedMin = ((Date.now() - waitStart) / 60000).toFixed(1);
        log(`${lesson.index} 等待转写: 详情拉取失败 ${String(e.message).slice(0, 160)}（心跳，已等待 ${waitedMin}min，继续）`);
      }
    } else {
      log(`${lesson.index} 等待转写: 任务缺少 transId，无法用详情接口确认完成 taskId=${task.taskId}（心跳，继续）`);
    }

    if (detail && detail.status === 4) {
      throw new Error(`TRANSCRIBE_FAILED: taskId=${detail.taskId || task.taskId} status=4`);
    }
    if (detail && detail.status === 2) {
      if (QUOTA_EXHAUSTED_RE.test(detail.statusMsg || '')) {
        throw new Error('QUOTA_EXHAUSTED: ' + detail.statusMsg);
      }
      throw new Error(`TRANSCRIBE_FAILED: ${describeTask(detail)}${detail.statusMsg ? ' (' + detail.statusMsg + ')' : ''}`);
    }

    // 卡死计时的任务起点（transStartTime / submittedAt）
    if (stallTaskId !== task.taskId || !stallBase) {
      stallTaskId = task.taskId;
      const transMs = parseTimeMs((detail && detail.transStartTime) || task.transStartTime);
      const subMs = (cur.taskId === task.taskId && cur.submittedAt) ? parseTimeMs(cur.submittedAt) : 0;
      stallBase = Math.max(transMs, subMs) || waitStart;
      if (stallBase > Date.now()) stallBase = Date.now();
      emptyStreak = 0;
      lastEmptyAt = 0;
    }

    if (detail) {
      const criteria = describeCompletionCriteria(detail);
      if (criteria.ok) {
        task = {
          ...task,
          taskId: detail.taskId || task.taskId,
          transId: detail.transId || transId,
          status: detail.status,
          statusMsg: detail.statusMsg || '',
          wordCount: detail.wordCount,
          duration: detail.duration,
          fileSize: detail.fileSize != null ? detail.fileSize : task.fileSize,
          showTime: detail.showTime != null ? detail.showTime : task.showTime,
          transStartTime: detail.transStartTime != null ? detail.transStartTime : task.transStartTime,
          forecastTransDoneTime: detail.forecastTransDoneTime != null
            ? detail.forecastTransDoneTime : task.forecastTransDoneTime,
        };
        log(`${lesson.index} 转写完成(详情确认): taskId=${task.taskId} transId=${task.transId} ` +
          `status=${detail.status} wordCount=${task.wordCount} duration=${task.duration}s resultLen=${criteria.state.resultLen}`);
        return task;
      }
      if (detail.status === 0) {
        log(`${lesson.index} 详情 status=0 但未同时满足 result 非空与 wordCount>0: ` +
          `resultLen=${criteria.state.resultLen} wordCount=${detail.wordCount == null ? '缺失' : detail.wordCount}（继续等待）`);
      }
    }

    // 卡死判定：详情连续 N 次（间隔 >= 60 秒）无 result/wordCount/duration，
    // 且超过 forecastTransDoneTime + 宽限期，或超过绝对上限
    const nowMs = Date.now();
    const dState = detail ? detailResultState(detail) : null;
    if (dState && !dState.any) {
      if (!lastEmptyAt) {
        emptyStreak = 1;
        lastEmptyAt = nowMs;
      } else if (nowMs - lastEmptyAt >= STALL_CONFIRM_MIN_INTERVAL_MS) {
        emptyStreak++;
        lastEmptyAt = nowMs;
      }
    } else if (dState && dState.any) {
      emptyStreak = 0;
      lastEmptyAt = 0;
    }
    const forecastMs = parseTimeMs((detail && detail.forecastTransDoneTime) || task.forecastTransDoneTime);
    const serverNowMs = (detail && parseTimeMs(detail.serverCurrentTime)) || nowMs;
    const pastForecast = forecastMs > 0 && serverNowMs > forecastMs + args.stallGraceMs;
    const capExceeded = nowMs - stallBase >= args.stallMaxMs;
    if (dState && !dState.any && emptyStreak >= args.stallConfirm && (pastForecast || capExceeded)) {
      const overForecastMin = forecastMs > 0 ? ((serverNowMs - forecastMs) / 60000).toFixed(1) : '?';
      const capMin = ((nowMs - stallBase) / 60000).toFixed(1);
      const why = pastForecast
        ? `超过 forecastTransDoneTime 宽限 ${(args.stallGraceMs / 60000)}min（已超 ${overForecastMin}min）`
        : `超过绝对上限 ${(args.stallMaxMs / 60000)}min（起算已 ${capMin}min，forecast=${forecastMs || '缺失'}）`;
      throw new Error(
        `TASK_STALLED: taskId=${task.taskId} transId=${transId} status=${detail.status} ` +
        `详情连续 ${emptyStreak} 次无 result/wordCount/duration（间隔>=${STALL_CONFIRM_MIN_INTERVAL_MS / 1000}s），${why}`);
    }

    const detailStatus = detail ? detail.status : task.status;
    const wordCount = detail ? (Number(detail.wordCount) || 0) : (Number(task.wordCount) || 0);
    const eta = forecastMs ? Math.max(0, Math.round((forecastMs - serverNowMs) / 1000)) + 's' : '?';
    const waitedMin = ((nowMs - waitStart) / 60000).toFixed(1);
    const leftMin = Math.max(0, (deadline - nowMs) / 60000).toFixed(1);
    const capMin = ((nowMs - stallBase) / 60000).toFixed(1);
    const streakNote = dState
      ? `结果字段=${dState.any ? '有' : '无'} 连续无结果=${emptyStreak}/${args.stallConfirm}`
      : '详情未取到';
    log(`${lesson.index} 转写中: status=${detailStatus} wordCount=${wordCount} ETA=${eta} ${streakNote} ` +
      `taskId=${task.taskId}（已等待 ${waitedMin}min，剩余 ${leftMin}min，` +
      `${pastForecast ? '已过' : '未过'}forecast+宽限${args.stallGraceMs / 60000}min，` +
      `起算已 ${capMin}/${args.stallMaxMs / 60000}min）`);
  }
  const timeoutMin = Math.round(args.transcribeTimeoutMs / 60000);
  const msg = `TRANSCRIBE_TIMEOUT: 等待 ${timeoutMin} 分钟（--transcribe-timeout-min）仍未完成` +
    (task ? `；${describeTask(task)}` : '；任务列表中未找到任务');
  log(`${lesson.index} ${msg}`);
  throw new Error(msg);
}

async function ensureDocxFormat(page) {
  const pop = page.locator('.ant-popover').filter({ hasText: '原文' }).last();
  const selItem = pop.locator('.PanelBodyCompo__SelectSingle .ant-select-selection-item').first();
  if (!(await selItem.isVisible().catch(() => false))) {
    log('未找到导出格式选择控件，按默认格式导出（预期 docx）');
    return '';
  }
  const cur = ((await selItem.innerText().catch(() => '')) || '').trim();
  log(`当前导出格式: ${cur}`);
  if (/^\.?docx$/i.test(cur)) return cur;
  const selector = pop.locator('.PanelBodyCompo__SelectSingle .ant-select-selector').first();
  await selector.click({ timeout: 5000 }).catch(() => {});
  await sleep(1000);
  const opts = page.locator('.ant-select-item-option');
  const count = await opts.count().catch(() => 0);
  const texts = [];
  for (let i = 0; i < count; i++) {
    texts.push(((await opts.nth(i).innerText().catch(() => '')) || '').trim());
  }
  log(`格式选项: ${texts.join(' | ') || '(none)'}`);
  const idx = texts.findIndex((t) => /^\.?docx$/i.test(t));
  if (idx >= 0) {
    await opts.nth(idx).click({ timeout: 5000 }).catch(() => {});
    await sleep(800);
    const now = ((await selItem.innerText().catch(() => '')) || '').trim();
    log(`已选择导出格式: ${now}`);
    return now;
  }
  log('未找到 docx 选项，沿用当前格式（导出文件统一按 .docx 保存）');
  await page.keyboard.press('Escape').catch(() => {});
  return cur;
}

async function exportOriginal(page, lesson, runtime, args) {
  log(`${lesson.index} 开始导出原文，url=${page.url()}`);
  await assertNotBlocked(page);

  const exportTrigger = page.locator('[data-e2e-test-id="trans_download_div"]').first();
  if (!(await exportTrigger.isVisible().catch(() => false))) {
    throw new Error('EXPORT_TRIGGER_NOT_FOUND');
  }
  await safeClick(exportTrigger, '导出按钮', 8000);
  await sleep(1800);
  await assertNotBlocked(page);

  const pop = page.locator('.ant-popover').filter({ hasText: '原文' }).last();
  const panelText = ((await pop.innerText().catch(() => '')) || '').replace(/\s+/g, ' ').slice(0, 220);
  log(`${lesson.index} 导出面板: ${panelText}`);

  // 只导出原文：原文复选框默认勾选，未勾选时点一下
  const origWrap = pop.locator('label.ant-checkbox-wrapper').filter({ hasText: '原文' }).first();
  if (await origWrap.count()) {
    const cb = origWrap.locator('input[type="checkbox"]').first();
    const checked = await cb.isChecked().catch(() => null);
    log(`${lesson.index} 原文复选框 checked=${checked}`);
    if (checked === false) await origWrap.click({ timeout: 5000 }).catch(() => {});
  } else {
    const cb = pop.getByRole('checkbox', { name: /原文/ }).first();
    const checked = await cb.isChecked().catch(() => null);
    log(`${lesson.index} 原文 role=checkbox checked=${checked}`);
    if (checked === false) await cb.click({ timeout: 5000 }).catch(() => {});
  }

  const chosen = await ensureDocxFormat(page);

  const dlBtn = page.getByRole('button', { name: '导出到本地' }).first();
  await dlBtn.waitFor({ state: 'visible', timeout: 15000 });
  const [download] = await Promise.all([
    page.waitForEvent('download', { timeout: 180000 }),
    dtClick(dlBtn),
  ]);
  const suggested = download.suggestedFilename();
  const finalPath = path.join(runtime.outDir, `${lesson.stem}.docx`);
  fs.mkdirSync(runtime.outDir, { recursive: true });
  await download.saveAs(finalPath);
  const bytes = fs.statSync(finalPath).size;
  log(`${lesson.index} 下载完成: suggested=${suggested} -> ${finalPath} ` +
    `(${bytes} bytes, format=${chosen || 'default'})`);
  return { filePath: finalPath, ext: '.docx', chosen, bytes };
}

async function dtClick(locator) {
  const text = ((await locator.innerText({ timeout: 3000 }).catch(() => '')) || '').trim();
  if (FORBIDDEN_CLICK.test(text)) {
    throw new Error(`GUARD_FORBIDDEN_CLICK: 导出到本地 "${text.slice(0, 30)}"`);
  }
  await locator.click({ timeout: 10000 });
}

async function waitAndExport(page, lesson, state, args, runtime) {
  const task = await waitTranscribeDone(page, lesson, state, args, runtime);
  const cur = state.tasks[lesson.index] || {};
  state.tasks[lesson.index] = {
    ...cur,
    status: 'exporting',
    taskId: task.taskId,
    transId: task.transId,
    taskUrl: taskDetailUrl(task),
    wordCount: task.wordCount,
    apiDurationSec: task.duration,
    updatedAt: new Date().toISOString(),
  };
  saveState(state, runtime.stateFile);

  await page.goto(taskDetailUrl(task), { waitUntil: 'domcontentloaded', timeout: 60000 });
  await sleep(4000);
  await assertNotBlocked(page);
  const detailTitle = await page.title().catch(() => '');
  log(`${lesson.index} 详情页已打开: title=${detailTitle}`);

  const out = await exportOriginal(page, lesson, runtime, args);
  if (!out.bytes) throw new Error('EXPORT_EMPTY_FILE: 导出文件为空');
  // docx 是 zip 容器，文件头应为 PK
  let head = '';
  try {
    const fd = fs.openSync(out.filePath, 'r');
    try {
      const buf = Buffer.alloc(2);
      fs.readSync(fd, buf, 0, 2, 0);
      head = buf.toString('latin1');
    } finally {
      fs.closeSync(fd);
    }
  } catch {}
  if (head !== 'PK') {
    throw new Error('EXPORT_NOT_DOCX: 导出文件不是有效的 docx（可能是格式选择未生效）');
  }

  state.tasks[lesson.index] = {
    ...state.tasks[lesson.index],
    status: 'done',
    error: '',
    exportedFile: out.filePath,
    exportFormat: 'docx',
    chars: undefined,
    bytes: out.bytes,
    completedAt: new Date().toISOString(),
    updatedAt: new Date().toISOString(),
  };
  saveState(state, runtime.stateFile);
  return { ok: true, filePath: out.filePath, bytes: out.bytes };
}

// ---------------------------------------------------------------------------
// dry-run 检查
// ---------------------------------------------------------------------------

async function dryRunDetailCheck(page, lesson, args, existing, cur) {
  if (!existing) {
    log(`${lesson.index} [dry-run] 详情接口验证: 无已有任务（完成判定以 getTransResult 为准）`);
    return;
  }
  const transId = existing.transId || (cur && cur.transId) || '';
  if (!transId) {
    log(`${lesson.index} [dry-run] 详情接口验证: 任务缺少 transId，无法确认`);
    return;
  }
  try {
    const detail = await fetchTransResult(page, transId, { retries: 2 });
    const criteria = describeCompletionCriteria(detail);
    log(`${lesson.index} [dry-run] 详情接口验证(getTransResult): ${criteria.text} transId=${transId}`);
    if (!criteria.ok) {
      const forecastMs = parseTimeMs(detail.forecastTransDoneTime);
      const serverNowMs = parseTimeMs(detail.serverCurrentTime) || Date.now();
      const overMin = forecastMs ? ((serverNowMs - forecastMs) / 60000).toFixed(1) : '?';
      log(`${lesson.index} [dry-run] 卡死判据: forecast=${forecastMs || '缺失'} 超出=${overMin}min ` +
        `宽限=${args.stallGraceMs / 60000}min 详情结果字段=${criteria.state.any ? '有' : '无'}`);
    }
  } catch (e) {
    log(`${lesson.index} [dry-run] 详情接口验证失败: ${String(e.message).slice(0, 160)}`);
  }
}

// ---------------------------------------------------------------------------
// 单讲处理
// ---------------------------------------------------------------------------

async function processLesson(page, lesson, state, args, runtime) {
  let stallRetries = 0;
  while (true) {
    const cur = state.tasks[lesson.index] || {};
    const ignoreSet = new Set(state.ignoreTaskIds || []);
    let tasks = [];
    try {
      tasks = await fetchTransList(page);
    } catch (e) {
      log(`${lesson.index} 任务列表拉取失败: ${String(e.message).slice(0, 160)}，按无已有任务处理`);
    }
    const existing = pickReusableTask(tasks, lesson, ignoreSet);

    // 提交前额度检查（仅在没有可复用任务时需要真正上传）
    if (!existing) {
      const quota = await openQuota(page);
      state.quota = { ...quota, checkedAt: new Date().toISOString() };
      saveState(state, runtime.stateFile);
      log(`${lesson.index} 提交前剩余额度: ${quota.raw || '未读取'} ` +
        `(${quota.remainingMinutes == null ? '?' : quota.remainingMinutes.toFixed(1) + 'min'})`);
      if (quota.remainingMinutes == null) {
        log(`${lesson.index} QUOTA_UNKNOWN: 无法读取剩余转写时长，继续提交（依赖「转写时长已用完」文案检测兜底）`);
      } else if (lesson.durationMin != null && quota.remainingMinutes < lesson.durationMin) {
        log(`${lesson.index} QUOTA_INSUFFICIENT: 剩余 ${quota.remainingMinutes.toFixed(1)}min ` +
          `< 本讲 ${lesson.durationMin.toFixed(1)}min，停止提交`);
        state.tasks[lesson.index] = {
          ...cur,
          status: 'blocked_quota',
          error: 'QUOTA_INSUFFICIENT',
          updatedAt: new Date().toISOString(),
        };
        saveState(state, runtime.stateFile);
        const err = new Error('QUOTA_INSUFFICIENT: 剩余转写时长不足本讲');
        err.stopQueue = true;
        throw err;
      }
    } else {
      log(`${lesson.index} 复用已有任务，无需消耗额度: taskId=${existing.taskId} ` +
        `status=${existing.status} transId=${existing.transId || ''}`);
    }

    // 提交前再确认一次登录态
    const login = await checkLoginOnce(page);
    if (!login.loggedIn) {
      const ok = await ensureLoggedInWithBell(page, args.waitLoginMs);
      if (!ok) {
        const err = new Error('LOGIN_TIMEOUT: 等待人工扫码登录超时');
        err.stopQueue = true;
        throw err;
      }
      await page.goto(HOME_URL, { waitUntil: 'domcontentloaded', timeout: 60000 });
      await sleep(3000);
    }

    let taskInfo;
    try {
      if (existing) {
        taskInfo = {
          taskId: existing.taskId,
          transId: existing.transId || cur.transId || '',
          status: existing.status,
          url: existing.transId ? taskDetailUrl(existing) : cur.taskUrl || '',
        };
      } else {
        taskInfo = await uploadLesson(page, lesson, state, args, runtime);
      }
      const sameTaskReuse = existing && cur.taskId === taskInfo.taskId && cur.submittedAt;
      state.tasks[lesson.index] = {
        ...state.tasks[lesson.index],
        index: lesson.index,
        fileName: lesson.fileName,
        title: lesson.title,
        durationMin: lesson.durationMin,
        status: 'submitted',
        error: '',
        taskId: taskInfo.taskId,
        transId: taskInfo.transId || '',
        taskUrl: taskInfo.url || '',
        submittedAt: sameTaskReuse ? cur.submittedAt : new Date().toISOString(),
        updatedAt: new Date().toISOString(),
      };
      saveState(state, runtime.stateFile);
    } catch (e) {
      log(`${lesson.index} 上传/提交失败: ${e.message}`);
      state.tasks[lesson.index] = {
        ...cur,
        status: 'upload_failed',
        error: String(e.message || e).slice(0, 300),
        updatedAt: new Date().toISOString(),
      };
      saveState(state, runtime.stateFile);
      throw e;
    }

    try {
      const result = await waitAndExport(page, lesson, state, args, runtime);
      if (result.ok) log(`${lesson.index} 完成 ✓`);
      return;
    } catch (e) {
      const msg = (e && e.message) || String(e);
      if (!msg.startsWith('TASK_STALLED:')) throw e;
      const match = msg.match(/taskId=([^\s]+)/);
      const stalledId = (match && match[1]) || taskInfo.taskId;
      if (stalledId && !state.ignoreTaskIds.includes(stalledId)) {
        state.ignoreTaskIds.push(stalledId);
      }
      state.tasks[lesson.index] = {
        ...state.tasks[lesson.index],
        status: 'stalled',
        error: msg.slice(0, 300),
        lastStalledTaskId: stalledId,
        stalledAt: new Date().toISOString(),
        taskId: '',
        transId: '',
        taskUrl: '',
        updatedAt: new Date().toISOString(),
      };
      saveState(state, runtime.stateFile);
      if (stallRetries < MAX_STALL_RETRIES) {
        stallRetries++;
        log(`${lesson.index} 服务端任务卡死，已记入 state.ignoreTaskIds 忽略 ${stalledId}，` +
          `重新上传（重试 ${stallRetries}/${MAX_STALL_RETRIES}）`);
        await sleep(5000);
        continue;
      }
      log(`${lesson.index} 重新上传后任务仍卡死，停止并报告: ${msg.slice(0, 240)}`);
      const err = new Error(msg);
      err.stopQueue = true;
      throw err;
    }
  }
}

// ---------------------------------------------------------------------------
// 主入口
// ---------------------------------------------------------------------------

function formatQueueSummary(queue, state) {
  return queue.map((lesson) => {
    const t = state.tasks[lesson.index] || {};
    return `${lesson.index}:${t.status || 'pending'}`;
  }).join(', ');
}

async function run(args, runtime) {
  const state = loadState(runtime.stateFile);
  const queue = listAudioFiles(runtime, args);
  if (!queue.length) {
    log('队列为空（检查输入目录、--only 与 --limit）');
    return 0;
  }
  log(`课程：${runtime.courseLabel}；输入目录：${runtime.inDir}`);
  log(`输出目录：${runtime.outDir}`);
  log(`状态文件：${runtime.stateFile}`);
  log('队列: ' + queue.map((q) => {
    const status = (state.tasks[q.index] || {}).status;
    const duration = q.durationMin != null ? q.durationMin.toFixed(1) + 'min' : '时长未知';
    return `${q.index} ${q.title} (${duration}, ${q.sizeMB != null ? q.sizeMB + 'MB' : '大小未知'}` +
      `${status === 'done' ? ', done' : ''})`;
  }).join(' | '));

  const playwright = loadPlaywright();
  requireChrome();
  const { context, page } = await launchBrowser(playwright, runtime.profileDir);

  let exitCode = 0;
  let stopQueue = false;
  let completedCount = 0;
  let failedCount = 0;
  let skippedCount = 0;

  try {
    if (args.dryRun) {
      // dry-run 不触发登录等待：能读到现有登录态就查额度与已有任务，读不到就只输出队列规划
      await page.goto(HOME_URL, { waitUntil: 'domcontentloaded', timeout: 60000 }).catch(() => {});
      await sleep(3000);
      const st = await checkLoginOnce(page);
      if (!st.loggedIn) {
        log(`dry-run: 当前未登录（${st.reason}），跳过额度与已有任务查询，仅输出队列规划`);
        return 0;
      }
    } else {
      const loggedIn = await ensureLoggedInWithBell(page, args.waitLoginMs);
      if (!loggedIn) {
        log('LOGIN_TIMEOUT: 超过等待时间仍未登录，退出。');
        return 2;
      }
      log('登录态正常（持久化 profile 生效）');
      await page.goto(HOME_URL, { waitUntil: 'domcontentloaded', timeout: 60000 });
      await sleep(3000);
    }
    await assertNotBlocked(page);
    const quotaInfo = await openQuota(page);
    log('剩余转写时长: ' + JSON.stringify(quotaInfo));
    let remainingQuota = quotaInfo.remainingMinutes;
    if (!args.dryRun) {
      state.quota = { ...quotaInfo, checkedAt: new Date().toISOString() };
      saveState(state, runtime.stateFile);
    }

    let submittedHours = 0;

    for (const lesson of queue) {
      if (stopQueue) break;

      const cur0 = state.tasks[lesson.index] || {};
      const curFile = cur0.exportedFile && fs.existsSync(cur0.exportedFile) &&
        fs.statSync(cur0.exportedFile).size > 0 ? cur0.exportedFile : null;
      const curDone = cur0.status === 'done' && !!curFile;

      if (curDone && !args.force) {
        if (args.dryRun) {
          let dryTasks = [];
          try {
            dryTasks = await fetchTransList(page);
          } catch (e) {
            log(`${lesson.index} [dry-run] 任务列表拉取失败: ${String(e.message).slice(0, 160)}`);
          }
          const existing = pickReusableTask(dryTasks, lesson, new Set(state.ignoreTaskIds || [])) ||
            (cur0.taskId ? dryTasks.find((t) => t.taskId === cur0.taskId) : null) ||
            (cur0.taskId ? { taskId: cur0.taskId, transId: cur0.transId || '', status: '?' } : null);
          log(`${lesson.index} [dry-run] 续跑判定: 导出文件存在 ${curFile}` +
            (existing ? ` | 已有任务 taskId=${existing.taskId} status=${existing.status} transId=${existing.transId || ''}` : ''));
          await dryRunDetailCheck(page, lesson, args, existing, cur0);
        }
        log(`${lesson.index} 已完成，跳过（断点续跑）: ${curFile}`);
        completedCount++;
        skippedCount++;
        continue;
      }

      if (args.maxHours != null && lesson.durationMin != null &&
        submittedHours + lesson.durationMin / 60 > args.maxHours + 1e-6) {
        log(`${lesson.index} 超出 --max-hours=${args.maxHours}（已提交 ${submittedHours.toFixed(2)}h），停止排队`);
        break;
      }

      if (args.dryRun) {
        let tasks = [];
        try {
          tasks = await fetchTransList(page);
        } catch (e) {
          log(`${lesson.index} [dry-run] 任务列表拉取失败: ${String(e.message).slice(0, 160)}`);
        }
        const existing = pickReusableTask(tasks, lesson, new Set(state.ignoreTaskIds || []));
        const durationText = lesson.durationMin != null ? lesson.durationMin.toFixed(1) + 'min' : '时长未知';
        log(`${lesson.index} [dry-run] ${lesson.title} | ${durationText} | ` +
          `剩余额度=${remainingQuota == null ? '?' : remainingQuota.toFixed(1) + 'min'}` +
          (existing ? ` | 已有任务 taskId=${existing.taskId} status=${existing.status} transId=${existing.transId || ''}`
            : ' | 无已有任务'));
        await dryRunDetailCheck(page, lesson, args, existing, cur0);
        if (remainingQuota != null && !existing && lesson.durationMin != null) {
          if (remainingQuota < lesson.durationMin) {
            log(`${lesson.index} [dry-run] 警告: 剩余额度不足本讲时长`);
          } else {
            remainingQuota -= lesson.durationMin;
          }
        }
        skippedCount++;
        continue;
      }

      if (lesson.durationMin == null) {
        log(`${lesson.index} 时长估算失败，额度比较与 --max-hours 统计将跳过本讲`);
      }

      const lessonStart = Date.now();
      try {
        await processLesson(page, lesson, state, args, runtime);
        completedCount++;
        if (lesson.durationMin != null) submittedHours += lesson.durationMin / 60;
        log(`${lesson.index} 完成耗时 ${((Date.now() - lessonStart) / 1000).toFixed(1)}s`);
      } catch (e) {
        const msg = (e && e.message) || String(e);
        const stopping = Boolean(e.stopQueue) ||
          /^QUOTA_|^PAID_POPUP|QUOTA_EXHAUSTED|^GUARD_FORBIDDEN|^TASK_STALLED|^LOGIN_|^PAGE_CLOSED/.test(msg);
        if (/^GUARD_FORBIDDEN|^PAID_POPUP|QUOTA_EXHAUSTED/.test(msg)) {
          state.tasks[lesson.index] = {
            ...(state.tasks[lesson.index] || cur0),
            status: 'blocked',
            error: msg.slice(0, 300),
            updatedAt: new Date().toISOString(),
          };
        } else if (!state.tasks[lesson.index] || state.tasks[lesson.index].status !== 'blocked_quota') {
          state.tasks[lesson.index] = {
            ...(state.tasks[lesson.index] || cur0),
            status: 'failed',
            error: msg.slice(0, 300),
            updatedAt: new Date().toISOString(),
          };
        }
        saveState(state, runtime.stateFile);
        log(`${lesson.index} 失败: ${msg.slice(0, 300)}（耗时 ${((Date.now() - lessonStart) / 1000).toFixed(1)}s）`);
        failedCount++;
        exitCode = 2;
        if (stopping) {
          log(`${lesson.index} 触发停止条件，后续队列不再提交`);
          stopQueue = true;
        }
      }
    }

    log(`汇总：完成=${completedCount} 失败=${failedCount} 跳过=${skippedCount} 输出目录=${runtime.outDir}`);
    log('状态汇总: ' + formatQueueSummary(queue, state));
    return exitCode;
  } finally {
    if (!args.dryRun) {
      try { saveState(state, runtime.stateFile); } catch {}
    }
    if (!args.keepOpen) {
      await context.close().catch(() => {});
    } else {
      log('--keep-open: 浏览器保持打开');
    }
  }
}

async function main() {
  let args;
  try {
    args = parseArgs(process.argv.slice(2));
  } catch (e) {
    if (e instanceof ArgError) {
      console.error(`参数错误：${e.message}`);
      printHelp();
      process.exitCode = 1;
      return;
    }
    throw e;
  }

  let runtime = null;
  try {
    const projectRoot = resolveProjectRoot(args.projectRoot);
    runtime = resolveRuntime(args, projectRoot);
    // 先校验输入目录，避免启动浏览器后才发现路径错误
    if (!fs.existsSync(runtime.inDir) || !fs.statSync(runtime.inDir).isDirectory()) {
      throw new ArgError(`输入目录不存在：${runtime.inDir}`);
    }
    initLogging(runtime, args);
    const code = await run(args, runtime);
    process.exitCode = code;
  } catch (e) {
    if (e instanceof ArgError) {
      console.error(`参数错误：${e.message}`);
      process.exitCode = 1;
    } else if (e instanceof DepError) {
      console.error(`缺少依赖：${e.message}`);
      process.exitCode = 3;
    } else {
      log('FATAL: ' + ((e && e.stack) || e));
      process.exitCode = 2;
    }
  } finally {
    closeLogging();
  }
}

if (require.main === module) {
  main();
}

module.exports = {
  parseArgs,
  estimateMp3DurationSec,
  findFfprobe,
  estimateDurationWithFfprobe,
  listAudioFiles,
  resolveProjectRoot,
  resolveRuntime,
  isDetailComplete,
  detailResultState,
  matchLessonTasks,
  pickReusableTask,
};
