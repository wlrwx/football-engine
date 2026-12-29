// football-engine NJStats 值守前置钩子（Cindy pre_run_hook_command）
// 协议：
//   - 确定性执行 scripts/njstats_duty.py（自带 ~/.football-engine/duty.lock 并发锁）
//   - 常态（退出码 0 且无新增未告警红线）输出 CINDY_PRECHECK_OK 并 exit 2 → 零模型 token 跳过
//   - 仅在脚本异常退出、需要人工扫码登录（12h 节流）、或出现新运维红线时 exit 0 唤醒 neohorse-1.5-flash-preview
import { spawnSync } from "node:child_process";
import fs from "node:fs";
import os from "node:os";
import path from "node:path";

const REPO_DIR = "/Users/dykily/football-engine";
const PYTHON = path.join(REPO_DIR, ".venv", "bin", "python3");
const DUTY_SCRIPT = path.join(REPO_DIR, "scripts", "njstats_duty.py");
const FE_HOME = path.join(os.homedir(), ".football-engine");
const DIGEST_PATH = path.join(FE_HOME, "ops_digest.json");
const ALERT_STATE_PATH = path.join(FE_HOME, "cindy_duty_alert_state.json");
const REPEAT_COOLDOWN_MS = 12 * 3600 * 1000;
const DUTY_TIMEOUT_MS = 155 * 1000; // 宿主 pre_run_hook_timeout_ms=180000，留足余量

function readJsonSafe(filePath, fallback) {
  try {
    return JSON.parse(fs.readFileSync(filePath, "utf8"));
  } catch {
    return fallback;
  }
}

function writeJsonSafe(filePath, obj) {
  try {
    fs.mkdirSync(path.dirname(filePath), { recursive: true });
    fs.writeFileSync(filePath, JSON.stringify(obj, null, 2), "utf8");
  } catch (err) {
    console.error("[duty-hook] failed to write alert state:", err.message);
  }
}

function skipIdle(reason) {
  console.error("[duty-hook] skip llm:", reason);
  console.log("CINDY_PRECHECK_OK");
  process.exit(2);
}

const startedAt = Date.now();
const res = spawnSync(PYTHON, [DUTY_SCRIPT], {
  cwd: REPO_DIR,
  encoding: "utf8",
  timeout: DUTY_TIMEOUT_MS,
  env: { ...process.env, PYTHONIOENCODING: "utf-8" },
});

const rc = res.status;
const errMsg = res.error ? String(res.error.message || res.error) : "";
const tail = `${res.stdout || ""}\n${res.stderr || ""}`
  .trim()
  .split(/\r?\n/)
  .filter(Boolean)
  .slice(-12)
  .join("\n");

const prevState = readJsonSafe(ALERT_STATE_PATH, { notified: {}, last_rc20_at: 0 });
const notified = prevState.notified && typeof prevState.notified === "object" ? prevState.notified : {};
const now = Date.now();

if (res.error || rc === null) {
  console.log(`[duty-hook] njstats_duty.py 异常/超时 (${errMsg || "signal"})`);
  if (tail) console.log(tail);
  process.exit(0);
}

if (rc === 20) {
  const lastRc20 = Number(prevState.last_rc20_at || 0);
  if (now - lastRc20 < REPEAT_COOLDOWN_MS) {
    skipIdle("rc=20 auth_dead already alerted within 12h");
  }
  prevState.last_rc20_at = now;
  writeJsonSafe(ALERT_STATE_PATH, prevState);
  console.log("[duty-hook] NJStats 会话失效 (rc=20)，需要用户重新登录 ./fe-agent seed");
  if (tail) console.log(tail);
  process.exit(0);
}

if (rc !== 0) {
  console.log(`[duty-hook] njstats_duty.py 退出码 ${rc}`);
  if (tail) console.log(tail);
  process.exit(0);
}

// rc === 0: 清理已恢复的红线记录，仅对新增或超冷却期的红线唤醒模型
const digest = readJsonSafe(DIGEST_PATH, {});
const flags = Array.isArray(digest.red_flags) ? digest.red_flags : [];
const activeCodes = new Set(flags.map((f) => String(f.code || "")).filter(Boolean));
const nextNotified = {};
for (const [code, ts] of Object.entries(notified)) {
  if (activeCodes.has(code)) nextNotified[code] = ts;
}

const newFlags = [];
for (const f of flags) {
  const code = String(f.code || "");
  if (!code) continue;
  const lastTs = Number(nextNotified[code] || 0);
  if (now - lastTs >= REPEAT_COOLDOWN_MS) {
    newFlags.push(f);
    nextNotified[code] = now;
  }
}

writeJsonSafe(ALERT_STATE_PATH, { notified: nextNotified, last_rc20_at: 0, last_ok_at: now });

if (newFlags.length > 0) {
  console.log(`[duty-hook] 检测到 ${newFlags.length} 条新增/超期运维红线（耗时 ${Date.now() - startedAt}ms）：`);
  for (const f of newFlags) {
    console.log(`- ${f.code}: ${f.detail || ""} -> ${f.action || ""}`);
  }
  process.exit(0);
}

skipIdle(`rc=0 flags=${flags.length} (no new alerts)`);
