# 泄漏与训练/服务对齐复检（2026-12-09）

对应工单：`dykily/football-engine#43`（`[每日探索] 泄漏与训练/服务对齐`）。

本轮在隔离 worktree 中只读复跑既有审计，并修正审计脚本自身三处已经与代码/样本不一致的叙述。
没有修改生产预测、模型特征、门槛、上界、校准参数、状态文件或实验登记。

## 样本与口径

- 基线提交：`b745b46cc83d9b208ed287beff67d7a7e9065332`。
- 账本：`data/state/review_ledger.jsonl` 共 **1,775 行**；只读解析出 **1,775** 条已结算记录。
- 日期范围：**2026-07-19 ~ 2026-12-07**，共 **137** 个预测日。
- 落盘预测：**1,780** 行；生产同款 `build_training_rows()` 重建出 **1,764 行 × 43 列**训练矩阵，
  即 **11 行账本记录未匹配到 daily 预测**。
- 侧挂特征覆盖：**30/1,764 行（1.70%）**，仅来自 2026-10-12~10-14 的采集窗口；
  因此侧挂相关结论只能证明“当前已落盘的 30 行”，不能外推成长期覆盖率。
- 价格敏感性：把 11 类目标市场价格字段整列改成 1.05 后重建矩阵。
- 赛后敏感性：把 19 个结算回写字段整列改成非法值后重建矩阵，共 **31,281** 次赋值。
- 训练/服务对齐：对 `engine/main.py` 与 `engine/learning/lgbm_shadow.py` 两处
  `build_features()` 调用做签名差与共同输入逐位比较。

复现命令（仓库根目录）：

```bash
.venv/bin/python -m scripts.leak_audit_check --json
.venv/bin/python -m scripts.train_serve_align_audit --json
.venv/bin/python -m pytest tests/test_train_serve_align_audit.py \
  tests/test_leak_audit.py tests/test_leak_audit_independent_review.py \
  tests/test_market_fair_method_marker.py -q
```

`train_serve_align_audit` 当前退出码为 **1**，因为仍有已知 `violation`；这不是测试失败。

## 结论先行

1. **未发现目标市场价格或赛后结算字段进入当前训练矩阵。**
   - 4 个竞彩赔率派生列在 1,764 行中全部恒为 0；
   - 11 类价格字段扰动后 **0 个特征单元变化**；
   - 19 类结算字段扰动后 **0 个特征单元变化**；
   - 训练/服务共同输入下特征差 **0**。
2. **侧挂未来信息闸门已从“死闸”变为可用。** 当前生产解析器能解析本轮抽取的
   **520/520** 个真实 `as_of`；严格时点重放未发现未来快照。
3. **仍有 4 类已证实问题需要人裁决**：2 行开赛后写回、侧挂索引按队对而非场次归并、
   5 个声明为 live 的特征实际未接线、历史 `market_fair` 锚在 2026-10-15 换过口径。
4. 本轮只修审计器，不直接修生产：其中“死列接线”和“让球线来源”会改变特征语义，
   属模型/样本口径变更，必须人工登记与复核。

## 已证实：隔离与对齐成立

| 检查 | 当前样本结果 | 证据 |
|---|---:|---|
| 竞彩赔率派生列 | `odds_home_impl` / `odds_draw_impl` / `odds_away_impl` / `odds_overround` 均 `n_distinct=1, n_nonzero=0` | `scripts/train_serve_align_audit.py` 的 `matrix_target_market_isolation` |
| 目标市场价格扰动 | 11 类字段，`changed_feature_cells=0` | 同上，`matrix_price_field_insensitivity` |
| 赛后字段扰动 | 19 类字段，31,281 次赋值，`changed_feature_cells=0` | 同上，`matrix_post_match_insensitivity` |
| 训练/服务特征差 | 17 个签名参数；主服务传 16 个，影子训练传 15 个；未传项均取默认值，`feature_diff={}` | `scripts/leak_audit_check.py` 的 `train_serving_alignment` |
| 侧挂特征名 | 声明 6 个、产出 6 个，完全一致；`site_fair` 不进入 `to_features()` | `engine/prediction/lgbm_model.py:81`、`engine/sources/njstats_side.py:90` |
| 市场概率掺入模型腿 | 活值 `market_blend_weight=0.0`；联赛层 45 个权重虽有值，但 getter 无调用方 | `config/prediction.json`、`engine/prediction/dixon_coles.py:75` |

训练/服务未传参数的原因为：服务侧未传 `is_knockout`；影子训练未传 `odds` 与
`is_knockout`。当前共同输入下两端都落到 `build_features()` 的签名默认值，因此没有实际偏移。

## 已证实：侧挂闸门已修复，但覆盖仍薄

`engine/sources/njstats_side.py:104` 的 `_parse_ts()` 现在同时支持 household 格式与
ISO-8601（含 `T` 和 `+08:00`）。本轮抽取的 520 个真实 `as_of` **全部解析成功**；
1,764 行中 30 行带侧挂特征，严格时点重放发现 **0 行**快照不早于预测时刻。

旧审计说明仍写着“解析恒为 None、闸门整体空转”，与当前代码和实测相反。本轮已将说明改为
按实际样本生成，并补上“部分解析失败”和“真实未来快照”两类判定：

- `gate_dead`：有样本但 0 个可解析；
- `gate_partial`：部分可解析，未解析行会绕过时点比较；
- `future_snapshot_consumed`：严格重放发现未来快照，直接判 high violation；
- `gate_live`：样本全部可解析且未发现未来快照。

实现见 `scripts/train_serve_align_audit.py:411`，行为测试见
`tests/test_train_serve_align_audit.py:272`。

## 已证实：仍需裁决的四类问题

### 1. 训练行时点不可完全证明

1,764 行分布：

- 赛前：**1,501**；
- 开赛后：**2**；
- 缺 `as_of`：**21**；
- `as_of` 与 `kickoff` 都缺：**240**；
- 合计不可证明赛前：**261/1,764（14.79%）**。

两行开赛后记录均为 2026-09-30：

| match_id | as_of | kickoff | 晚于开赛 |
|---|---|---|---:|
| `2026-09-30_周三001` | `2026-09-30T21:02:12+08:00` | `2026-09-30 14:00:00` | 422.2 分钟 |
| `2026-09-30_周三002` | `2026-09-30T21:02:12+08:00` | `2026-09-30 18:30:00` | 152.2 分钟 |

代码路径：`engine/main.py:195` 只有在 `kickoff` 非空时才执行“已开赛场次跳过”；
空 `kickoff` 会直接进入后续预测并落盘。**已证实**存在 2 行开赛后写回；
**推测**这些行的 Elo/form/xG 可能已含赛后状态，但本轮没有逐源证明具体哪个字段被污染。

提案：后续训练/回放按“赛前可证明 / 开赛后 / 不可证明”分层，至少把 2 行开赛后记录
从洁净样本中隔离；是否连 261 行不可证明记录一起隔离，需要人工确定样本政策。

### 2. 侧挂索引按队对归并，不按场次归并

`engine/sources/njstats_side.py:193` 的 `build_index()` 用 `key(home, away)` 作为键；
`slot()` 在 `:207` 用 `setdefault` 保留第一条 kickoff，而 `open_fair`/`snapshot_at`
在 `:218`、`:224` 被后写覆盖。

当前样本：

- 队对总数：**4,318**；
- 跨多个开赛时间的队对：**126（2.92%）**；
- 索引槽：**3,729**，其中 **3,471** 个 kickoff 为空；
- 当前训练行中观察到跨场次开盘价：**1 行**。

**已证实**归并键不是场次级；**未证实**污染已广泛影响模型，因为当前只有 30 行带侧挂特征。

提案：把索引键改为包含 match_id 或规范化 kickoff，并保留来源快照时间；这会改变侧挂特征
归属，必须作为独立实验登记，不能在本轮直接改生产。

### 3. 5 个声明为 live 的特征实际未接线

当前 43 列中有 **9 个死列**：

- 4 个 `odds_*` 列是 `use_odds_features=false` 的闸门产物，符合设计；
- 5 个是接线失效：`is_knockout`、`lineup_strength_diff`、`rank_diff`、
  `rank_missing`、`xg_missing`。

证据：

- `is_knockout` 在 `engine/prediction/lgbm_model.py:427` 默认 `False`，两处调用均未传；
- `rank_diff` 依赖 `fixture._rank_home/_rank_away`（`engine/main.py:705`），
  生产合并层重新构造 Fixture，当前 353 份冻结输入中排名非空 0 份；
- `xg_missing` 等缺失位随之长期固定，失去区分度。

提案：人工选择“接线”或“从 live 名单移除”。两者都会改变特征矩阵/模型语义，
本轮不改。

### 4. 历史 `market_fair` 锚换过口径，新行已有标记

同一竞彩 HAD 对象上，Shin 与比例去水的逐档概率差：

- 平均绝对差：**0.012815**；
- 最大绝对差：**0.052466**；
- 配对 Brier：**n=1,627**，`Δ=0.000566`，`SE=0.00054`，`t=1.05`，低于检测下限。

逐日普查确认：**2026-10-14 及以前为 proportional，2026-10-15 起为 Shin**，
没有混存日。当前生产已在 `engine/main.py:1000` 写入 `market_fair_method`，
并在 `:111` 纳入富化回填；本轮 1,627 个可复算锚中：

- 有标记：**228**（全部 `shin`，最早见 2026-11-18）；
- 无标记：**1,399**（历史行及切换初期的 11-17 记录）。

旧审计说明“落盘记录没有任何字段标明口径”已不完整。本轮新增
`market_fair_method_marker` 字段（`scripts/train_serve_align_audit.py:1018`），
把历史无标记与新行自证分开计数。

提案：跨 2026-10-15 的市场基线/EV/CLV 对比按口径分层；无标记历史行只能使用
“由赔率复算推断”的口径，不能统一冒充 Shin。**不回写、不重算账本。**

## 其他观察

- `handicap` 在 1,764 行中 1,719 行非零、10 个不同取值；合并层是竞彩线优先、
  亚盘线兜底（`engine/sources/manager.py:348`），但无来源标记。竞彩让球线是否属于
  “目标市场赔率”需要人工定口径。
- 联赛别名两表有 19 个名字映射不同，但本轮 **未发现** `LEAGUE_ALIASES` 键在联赛先验里
  落回默认值的断链；617 行冻结先验中 26 行今天不可复现，属于状态漂移。
  旧说明“韩职不在 LEAGUE_NAME_MAP”已过时，本轮改为按实际断链列表生成。
- Elo 落盘保留 1 位小数，`elo_home/away` 最大偏移各 0.05、`elo_diff` 最大 0.1；
  当前 booster 方向性审计未发现翻转。该问题属于可复现性限制，不是本轮泄漏证据。

## 本轮改动

- `scripts/train_serve_align_audit.py`
  - 侧挂闸门新增 `no_samples` / `gate_dead` / `gate_partial` /
    `future_snapshot_consumed` / `gate_live` 判定；
  - 新增 `market_fair_method_marker` 覆盖统计；
  - 赛后敏感性说明改用当前矩阵形状，不再写死 `1500×27`；
  - 联赛别名说明按实际断链结果生成。
- `tests/test_train_serve_align_audit.py`
  - 增加侧挂闸门正对照、标记覆盖、动态矩阵形状与说明一致性测试。
- 本文档：记录当前样本、已证实/推测边界与待裁决提案。

## 验证

```text
69 passed in 8.13s
ruff check --select F scripts/train_serve_align_audit.py tests/test_train_serve_align_audit.py
All checks passed!

全量门禁：
1463 passed, 13 skipped, 1 warning in 101.37s
ruff check --select F engine scripts tests evolution: All checks passed!
```

## 红线与回退

本轮未修改 `data/state/challenge_policy.json`、`data/state/challenge_state.json`、
`data/state/review_ledger.jsonl`、`docs/EXPERIMENTS.md`、`engine/backtest/`、
`engine/prediction/calibration.py`，未改模型特征、门槛、上界、校准参数或判定口径。

回退：`git revert` 本 PR 提交即可；没有状态迁移、数据重算或生产行为变化。
