# AGENTS.md — football-engine (Sporttery Engine)

> 给任何进入本目录工作的 agent 的锚点。本项目 = 竞彩足球概率分析与虚拟投注模拟系统
> （Dixon-Coles + Monte Carlo + 市场主导融合），运行在 GitHub Actions 上。
> 工作副本 = `/Users/dykily/football-engine`（2026-10-22 校正：本文原先写的
> `~/Downloads/football-engine` 与门禁命令里的 `/Users/jason/...` 都已不存在，
> 照抄第一步就会失败）。日常预测/结算/采集在云端，本机只保留 NJStats 值守。

## 开工前三步（必做）

1. **读 `PROJECT.md` 顶部交接卡**（≤15 行）；要细节按关键词查档案对应节，不通读、不重扫代码。
2. **用仓库专属 venv**（`python3.12` + requirements 全量；lightgbm 需 `brew libomp`）：
   - 运行/测试/装包一律 `<repo>/.venv/bin/python`（或 `python3.12 -m pytest`）
   - 本机裸 `python3` 是 3.13，**不许**用来跑本项目（依赖矩阵按 3.12 锁）
3. **改完必须过门禁**（全绿才算可交付；在仓库根目录执行，不要写死绝对路径）：
   ```
   ./.venv/bin/python -m pytest tests/ -q && ./.venv/bin/python -m ruff check --select F engine scripts tests evolution
   ```

## 硬规则（本项目语境）

- **评估层禁触**：`engine/backtest/`、账本（`data/state/review_ledger.jsonl`）、
  基线/校准状态文件、`engine/prediction/calibration.py` —— 改它们 = 改考卷，一律人工 review。
  自动补丁侧由 `evolution/harness/patch_engine.FORBIDDEN` + `.github/CODEOWNERS` 锁死。
- **融合链每一步都是 config 开关**（`config/prediction.json["fusion"]["post_fusion"]`），
  去留由 `scripts/ablation_replay.py` 对已结算账本做配对回放裁决，**不凭感觉加开关**。
- **实验先登记**：任何实验开工前在 `docs/EXPERIMENTS.md` 登记一行（假设/分支/主指标/判定日/样本量），
  判定标准写死后不许改；失败结论保留行、标注结果，不得删除。
- 账本 append-only；`chain=v2` = 洁净样本；污染样本（`engine/integrity/quarantine.py`）不得进校准/LGBM/回放。
- 数据产物（`data/`、`web/`）随 git 走但**不是**代码；PR 里带上它们只是分支落后 main 的噪音，
  合并前先 rebase 到最新 main。

## 交付（只走这一条路）

日常改动：本目录建分支 → 推 origin → 开 PR → 人工/闭环 review 后合入 main。
**本机没有 `gh` CLI**（2026-10-22 实测 `gh not found`）——文档里那些
`gh api ...` / `gh pr ...` 在这里都跑不了。替代路径：`git push` 后用
`~/.football-engine/github_token` 走 `curl https://api.github.com/...`，或让用户手工开 PR。
**不要因为"命令写在文档里"就假设它可用。**

日常预测/结算/采集全部在 GitHub Actions（daily-forecast / ci-sync / health-check）。
本机唯一的定时任务是 NJStats 值守 `scripts/njstats_duty.py`（站方要浏览器登录态，无法上云）；
除此之外本机不许跑预测管线——那正是历史上"两台机器各跑各的"乱源。
值守与调度表见 `docs/DUTY_RUNBOOK.md`。

推送走 SSH deploy key（remote 别名 `github-football-engine`，account `wlrwx`）。

## 调度现状（2026-12-31 精简同步）

- **Cindy.app 现仅保留 2 个任务**（原 Qoder 自动化已停用，原 `launchd com.football.duty` plist 已于 2026-12-31 归档至 `~/.football-engine/archive/com.football.duty.plist`，防重启双跑）：
  1. 「竞彩预测挑战值守（每小时 :05/:35）」：模型 `neohorse-1.5-flash-preview` + 前置钩子 `scripts/schedule-checks/football-engine-duty.mjs`（确定性跑 `scripts/njstats_duty.py`，内置并发锁 `~/.football-engine/duty.lock`，已接入 PR #177 纯 API 登录/续期）。退出码 `0` 且无新增红线时返回 `CINDY_PRECHECK_OK`（exit `2`）零 token 跳过；仅脚本异常、`rc=20` 需重登（12h 节流）或新增红线时唤醒分诊。
  2. 每日 `04:30` 历史清理脚本：`scripts/maintenance/prune-cindy-history.mjs`（纯脚本模式，零 token）。
- **已清理（2026-12-31）**：原 CI/PR 修复（`10,40 * * * *`）、每日探索（`15 * * * *`）、每日运维分诊（`22:40`）3 个冗余/暂停 Cindy 任务及废弃前置钩子（`football-engine-ci.mjs`、`football-engine.mjs`）已移除，避免重复消耗 token。
- 原「两台机器分工」表（主线 Mac `~/Downloads/football-engine` + Mac Air 7×24 挂机）
  已随机器迁移失效：本机路径不是那个，且 2026-10-19 起 Air 的本地 cron 被清过。
  **Air 现在是否还在跑、跑什么，待用户确认后再补回本文件，不要凭记忆写。**
- 预测挑战提交器代码/状态机在 `scripts/njstats_challenge/`（README.md + submit.js）；
  需要重建时按该目录来，不要凭记忆重写。

## 收工后（必做）

更新 `PROJECT.md` 顶部交接卡（状态/下一步/新坑），本轮有价值的结论写进对应节：
现象→根因→修法→`文件:行`。**卡片、档案与代码同一批 commit 提交。** 不更新卡 = 本轮没收工。

## 云端会话例外（Antigravity Remote Agents / 任何云端 agent）
- 上方「工作副本 = /Users/dykily/football-engine」、仓库专属 3.12 venv
  （./.venv/bin/python）与本地门禁命令均为本机值守路径，云端 checkout
  一律不照抄；门禁由 PR 的 CI 执行，不在会话内跑。其余规则原样保留。
- 「评估层禁触」与「融合链开关由 scripts/ablation_replay.py
  配对回放裁决」在云端同样生效，不凭感觉加开关。
- 开工只读 PROJECT.md 顶部交接卡与云端已落盘产物（STATUS.md、
  data/state/system_health.json、selfcheck_report、review_ledger.jsonl
  结论），不通读不重扫代码、不从头抓数据、不跑全量回测。
- 允许改动：config/prediction.json 的 fusion.post_fusion 开关取值、
  evolution/ 内新增候选记录。每次只提 1 个候选，写清预期影响与
  证伪条件，开 PR 不自动合并。
- 周度巡检读 upgrade_tracker / edge_calibration / ablation_replay /
  system_health 的已落盘结论，不重跑；与 digit3-engine 只共享
  进化纪律，不共享特征、不互引指标。
