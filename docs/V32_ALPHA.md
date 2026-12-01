# v3.2 Alpha 与独立看板

## 边界

- 生产预测、融合和 LGBM 配置保持原样，`v3_2_alpha.enabled` 默认 `false`。
- 新 Alpha 管线位于 `engine/prediction/alpha_v32.py`，只输出影子结果，不写生产账本。
- 新看板位于 `web/v3.2/`，不会覆盖现有 `web/index.html` 或历史日报。
- `config/strategy_v3.2.json` 只供新看板/Alpha 使用；生产风控仍读 `config/strategy.json`。
- 生产唯一新增风控是 `strategy.exact_score_parlay.enabled=false`，关闭波胆串生成。

## 影子回放

```bash
python -m engine.export_site_data \
  data/daily/2026-11-30/predictions.json \
  --alpha-predictions data/daily/2026-11-30/predictions.json \
  --out web/v3.2/data/latest.json
```

运行前在实验配置中设置 `v3_2_alpha.enabled=true`。Alpha 模式永远把 `suggested_stake` 设为 0，页面只用于比较概率、EV 和方向，不产生真实投注建议。

## 验收

```bash
python -m pytest tests/ -q
python -m ruff check --select F engine scripts tests evolution
```

Alpha 的正式启用必须另立实验，按时间切分比较配对 Brier/RPS/LogLoss 和 CLV；单元测试通过不代表 Alpha 已证明有效。
