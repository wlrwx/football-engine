# #44 样本完整性复检：一笔漏结算已修正，一笔赛果仍缺（2026-12-10）

- Issue：`dykily/football-engine#44`（每日探索 · 样本完整性）。
- 基线：`wlrwx/football-engine` main `55a104faf`（2026-12-10 04:15 北京时间工单工作区）。
- 增量基线：`docs/proposals/2026-11-17_sample_integrity_audit.md`；本轮只复核 11-17 之后的变化，不重做旧工单。
- 重复检查：#42 已有未合并 PR #155，#43 已有未合并 PR #156，均跳过；快照提交链已有未合并 PR #154，本轮不改 `scripts/njstats_duty.py`、不重复该修复。
- 只读边界：未改 `data/state/challenge_policy.json`、`data/state/challenge_state.json`、`data/state/review_ledger.jsonl`、`docs/EXPERIMENTS.md`、`engine/backtest/`、`engine/prediction/calibration.py`；未改模型特征、门槛、上界、校准参数或判定口径。

## 1. 样本与统计口径

| 项目 | 口径 | 样本量 |
|---|---|---:|
| 本地注单 | `challenge_state.records` 全量 | 178 条 |
| 带 sid 注单 | 可参与服务端双向对账 | 167 条 |
| 冻结实验池 | `gate=ev_site` 且 `submitted_at >= 2026-10-22` | E8 86 / E10 64，合计 150 |
| 快照覆盖 | 已结束自然日 2026-10-22..2026-12-09 | 49 天；strategies 自 11-08 起 32 天 |
| 结算滞后 | 赛日 >= 2026-11-03，git 可见比分落盘时刻 | 83 注可测；55 注早于可测窗口 |
| 服务端真值 | `my_predictions` 全部快照并集 + 最新快照 | 183 个 sid；最新快照 167/167 覆盖已知本地 sid |

复现命令（仓库根目录）：

```bash
./.venv/bin/python scripts/challenge_sample_audit.py --history --json /tmp/sample-integrity.json
./.venv/bin/python scripts/challenge_reconcile.py
./.venv/bin/python -m pytest tests/test_challenge_review_join.py \
  tests/test_challenge_reconcile.py tests/test_challenge_sample_audit.py -q
```

本轮工作区借用生产仓库的 Python 3.12 解释器，但所有命令的 cwd 均为本工单 worktree。

## 2. 已证实：一笔译名漏配把已知输球排除在 E8 结算外

- 本地记录写“莱万特 vs **艾尔切**”：`data/state/challenge_state.json:2617`，sid=`bilj`，E8，`site_odds=2.1`。
- 预测与赛果都写“莱万特 vs **埃尔切**”：`data/daily/2026-11-23/predictions.json:3736`、`data/daily/2026-11-23/results_sina.json:127`。
- 赛果为 1:1（`results_sina.json:132`），因此“主胜”应为未命中；旧 join 因译名不同无法解析，整注被排除在 `judged` 外。

| E8 口径 | 修复前 | 修复后 | 变化 |
|---|---:|---:|---:|
| 已提交 n | 86 | 86 | 0 |
| 已结算 judged | 84 | 85 | +1 |
| 命中 | 39 | 39 | 0 |
| 命中率 | 46.43% | 45.88% | -0.55pp |
| 平注 ROI | +1.67% | +0.47% | -1.20pp |
| 累计盈亏 | +1.40 | +0.40 | -1.00 |

这是**结算 join 修复**，不是改判据：命中规则、赔率、门槛、上界均未变。样本仍只有 85 注已结算，不据此做显著性结论。

修复：在 `scripts/challenge_review.py:32` 增加 `艾尔切 -> 埃尔切` 映射；真行为回归见 `tests/test_challenge_reconcile.py:87`，队名 join 回归见 `tests/test_challenge_review_join.py:34`。

## 3. 已证实：芬洛 vs 瓦尔韦克仍缺赛果，当前不可判

- 本地预登记存在：`data/state/challenge_state.json:2788`，sid=`BoSj`，E8，提交于 2026-11-27 02:05:16。
- 预测存在：`data/daily/2026-11-27/predictions.json:2213`。
- 全部 `data/daily/*/results_sina.json` 与 `results.json` 均无“芬洛/瓦尔韦克”赛果行；复现：

```bash
rg -n '芬洛|瓦尔韦克' data/daily/*/results_sina.json data/daily/*/results.json
# 无匹配
```

影响：E8 仍有 **1/86 注（1.16%）** 未结算，审计归因为 `result_missing`（`scripts/challenge_sample_audit.py:355`）。

**推测（未证实）**：可能是赛事延期/取消，或新浪赛果源漏采；仓库内证据不足以区分。本轮不猜比分、不补账本、不把它算输或算赢，需人工向权威赛果源核对。

## 4. 逐时快照缺口：已证实，但不是“下单价丢失”

| 快照 | 完整日覆盖 | 缺失 |
|---|---:|---|
| `site_odds` | 37/49（75.5%） | 12 天 |
| `my_predictions` | 34/49（69.4%） | 15 天 |
| `community` | 43/49（87.8%） | 6 天 |
| `strategies` | 31/32（96.9%） | 1 天 |

主要新增缺口为 12-02..12-09；`community`/`strategies` 另缺 12-08。12-10 是运行中的自然日，已从“缺天”分母剔除（`scripts/challenge_sample_audit.py:310`、`scripts/challenge_sample_audit.py:844`；`scripts/challenge_reconcile.py:139` 同步只数完整日）。

已证实的影响是**日内时间序列不可补**：站点板是 current-only，缺口日的逐时走势无法从当前快照重建。未证实“注单被丢”：178 条 records 均在，服务端可见的 150 注下单价与本地 `site_odds` 全部一致，0 例差异。最新本地提交停在 12-01 13:35（`data/state/challenge_state.json:3146`），之后无新注不能仅凭快照缺口判定为白丢；候选漏斗由 #42/PR #155 另行审计。

PR #154 已针对提交链 rebase 死锁/abort 吃样本；本轮不重复修改。其已知局限中的厂商全板空返回、私有端点陈旧仍属外部阻塞。

## 5. 结算滞后不是当前主因

- 可测 83 注：开赛到比分进入 git 的滞后 median **3.3h**、p90 **5.4h**、max **10.1h**。
- 55 注赛日早于 11-03，历史日文件只有批次提交，结算时点不可审计；这是历史盲区，不是“慢”。
- 修复译名后，E8 只剩上述 1 注赛果缺失；E10 64/64 已判。

## 6. 重复、走盘、服务端真值与旧口径

- **重复计入：0 例。** 178 条记录 / 167 个 sid，sid 重复、同场原文重复、别名/子串同场均为 0。
- **让球走盘：当前 0 污染。** 让球注 2 注、整数线 1 注、实际走盘 0 注，冻结池内让球 0 注。整数线走盘仍被生产规则记为未命中，本轮只保留敞口，不改判定口径。
- **服务端真值：历史截断已修复，最新快照覆盖已知本地 sid 100%。** 20 份旧快照恒为 60 条；当前代码已逐页取到短页（`scripts/njstats_api_submit.py:370`）。并集 183 个 sid：本地有/服务端无 0；服务端有/本地 sid 无 16，其中 11 条可按队名回落到无 sid 老记录，5 条完全未预登记（均在 10-22 前、冻结池外）。
- **快照陈旧必须单独看。** 最新 `my_predictions` 是 12-01 13:35（`data/state/njstats/my_predictions/2026-12-01.json:2`），本轮 `challenge_reconcile.py` 报龄 **206.8h**。因此“167/167 覆盖”只表示该快照内没有已知本地 sid 隐身，不证明实时服务端状态。
- **旧口径待裁决：** 8 注本地按 1x2 判、服务端记非 1x2 市场码，均在冻结池外；码 2/4/5 语义仍无权威码表。本轮不改判定，不猜码义。

审计脚本同时修正两个误报：历史 60 条截断在当前快照已全覆盖时降为 note（`scripts/challenge_sample_audit.py:643`），未结算注输出 `fixture_join_missing`/`result_missing` 归因，便于下轮直接定位。

## 7. 验证与回退

```text
专项：41 passed in 0.11s
全量：1464 passed, 13 skipped, 1 warning in 97.49s
Ruff：All checks passed!
```

- 回退本 PR 即恢复旧 join 与旧审计渲染；无数据迁移、无状态重写。
- 单独回退译名修复会重新把“莱万特 vs 艾尔切”排除在结算外，E8 读数回到 84 已判 / ROI +1.67%。
- 芬洛赛果、旧市场码语义、外部快照断供仍需人工/权威源处理，不能由本 PR 推断补齐。
