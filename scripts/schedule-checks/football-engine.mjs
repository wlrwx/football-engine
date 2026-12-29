// football-engine 自动化前置闸门：只有「真的还有活干」才放行本轮
// 协议：exit 0 放行 / exit 2 跳过本轮 / 其它 = 阻止本轮
// 判定：候选工单若已有同题交付（引用它的未合并 PR、评论里贴过的 PR、已合并 PR）即视为已覆盖；
//       交付对应 PR 检查仍为红、或被打回关闭（closed 未合并）-> 仍有活干，放行。
import { spawnSync } from "node:child_process";

const GH = "/Users/dykily/.local/bin/gh-agent";
const ISSUE_REPO = "dykily/football-engine";
const PR_REPO = "wlrwx/football-engine";
const MIN_ISSUE_NUMBER = 41;
const MODE = "scout"; // ci -> [自动派单]/[PR 修复]；scout -> [每日探索]
const PREFIXES = MODE === "ci" ? ["[自动派单]", "[PR 修复]"] : ["[每日探索]"];
const BUDGET_MS = 30000; // 宿主 preRunHook 超时 40s，这里留出余量
const startedAt = Date.now();

const sleep = (ms) => {
  const end = Date.now() + ms;
  while (Date.now() < end) { /* 忙等：脚本只用 node 内置模块 */ }
};

function gh(args, tries = 2) {
  let lastErr = "unknown";
  for (let i = 0; i < tries; i += 1) {
    if (Date.now() - startedAt > BUDGET_MS) return { ok: false, err: "budget exceeded" };
    const left = Math.max(2000, BUDGET_MS - (Date.now() - startedAt));
    const r = spawnSync(GH, args, { encoding: "utf8", timeout: Math.min(9000, left) });
    if (r.error) {
      lastErr = String(r.error.message || r.error).slice(0, 200);
    } else if (r.status !== 0) {
      lastErr = String(r.stderr || "gh exit " + r.status).slice(0, 200);
    } else {
      try {
        const data = JSON.parse(r.stdout);
        if (Array.isArray(data)) return { ok: true, data };
        lastErr = "gh returned non-array json";
      } catch (e) {
        lastErr = "invalid gh json: " + e.message;
      }
    }
    if (i + 1 < tries) sleep(800);
  }
  return { ok: false, err: lastErr };
}

// GitHub 读不到：跳过本轮，不烧 token；不发 CINDY_PRECHECK_OK，让检查告警保留
function skipNotReady(reason) {
  console.error("[gate:" + MODE + "] github not ready -> skip:", reason);
  process.exit(2);
}

const issuesRes = gh([
  "issue", "list", "--repo", ISSUE_REPO, "--state", "open", "--limit", "100",
  "--json", "number,title,body,url,comments",
]);
if (!issuesRes.ok) skipNotReady(issuesRes.err);

const candidates = issuesRes.data.filter(
  (i) => Number(i.number) > MIN_ISSUE_NUMBER &&
    PREFIXES.some((p) => String(i.title).startsWith(p)),
);

if (candidates.length === 0) {
  console.error("[gate:" + MODE + "] no candidates");
  console.log("CINDY_PRECHECK_OK");
  process.exit(2);
}

const openPrsRes = gh([
  "pr", "list", "--repo", PR_REPO, "--state", "open", "--limit", "100",
  "--json", "number,title,body,state,statusCheckRollup,url",
]);
if (!openPrsRes.ok) skipNotReady(openPrsRes.err);

const mergedPrsRes = gh([
  "pr", "list", "--repo", PR_REPO, "--state", "merged", "--limit", "80",
  "--json", "number,title,body,state,url",
]);
if (!mergedPrsRes.ok) skipNotReady(mergedPrsRes.err);

const closedPrsRes = gh([
  "pr", "list", "--repo", PR_REPO, "--state", "closed", "--limit", "80",
  "--json", "number,state,url",
]);
if (!closedPrsRes.ok) skipNotReady(closedPrsRes.err);

const openPrs = openPrsRes.data;
const mergedPrs = mergedPrsRes.data;
const mergedNumbers = new Set(mergedPrs.map((p) => Number(p.number)));
const closedNotMerged = new Set(
  closedPrsRes.data.filter((p) => p.state !== "MERGED").map((p) => Number(p.number)),
);

// 只在「标题点名 #n」或「正文写 dykily/football-engine#n / issues/n」时算同题交付，
// 避免正文里顺带提到的编号造成误判。
function prClaimsIssue(pr, n) {
  const titleRe = new RegExp("#" + n + "(?![0-9])");
  const bodyRe = new RegExp(
    "(dykily/football-engine#|github\\.com/dykily/football-engine/issues/)" + n + "(?![0-9])",
  );
  return titleRe.test(String(pr.title || "")) || bodyRe.test(String(pr.body || ""));
}

function checkHealth(pr) {
  const roll = Array.isArray(pr.statusCheckRollup) ? pr.statusCheckRollup : [];
  if (roll.length === 0) return "unknown";
  const good = new Set(["SUCCESS", "NEUTRAL", "SKIPPED"]);
  let failing = 0;
  let pending = 0;
  for (const c of roll) {
    if (c.status && c.status !== "COMPLETED") { pending += 1; continue; }
    const con = String(c.conclusion || "").toUpperCase();
    if (con && !good.has(con)) failing += 1;
  }
  if (failing) return "failing";
  if (pending) return "pending";
  return "green";
}

const actionable = [];
const covered = [];

for (const issue of candidates) {
  const n = Number(issue.number);
  const body = String(issue.body || "");
  const notes = [];
  let blocked = false; // 交付还挂着红灯 / 被打回 -> 仍需开工

  for (const pr of openPrs) {
    if (!prClaimsIssue(pr, n)) continue;
    const health = checkHealth(pr);
    notes.push("open PR #" + Number(pr.number) + " (" + health + ")");
    if (health === "failing") blocked = true;
  }

  const comments = Array.isArray(issue.comments) ? issue.comments : [];
  for (const c of comments) {
    for (const m of String(c.body || "").matchAll(/\/pull\/(\d+)/g)) {
      const num = Number(m[1]);
      if (closedNotMerged.has(num)) {
        notes.push("PR #" + num + " closed unmerged");
        blocked = true;
      } else if (mergedNumbers.has(num)) {
        notes.push("PR #" + num + " merged");
      } else {
        notes.push("commented PR #" + num);
      }
    }
  }

  for (const pr of mergedPrs) {
    if (prClaimsIssue(pr, n)) notes.push("merged PR #" + Number(pr.number));
  }

  if (MODE === "ci") {
    const targets = new Set();
    for (const m of (issue.title + "\n" + body).matchAll(/PR\s*#(\d+)/g)) targets.add(Number(m[1]));
    for (const t of targets) {
      const pr = openPrs.find((p) => Number(p.number) === t);
      if (pr) {
        const health = checkHealth(pr);
        notes.push("target PR #" + t + " " + health);
        if (health === "failing") blocked = true;
      } else if (mergedNumbers.has(t)) {
        notes.push("target PR #" + t + " merged");
      } else if (closedNotMerged.has(t)) {
        notes.push("target PR #" + t + " closed unmerged");
        blocked = true;
      }
    }
  }

  if (blocked) {
    actionable.push({ n, reason: notes.join(", ") });
  } else if (notes.length > 0) {
    covered.push({ n, reason: notes.join(", ") });
  } else {
    actionable.push({ n, reason: "no delivery yet" });
  }
}

console.error("[gate:" + MODE + "] candidates: " + candidates.map((i) => Number(i.number)).join(","));
for (const c of covered) console.error("[gate:" + MODE + "]   #" + c.n + " covered -> " + c.reason);
for (const a of actionable) console.error("[gate:" + MODE + "]   #" + a.n + " ACTIONABLE -> " + a.reason);
console.log("CINDY_PRECHECK_OK");
process.exit(actionable.length === 0 ? 2 : 0);
