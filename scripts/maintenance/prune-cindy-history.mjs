#!/usr/bin/env node
// 维护脚本：按保留期清理 Cindy 自动化运行历史 / 自动化会话 / 应用日志。
//   记录 schedule_runs      保留 7 天
//   会话 [Schedule] 任务     保留 3 天
//   日志 logs/ 日轮转文件    保留 3 天
// 用法：node prune-cindy-history.mjs [--dry-run]
// 退出码：0 正常（含无事可做）/ 1 失败（调用方应告警）
import { spawnSync } from "node:child_process";
import fs from "node:fs";
import os from "node:os";
import path from "node:path";

const DAY_MS = 86400000;
// 保留期（天）。默认：记录 7 天 / 会话 3 天 / 日志 3 天；可用环境变量覆盖，便于演练或临时调整。
const num = (k, d) => {
  const v = Number(process.env[k]);
  return Number.isFinite(v) && v >= 0 ? v : d;
};
const RUN_KEEP_DAYS = num("PRUNE_RUN_KEEP_DAYS", 7);
const SESSION_KEEP_DAYS = num("PRUNE_SESSION_KEEP_DAYS", 3);
const LOG_KEEP_DAYS = num("PRUNE_LOG_KEEP_DAYS", 3);
const BACKUP_KEEP = num("PRUNE_BACKUP_KEEP", 2);
const MAX_ROWS_PER_RUN = num("PRUNE_MAX_ROWS", 5000); // 护栏：单轮删超此量直接放弃，疑似参数错了

const DRY = process.argv.includes("--dry-run");
// --protocol：按 cindy-script/1 往 stdout 发一帧 complete（自动化脚本模式要求），
// 其余情况保持普通 CLI 行为，调试输出始终走 stderr。
const PROTOCOL = process.argv.includes("--protocol");
// 测试用：--db <路径> 指向副本、--skip-logs 不碰真日志目录
const argv = process.argv.slice(2);
const flagVal = (k) => {
  const i = argv.indexOf(k);
  return i >= 0 ? argv[i + 1] : null;
};
const DB_OVERRIDE = flagVal("--db");
const SKIP_LOGS = argv.includes("--skip-logs");
const now = Date.now();
const appSupport = path.join(os.homedir(), "Library", "Application Support", "Cindy");
const backupDir = path.join(os.homedir(), ".football-engine", "cindy-db-backup");
const reportPath = path.join(os.homedir(), ".football-engine", "cindy_history_prune_report.json");

const log = (m) => process.stderr.write(`[prune] ${m}\n`);

let finished = false;
function finish(code, summary) {
  if (finished) process.exit(code);
  finished = true;
  if (PROTOCOL) {
    process.stdout.write(`${JSON.stringify({
      protocol: "cindy-script/1",
      type: "complete",
      ok: code === 0,
      summary,
      data: { runDays: RUN_KEEP_DAYS, sessionDays: SESSION_KEEP_DAYS, logDays: LOG_KEEP_DAYS, dryRun: DRY },
    })}\n`);
  }
  process.exit(code);
}

function sql(db, script) {
  const r = spawnSync("/usr/bin/sqlite3", ["-cmd", ".timeout 8000", db, script], {
    encoding: "utf8",
    timeout: 120000,
  });
  if (r.status !== 0) throw new Error(`sqlite3 failed: ${(r.stderr || r.stdout || "").trim().slice(0, 400)}`);
  return r.stdout.trim();
}

// 1) 定位本机正在使用的库（排除 .bak 快照）
const discovered = DB_OVERRIDE
  ? null
  : fs
      .readdirSync(appSupport)
      .filter((f) => /^cindy-.*\.db$/.test(f))
      .map((f) => ({ f, m: fs.statSync(path.join(appSupport, f)).mtimeMs }))
      .sort((a, b) => b.m - a.m)[0];
if (!DB_OVERRIDE && !discovered) {
  log("找不到 cindy-*.db，放弃");
  finish(1, "找不到 Cindy 本地数据库，未做任何清理");
}
const dbPath = DB_OVERRIDE || path.join(appSupport, discovered.f);
log(`db = ${dbPath}`);
if (sql(dbPath, "pragma integrity_check;") !== "ok") {
  log("integrity_check 不为 ok，放弃（不做任何写入）");
  finish(1, "数据库 integrity_check 未通过，已放弃清理");
}

const runCutoff = now - RUN_KEEP_DAYS * DAY_MS;
const sessionCutoff = now - SESSION_KEEP_DAYS * DAY_MS;

// 2) 统计将要删除的量
const counts = {};
counts.runs = Number(sql(dbPath, `select count(*) from schedule_runs where fired_at < ${runCutoff} and status <> 'running';`));
counts.sessions = Number(sql(
  dbPath,
  `select count(*) from sessions
    where source = 'scheduler' and created_at < ${sessionCutoff}
      and id not in (select coalesce(target_session_id,'') from schedules)
      and id not in (select coalesce(session_id,'') from schedule_runs where status = 'running');`,
));
const overLimit = counts.runs > MAX_ROWS_PER_RUN || counts.sessions > MAX_ROWS_PER_RUN;
log(`计划清理：记录 ${counts.runs} 条（>${RUN_KEEP_DAYS} 天）、会话 ${counts.sessions} 个（>${SESSION_KEEP_DAYS} 天）`);
if (overLimit) {
  log(`超过单轮护栏 ${MAX_ROWS_PER_RUN}，放弃本轮`);
  finish(1, `本轮待清理量（记录 ${counts.runs} / 会话 ${counts.sessions}）超过护栏，已放弃`);
}

const summary = { at: new Date(now).toISOString(), dryRun: DRY, db: dbPath, ...counts, steps: [] };
if (counts.runs === 0 && counts.sessions === 0) {
  summary.steps.push("nothing to purge");
  log("没有到期的记录/会话，直接结束");
  fs.writeFileSync(reportPath, JSON.stringify(summary, null, 1));
  finish(0, `无需清理：运行记录保留 ${RUN_KEEP_DAYS} 天、会话保留 ${SESSION_KEEP_DAYS} 天，本轮没有到期条目`);
}

if (DRY) {
  summary.steps.push("dry-run: no write");
  fs.writeFileSync(reportPath, JSON.stringify(summary, null, 1));
  log("dry-run 完成，未写入");
  finish(0, `dry-run：将清理记录 ${counts.runs} 条 / 会话 ${counts.sessions} 个（未写入）`);
}

// 3) 先备份，再动手
fs.mkdirSync(backupDir, { recursive: true });
const stamp = new Date(now).toISOString().replace(/[-:]/g, "").replace(/\..+/, "");
const backupPath = path.join(backupDir, `prune-${stamp}.sqlite`);
sql(dbPath, `.backup '${backupPath}'`);
if (sql(`file:${backupPath}?immutable=1`, "pragma integrity_check;") !== "ok") {
  log("备份校验失败，放弃清理");
  finish(1, "备份校验失败，已放弃清理");
}
for (const old of fs.readdirSync(backupDir).filter((f) => /^prune-.*\.sqlite$/.test(f)).sort().slice(0, -BACKUP_KEEP)) {
  fs.rmSync(path.join(backupDir, old), { force: true });
  summary.steps.push(`removed old backup ${old}`);
}
log(`备份 ok：${backupPath}`);

// 4) 删除（开外键，让 messages / session_pr_refs 正常级联）
sql(
  dbPath,
  `PRAGMA foreign_keys=ON;
   BEGIN IMMEDIATE;
   DELETE FROM schedule_runs WHERE fired_at < ${runCutoff} AND status <> 'running';
   DELETE FROM sessions
     WHERE source = 'scheduler' AND created_at < ${sessionCutoff}
       AND id NOT IN (SELECT coalesce(target_session_id,'') FROM schedules)
       AND id NOT IN (SELECT coalesce(session_id,'') FROM schedule_runs WHERE status = 'running');
   COMMIT;`,
);
summary.steps.push("deleted runs + scheduler sessions");

// 5) 兜底：清掉任何残留的悬挂行（旧 sqlite 连接可能没开外键）
const dangling = sql(
  dbPath,
  `PRAGMA foreign_keys=ON;
   BEGIN IMMEDIATE;
   DELETE FROM messages WHERE session_id NOT IN (SELECT id FROM sessions);
   DELETE FROM session_pr_refs WHERE session_id NOT IN (SELECT id FROM sessions);
   DELETE FROM schedule_session_latest_runs WHERE session_id NOT IN (SELECT id FROM sessions);
   UPDATE schedule_runs SET session_id = NULL WHERE session_id IS NOT NULL AND session_id NOT IN (SELECT id FROM sessions);
   COMMIT;
   SELECT 'fk=' || count(*) FROM pragma_foreign_key_check();`,
);
const fk = Number(String(dangling).split("=")[1]);
summary.steps.push(`dangling sweep, foreign_key_check=${fk}`);
if (fk !== 0) {
  log(`仍有 ${fk} 条外键悬挂（未阻断，需人工看一眼）`);
}

// 6) 日志：日轮转文件与已删会话的转录目录
const logDir = path.join(appSupport, "logs");
const logCutoff = now - LOG_KEEP_DAYS * DAY_MS;
let removedFiles = 0;
let removedDirs = 0;
if (SKIP_LOGS || !fs.existsSync(logDir)) {
  summary.steps.push("logs skipped");
} else {
for (const f of fs.readdirSync(logDir)) {
  if (!/^(agent|main)-\d{4}-\d{2}-\d{2}\.(ndjson|log)$/.test(f)) continue;
  const p = path.join(logDir, f);
  if (fs.statSync(p).isFile() && fs.statSync(p).mtimeMs < logCutoff) {
    fs.rmSync(p, { force: true });
    removedFiles += 1;
  }
}
let danglingIds = null;
const liveIds = null;
void danglingIds;
void liveIds;
const liveSet = new Set(sql(dbPath, "select id from sessions;").split("\n").filter(Boolean));
const sessDir = path.join(logDir, "sessions");
if (fs.existsSync(sessDir)) {
  for (const d of fs.readdirSync(sessDir)) {
    const p = path.join(sessDir, d);
    if (!/^[0-9a-f-]{36}$/.test(d) || !fs.statSync(p).isDirectory()) continue;
    if (liveSet.has(d)) continue;
    const newest = Math.max(...fs.readdirSync(p).map((x) => fs.statSync(path.join(p, x)).mtimeMs), 0);
    if (newest < logCutoff) {
      fs.rmSync(p, { recursive: true, force: true });
      removedDirs += 1;
    }
  }
}
}
summary.steps.push(`logs: ${removedFiles} files + ${removedDirs} session dirs removed`);

const left = sql(
  dbPath,
  `select 'runs=' || count(*) from schedule_runs;
   select 'schedSessions=' || count(*) from sessions where source='scheduler';`,
);
summary.left = left.replace(/\n/g, " ");
log(summary.left);
fs.writeFileSync(reportPath, JSON.stringify(summary, null, 1));
log("完成");
const outMsg = `已清理：运行记录 ${counts.runs} 条、自动化会话 ${counts.sessions} 个（连带消息与转录），日志文件 ${removedFiles} 个 + 转录目录 ${removedDirs} 个；${summary.left}；备份 ${path.basename(backupPath)}`;
finish(fk === 0 ? 0 : 1, outMsg);
