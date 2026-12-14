from __future__ import annotations
"""赛后复盘 + 偏差检测 + 滚动账本

核心: 对每场已结算比赛, 计算各信号源(model/market/DJYY)的Brier score,
按联赛/置信档/赔率档聚合命中率, 识别系统偏差。
优化器基于此数据做反事实重放验证。
"""
import hashlib
import json
import math
from dataclasses import dataclass, asdict
from datetime import datetime
from pathlib import Path
import re

from engine.team_aliases import normalize_team, loose_normalize


def _extract_fixture(match_id: str) -> str:
    """从 match_id 提取场次号，如 '2026-07-20_周日201' → '201'"""
    if not match_id:
        return ""
    parts = re.split(r'[_\-]', match_id)
    for part in reversed(parts):
        m = re.search(r'(\d+)$', part)
        if m:
            return m.group(1)
    return ""


def _extract_pno(match_id: str) -> str:
    """从 match_id 提取完整竞彩编号，如 '2026-07-20_周日201' → '周日201'

    与 _extract_fixture 的区别: 保留"周X"前缀，避免不同星期的 001 互相误配。
    """
    if not match_id:
        return ""
    suffix = match_id.split("_", 1)[-1] if "_" in match_id else match_id
    if re.match(r'^(周一|周二|周三|周四|周五|周六|周日)\d+$', suffix):
        return suffix
    return ""


def _norm_match_no(match_id: str) -> str:
    """归一化 match_id 为竞彩编号段（账本幂等键用）：'2026-07-20_周一201' → '周一201'"""
    if not match_id:
        return ""
    return match_id.split("_", 1)[-1] if "_" in match_id else match_id


def _settled_signature(rec: dict) -> tuple:
    """判定"这次结算结果是否与账本里已有的那次相同"的指纹。

    比分修正必然改变 actual_idx（主胜/平/客胜翻转）或总进球数；
    仅赔率/概率字段变化不算改判（那些由预测记录负责，不进账本版本）。
    """
    return (rec.get("actual_idx"), rec.get("total_goals_actual"))


@dataclass
class MatchReview:
    """单场复盘记录 - 优化器反事实重放的原子单元"""
    match_id: str
    date: str
    league: str
    actual_idx: int  # 0=主胜 1=平 2=客胜
    # 三路原始概率 (供反事实重放)
    model_raw: list  # [h, d, a]
    market_fair: list | None
    djyy_prob: list | None
    final_prob: list  # [h, d, a]
    # 分档维度
    confidence_tier: str  # "low" / "mid" / "high"
    odds_band: str  # "1.2-1.5" / "1.5-2.0" / "2.0-3.0" / "3.0+"
    best_selection: int  # argmax(final)
    hit: bool
    pnl: float
    # per-source Brier
    brier_model: float | None
    brier_market: float | None
    brier_djyy: float | None
    brier_final: float
    # 上下文
    home_xg: float = 0.0
    away_xg: float = 0.0
    total_goals_actual: int = 0
    # 比分命中闭环（2026-08-05 新增）：实际比分在 top_scores 中的命中位置
    #   score_rank=1 → top1 命中, 2 → top2, ..., 0 → 未进候选列表
    #   旧账本(8/5前)无此字段 → 默认 0，回填脚本负责补历史
    score_rank: int = 0
    score_hit: bool = False          # 实际比分落在 top_scores 候选池内（≈ score_top8_hit，非"押中"；精确命中看 score_rank==1）
    score_top3_hit: bool = False     # 命中主推前3（38% 基准）
    score_top5_hit: bool = False     # 命中主推前5（52% 基准）
    score_top8_hit: bool = False     # 命中候选前8（66% 基准）
    # 双源比分命中（2026-08-05 结构升级）：DJYY vs MC 各自命中位置，累积比较调权重
    #   -1 = 该源无候选数据, 0 = 有候选但未命中, N = 命中第N位
    score_djyy_rank: int = -1
    score_mc_rank: int = -1
    # 盘口信号（2026-08-05 结构化验证）：market_signal 最强方向是否命中
    market_signal_hit: bool | None = None
    # 分层评价（2026-08-06 借鉴 MBS 概率系统 8/3 批次自检方法论）
    # 结果层/进球框架层/比分层分开统计，禁止合并单一命中率掩盖结构性失真
    log_loss_final: float | None = None      # 概率质量（越低越好，不随命中次数波动）
    goal_framework_hit: bool | None = None   # 进球框架：预测大小球方向(≥3/≤2) vs 实际总进球
    prob_band: str = ""                      # 概率分段：<40% / 40-50% / 50-60% / 60%+
    freshness_risk: str = ""                 # 新鲜度风险：ok / watch / alert
    # 预测时点（2026-08-16 起记录，供时点分桶评估）
    as_of: str = ""                          # 预测生成时间（ISO，北京时间）
    kickoff: str = ""                        # 开赛时间（ISO，北京时间）
    # 融合链版本（2026-08-29）：v2 = 概率层重构后的洁净样本。
    # 校准层拟合/启用决策只认 v2，老账本（污染链产物）不再参与学习。
    chain: str = ""
    # RPS（2026-08-29 引入）：胜平负是有序结果（主<平<客），RPS 比 Brier 更贴口径。
    # 老账本无此字段 → None；历史评估由重放工具即时计算（scripts/rps_report.py）。
    rps_final: float | None = None
    rps_market: float | None = None
    rps_model: float | None = None
    # DJYY 回填标记（2026-10-11）：djyy_prob 非预测记录自带、而是结算时从
    # context_cache 找回时为 True。区分数据来源，评估时可知 CI 屏蔽期的影响面。
    djyy_backfilled: bool = False
    # 有效权重（2026-10-11）：归一化后真正参与运算的 model/market/djyy 比例
    # + 实际走的融合分支。名义权重在源缺失时与实际比例不一致
    # （0.05/0.75/0.20 在 djyy 缺失时 → 0.0625/0.9375/0），落盘后账本才能
    # 逐场反推"这条预测当时模型到底占多少"。老账本无此字段 → None。
    fusion_effective_weights: dict | None = None
    fusion_source: str = ""
    # 下注决策记录（2026-10-11）：让"为什么这一注没出/出了"可审计。
    # 此前账本只有 pnl=0.0 + hit=False，无法区分「下了注但亏了」和
    # 「压根没下注」——而这两种在评估里含义完全不同。
    odds_used: float | None = None      # 主推方向的赔率
    odds_layer: str = ""                # 闸门对齐的 L1-L5 层（engine/odds_bands）
    bet_sel: str = ""                   # 实际所下注的玩法（无出注=1X2主推方向）
    stake_planned: float = 0.0          # 该场实际计划注额（0 = 未出注）
    gate_blocked: bool = False          # 是否被 favorite_band 闸门禁投
    gate_reason: str = ""               # 禁投原因（可为空）
    # 污染标记（2026-10-11）：融合链把联赛平局概率抬到不合理区间
    # （巴甲曾被钉在 0.5025，真实率 0.266）。这类样本不得进校准/LGBM 学习。
    # 判定依据是 fusion_trace（权威），历史样本另有 quarantine.json 兜底。
    contaminated: bool = False
    contaminated_reason: str = ""
    # 结算版本（2026-10-23，评审 P0#3）：0 = 首版；N>0 = 第 N 次修正/改判后的
    # 替代记录。账本仍 append-only，但读取时按版本取最新，修正不再被静默丢弃。
    result_version: int = 0


@dataclass
class BiasFlag:
    """系统偏差标记"""
    dimension: str  # "league" / "confidence_tier" / "odds_band" / "outcome"
    key: str
    outcome: str  # "home" / "draw" / "away"
    predicted_avg: float
    actual_rate: float
    gap: float  # predicted - actual (>0 = 高估)
    n: int
    severity: str  # "info" / "warn" / "critical"
    suggested_action: str


def brier_score(probs: list, actual_idx: int) -> float:
    """三分类 Brier score"""
    if not probs or len(probs) < 3:
        return 1.0
    return sum((p - (1.0 if i == actual_idx else 0.0)) ** 2
               for i, p in enumerate(probs[:3]))


def log_loss_score(probs: list, actual_idx: int) -> float:
    """三分类 LogLoss（MBS 概率质量主指标，2026-08-06 引入）"""
    import math as _m
    if not probs or len(probs) < 3:
        return _m.log(3.0)  # 无数据=均匀分布熵
    p = max(min(probs[actual_idx], 0.999), 0.001)
    return -_m.log(p)


def _log_loss(probs: list, actual_idx: int) -> float:
    """账本字段计算入口（兼容 None）"""
    if not probs:
        return None
    return round(log_loss_score(probs, actual_idx), 4)


def rps_score(probs: list, actual_idx: int) -> float:
    """RPS（Ranked Probability Score，1X2 有序口径：主<平<客）。

    与三分类 Brier 的区别：把 主胜<平局<客胜 当作有序刻度，累计分布对比，
    「主胜预测成客胜」比「主胜预测成平局」罚得更重。0=完美，越小越好。
    """
    if not probs or len(probs) < 3:
        return 1.0
    p_h = probs[0]
    p_hd = probs[0] + probs[1]
    o_h = 1.0 if actual_idx == 0 else 0.0
    o_hd = 1.0 if actual_idx in (0, 1) else 0.0
    return ((p_h - o_h) ** 2 + (p_hd - o_hd) ** 2) / 2


def _rps(probs: list, actual_idx: int) -> float:
    """账本字段计算入口（兼容 None）"""
    if not probs:
        return None
    return round(rps_score(probs, actual_idx), 4)


def _prob_band(conf: float) -> str:
    """MBS 概率分段（8/3 自检实证：50-60% 段最危险）"""
    if conf < 0.40:
        return "<40%"
    if conf < 0.50:
        return "40-50%"
    if conf < 0.60:
        return "50-60%"
    return "60%+"


def _goal_framework_hit(pred: dict, total_goals: int) -> bool | None:
    """进球框架：模型总进球≥3 概率 >50% → 预测 ≥3球；否则 ≤2球。
    与实际总进球比较。MBS 用文字框架（≥3/≤2/2-3中枢），我们用可落盘的 Over2.5 阈值。
    total_goals 存在两种历史格式（2026-08-06 容错）：
      A. 恰好分布 [[goals, p], ...] 且 Σp≈1（如 [[1,0.35],[0,0.25],[2,0.24],...]）
      B. 累积分布 [[goals, p], ...] 递减（至少N球，如 [[1,0.77],[2,0.53],[3,0.31],...]）
    """
    tg = pred.get("total_goals") or pred.get("top_total_goals")
    if not tg:
        return None
    if not isinstance(tg, (list, tuple)):
        return None
    items = []
    for it in tg:
        if (isinstance(it, (list, tuple)) and len(it) >= 2
                and isinstance(it[0], (int, float)) and isinstance(it[1], (int, float))):
            items.append((int(it[0]), float(it[1])))
    if not items:
        return None
    items.sort(key=lambda x: x[0])  # 按进球数升序
    probs = {g: p for g, p in items}
    # 判定格式：累积分布特征 = 首项（最低进球数）概率 >= 0.5 且严格递减
    g0, p0 = items[0]
    cum = p0 >= 0.5 and all(items[i][1] > items[i + 1][1] for i in range(len(items) - 1))
    if cum:
        # 累积：P(≥3球) = 进球数3对应项（若缺，用 2 与 4 线性内插的保守值）
        p_over25 = probs.get(3)
        if p_over25 is None:
            p2, p4 = probs.get(2), probs.get(4)
            p_over25 = (p2 + p4) / 2 if p2 is not None and p4 is not None else None
    else:
        # 恰好分布：P(≥3球) = Σ goals>=3
        p_over25 = sum(p for g, p in items if g >= 3)
    if p_over25 is None or p_over25 <= 0 or p_over25 >= 1:
        return None
    pred_over = p_over25 > 0.5
    actual_over = total_goals >= 3
    return pred_over == actual_over


def wilson_lower(hits: int, n: int, z: float = 1.96) -> float:
    """Wilson score lower bound (小样本保护)"""
    if n == 0:
        return 0.0
    p = hits / n
    denom = 1 + z * z / n
    center = (p + z * z / (2 * n)) / denom
    spread = z * math.sqrt((p * (1 - p) + z * z / (4 * n)) / n) / denom
    return max(0.0, center - spread)


def _argmax3(probs) -> int | None:
    if not isinstance(probs, (list, tuple)) or len(probs) < 3:
        return None
    vals = [float(v) for v in probs[:3]]
    return max(range(3), key=lambda i: vals[i])


def _poisson_binomial_prob_le(probs: list[float], k: int) -> float | None:
    if k < 0 or not probs:
        return None
    dist = [1.0]
    for p in probs:
        p = min(1.0, max(0.0, float(p)))
        nxt = [0.0] * (len(dist) + 1)
        for i, mass in enumerate(dist):
            nxt[i] += mass * (1.0 - p)
            nxt[i + 1] += mass * p
        dist = nxt
    return sum(dist[:k + 1])


def build_djyy_cache_map(cache: dict) -> dict:
    """从 context_cache.json 构建回填索引（djyy_id 与 match_id 双键 → model_probs）。

    双键原因：本地生成的预测带 _djyy_id，CI 生成的可能只有 match_id
    （其富化失败时 _djyy_id 缺失），两条路都要能反查到缓存（2026-10-11）。
    """
    out: dict = {}
    for v in (cache or {}).values():
        if (isinstance(v, dict) and isinstance(v.get("model_probs"), dict)
                and v["model_probs"].get("home")):
            mp = v["model_probs"]
            if v.get("djyy_id"):
                out[str(v["djyy_id"])] = mp
            if v.get("match_id"):
                out[v["match_id"]] = mp
    return out


def resolve_djyy_prob(pred: dict, cache_map: dict) -> tuple[list | None, bool]:
    """结算行的 DJYY 概率解析：预测记录自带优先，缺失时按 _djyy_id/match_id 从缓存回填。

    背景（2026-10-11）：CI 被 Cloudflare 屏蔽期间生成的 predictions.json 没有
    djyy_model_prob，结算入账后 djyy_prob 全 null，融合优化器看不到第三通道
    样本、把 DJYY 权重压到 0——通道静默死亡 6 周。本地按天缓存里有完整数据，
    按 djyy_id/match_id 找回即可，无需改动预测记录本身（它保持生成时的真实面貌）。

    返回 (prob_or_None, backfilled)。缓存条目缺 home（富化失败）不得回填，
    否则会造出 [0, x, y] 伪分布污染优化器。
    """
    d = pred.get("djyy_model_prob")
    if d and d.get("home"):
        return [d.get("home", 0), d.get("draw", 0), d.get("away", 0)], False
    mp = (cache_map.get(str(pred.get("_djyy_id", "")))
          or cache_map.get(pred.get("match_id", "")))
    if mp and mp.get("home"):
        return [mp.get("home", 0), mp.get("draw", 0), mp.get("away", 0)], True
    return None, False


class ReviewLedger:
    """append-only 滚动账本 data/state/review_ledger.jsonl"""

    def __init__(self, path: Path):
        self.path = path
        self.path.parent.mkdir(parents=True, exist_ok=True)

    def append(self, reviews: list[MatchReview]):
        """追加复盘记录（按 (date, 竞彩编号) 去重，防止重复结算时账本膨胀）

        幂等 key 用归一化编号而非 match_id 原文：
        "周一201" 与 "2026-07-20_周一201" 是同一场，不得重复记账。

        【2026-10-23 修复 P0#3】原实现见到同键就丢弃，导致**比分修正/改判的
        第二次结算永远进不了账本**，stale actual 会永久污染反事实重放与校准
        样本。现在区分两种"重复"：
          - 结算内容相同（actual_idx + 总进球一致）→ 跳过（真幂等）；
          - 结算内容变化（改判/修正比分）→ 追加 result_version+1 的替代记录，
            账本仍 append-only，读取侧按版本取最新。
        """
        latest = self._latest_by_key()
        with open(self.path, "a", encoding="utf-8") as f:
            for r in reviews:
                key = (r.date, _norm_match_no(r.match_id))
                prev = latest.get(key)
                if prev is not None:
                    if _settled_signature(prev) == _settled_signature(asdict(r)):
                        continue
                    r.result_version = int(prev.get("result_version", 0) or 0) + 1
                    print(f"  ↻ 账本改判: {r.date} {r.match_id} → v{r.result_version}"
                          f"（原 actual={prev.get('actual_idx')} 新 actual={r.actual_idx}）")
                rec = asdict(r)
                f.write(json.dumps(rec, ensure_ascii=False) + "\n")
                latest[key] = rec

    def _latest_by_key(self) -> dict:
        """(date, 竞彩编号) → 最新一条记录 dict（result_version 最大者）"""
        latest: dict = {}
        if not self.path.exists():
            return latest
        for line in self.path.read_text(encoding="utf-8").strip().split("\n"):
            if not line.strip():
                continue
            try:
                rec = json.loads(line)
            except (json.JSONDecodeError, TypeError):
                continue
            key = (rec.get("date", ""), _norm_match_no(rec.get("match_id", "")))
            old = latest.get(key)
            if old is None or (int(rec.get("result_version", 0) or 0)
                               >= int(old.get("result_version", 0) or 0)):
                latest[key] = rec
        return latest

    def _existing_keys(self) -> set:
        """账本中已有的 (date, 竞彩编号) 集合"""
        keys = set()
        if not self.path.exists():
            return keys
        for line in self.path.read_text(encoding="utf-8").strip().split("\n"):
            if not line.strip():
                continue
            try:
                rec = json.loads(line)
                keys.add((rec.get("date", ""), _norm_match_no(rec.get("match_id", ""))))
            except (json.JSONDecodeError, TypeError):
                continue
        return keys

    def load_window(self, n_matches: int | None = None,
                    days: int | None = None) -> list[MatchReview]:
        """加载最近 n_matches 场或最近 days 天的记录"""
        if not self.path.exists():
            return []
        records = []
        # 2026-10-23（P0#3）：按 (date, 编号) 取 result_version 最新的那条，
        # 修正记录覆盖旧版本但保持原有顺序位置（不改变时间序列语义）。
        latest_pos: dict = {}
        for line in self.path.read_text(encoding="utf-8").strip().split("\n"):
            if not line.strip():
                continue
            try:
                rec = MatchReview(**json.loads(line))
            except (json.JSONDecodeError, TypeError):
                continue
            key = (rec.date, _norm_match_no(rec.match_id))
            pos = latest_pos.get(key)
            if pos is None:
                latest_pos[key] = len(records)
                records.append(rec)
            elif (rec.result_version or 0) >= (records[pos].result_version or 0):
                records[pos] = rec
        if days:
            cutoff = datetime.now().strftime("%Y-%m-%d")
            # 简单按日期字符串过滤
            records = [r for r in records if r.date >= cutoff[:8] + str(int(cutoff[8:10]) - days).zfill(2)]
        if n_matches:
            records = records[-n_matches:]
        return records

    def split_train_val(self, val_matches: int = 30
                        ) -> tuple[list[MatchReview], list[MatchReview]]:
        """时间序列切分: 旧=train, 最近val_matches=val (无未来泄漏)"""
        all_records = self.load_window()
        if len(all_records) <= val_matches:
            return all_records, all_records
        return all_records[:-val_matches], all_records[-val_matches:]

    @property
    def count(self) -> int:
        if not self.path.exists():
            return 0
        return sum(1 for line in self.path.read_text(encoding="utf-8").strip().split("\n") if line.strip())


class PostMatchReviewer:
    """赛后复盘: 逐场计算各源Brier, 聚合分维度命中率"""

    def __init__(self, data_dir: Path, config: dict | None = None, chain_version: str = "v2"):
        self.data_dir = data_dir
        self.cfg = config or {}
        self.chain_version = chain_version  # 新结算样本的融合链版本标记
        self.ledger = ReviewLedger(data_dir / "state" / "review_ledger.jsonl")

    def review_day(self, date_str: str) -> dict:
        """对指定日期做完整复盘, 返回报告dict"""
        daily_dir = self.data_dir / "daily" / date_str
        predictions = self._load_json(daily_dir / "predictions.json", [])
        results = self._load_json(daily_dir / "results.json", [])
        # 2026-10-11：载入 ticket_plan 以记录"这一注出没出、出了多少"。
        # 此前账本只有 pnl=0.0，无法区分「下了注但亏了」和「压根没下注」。
        ticket_plan = self._load_json(daily_dir / "ticket_plan.json", {}) or {}

        # match_id → 该场所有计划的注额合计 + 实际所下注的方向/赔率
        stake_by_mid: dict[str, float] = {}
        actual_bet: dict[str, dict] = {}
        for _grp in ("stable", "value", "lottery"):
            for _t in (ticket_plan.get(_grp) or []):
                _mid = str(_t.get("match", "")).split("#")[0]
                if not _mid:
                    continue
                _stake = float(_t.get("stake") or 0.0)
                stake_by_mid[_mid] = stake_by_mid.get(_mid, 0.0) + _stake
                # 实际所下注的那一条（玩法+赔率），可能与 1X2 主推方向不同：
                # 例如 1X2 主推主胜 1.46（L1 禁投），但实际出的是让球客胜 2.28（L4 放行）。
                # 闸门判定必须按**实际注**算，否则会把"已放行"记成"禁投"。
                if _stake > 0 and _mid not in actual_bet:
                    actual_bet[_mid] = {
                        "sel": str(_t.get("sel") or ""),
                        "odds": float(_t.get("odds") or 0.0),
                        "stake": _stake,
                        "group": _grp,
                    }
        for _grp in ("parlay", "score_parlay"):
            for _t in (ticket_plan.get(_grp) or []):
                _stake = float(_t.get("stake") or 0.0)
                for _leg in (_t.get("legs") or []):
                    _mid = str(_leg.get("match") or "")
                    if not _mid:
                        continue
                    # 串关注额按腿数摊到每条腿，账本层面口径一致
                    _n_legs = len(_t.get("legs") or []) or 1
                    stake_by_mid[_mid] = stake_by_mid.get(_mid, 0.0) + _stake / _n_legs
                    _lg = _leg.get("odds")
                    if _mid not in actual_bet and _lg:
                        actual_bet[_mid] = {
                            "sel": str(_leg.get("sel") or _leg.get("score") or ""),
                            "odds": float(_lg),
                            "stake": _stake / _n_legs,
                            "group": _grp,
                        }

        # favorite_band 闸门配置（下注层口径，与 main.py 执行层同一个函数）
        _band_cfg = {}
        try:
            _sc = self.data_dir.parent / "config" / "strategy.json"
            if _sc.exists():
                _band_cfg = json.loads(_sc.read_text(encoding="utf-8")).get(
                    "favorite_band", {}
                )
        except Exception:
            _band_cfg = {}

        if not predictions or not results:
            return {"date": date_str, "n_matches": 0, "status": "no_data"}

        # DJYY 回填索引（2026-10-11）：CI 屏蔽期生成的预测缺 djyy_model_prob，
        # 结算时按 _djyy_id 从本地按天缓存找回，保证第三通道样本持续入账本。
        djyy_cache_map = build_djyy_cache_map(
            self._load_json(daily_dir / "context_cache.json", {}))

        # 建立 match_id → prediction 索引 (含 fixture fallback)
        pred_map = {}
        for p in predictions:
            mid = p.get("match_id", "")
            pred_map[mid] = p
            fixture = _extract_fixture(mid)
            if fixture:
                pred_map[fixture] = p
            # 完整竞彩编号（如"周六001"），优先于裸数字，避免跨星期误配
            pno = _extract_pno(mid)
            if pno:
                pred_map[pno] = p
            # 也用 "主队_vs_客队" 建索引（原文 + 归一化 + 宽松，译名变体兜底）
            hm = p.get("home_team", "")
            aw = p.get("away_team", "")
            if hm and aw:
                pred_map[f"{hm}_vs_{aw}"] = p
                pred_map[f"{normalize_team(hm)}_vs_{normalize_team(aw)}"] = p
                pred_map[f"{loose_normalize(hm)}_vs_{loose_normalize(aw)}"] = p

        reviews = []
        seen_teams: set = set()
        seen_preds: set = set()
        for r in results:
            mid = r.get("match_id", "")
            hs, as_ = r.get("home_score"), r.get("away_score")
            if hs is None or as_ is None:
                continue

            # 同一场比赛可能以多个ID存在于 results.json（旧结算遗留），按队名去重
            _tkey = (r.get("home_team", ""), r.get("away_team", ""))
            if _tkey in seen_teams:
                continue
            seen_teams.add(_tkey)

            pred = pred_map.get(mid)
            if not pred:
                # 完整编号匹配（如 results.json 里存的是"周六001"）
                pno = _extract_pno(mid)
                if pno:
                    pred = pred_map.get(pno)
            if not pred:
                fixture = _extract_fixture(mid)
                if fixture:
                    pred = pred_map.get(fixture)
            if not pred:
                # fallback: 旧格式
                fixture = mid.split("_", 1)[-1] if "_" in mid else mid
                pred = pred_map.get(fixture)
            if not pred:
                # 用队伍名匹配（原文 → 归一化 → 宽松，译名变体兜底）
                hm = r.get("home_team", "")
                aw = r.get("away_team", "")
                if hm and aw:
                    pred = (pred_map.get(f"{hm}_vs_{aw}")
                            or pred_map.get(f"{normalize_team(hm)}_vs_{normalize_team(aw)}")
                            or pred_map.get(f"{loose_normalize(hm)}_vs_{loose_normalize(aw)}"))
            if not pred:
                continue

            # 同一预测只复盘一次：results.json 中同一场比赛可能有多种 ID/队名形式
            # （如 "周五002" 与 "2026-07-31_周五002"、新浪缩写队名 vs 竞彩全名），
            # 用预测的 match_id 去重，避免一场比赛在账本里记多条。
            _pmid = pred.get("match_id", "")
            if _pmid in seen_preds:
                continue
            seen_preds.add(_pmid)

            # 实际结果索引
            if hs > as_:
                actual_idx = 0
            elif hs == as_:
                actual_idx = 1
            else:
                actual_idx = 2

            # 三路原始概率
            model_raw_dict = pred.get("model_raw") or {}
            model_raw = [
                model_raw_dict.get("home", 0),
                model_raw_dict.get("draw", 0),
                model_raw_dict.get("away", 0),
            ] if model_raw_dict else None

            market_fair = pred.get("market_fair")  # [h, d, a] or None

            djyy_prob, djyy_backfilled = resolve_djyy_prob(pred, djyy_cache_map)

            final_prob = [
                pred.get("home_win_prob", 0),
                pred.get("draw_prob", 0),
                pred.get("away_win_prob", 0),
            ]

            # 置信档
            conf = max(final_prob)
            tier = "high" if conf > 0.55 else "mid" if conf > 0.40 else "low"

            # 赔率档：用最大概率方向（预测选择）的赔率，而不是主客赔率的最小值
            # 方向口径：必须与 engine/main.py 的 _pick_direction / 结算主循环完全一致
            # （2026-08-12 修复：此前账本用纯 argmax，未同步 draw_alert 平局改判，
            #  导致 9 条账本 hit 与 predictions.direction_correct 分裂；R1 场次
            #  结算时账本会记错 hit——平衡盘口触发时必爆）
            # （2026-08-17 三修：R1 league_draw 改判实盘证伪已停用（8/13 起 8 场
            #  0 中，5 场把正确 argmax 改错）。全部平局改判停用，统一纯 argmax，
            #  与 _pick_direction / 结算主循环口径一致。draw_alert 仅作展示标记）
            best_sel = final_prob.index(max(final_prob))
            _sel_odds_key = ("home_odds", "draw_odds", "away_odds")[best_sel]
            sel_odds = pred.get(_sel_odds_key) or 2.0
            band = self._odds_band(sel_odds)

            # 下注决策可审计（2026-10-11）：
            #   odds_layer   闸门对齐的 L1-L5（engine/odds_bands 单一真源）
            #   gate_blocked 是否被 favorite_band 禁投（复用执行层同一函数）
            #   stake_planned 该场实际计划注额（0 = 未出注）
            # 三者合起来才能把 pnl=0.0 解释成「正确地没下注」或「下了但没中」。
            from engine.odds_bands import layer_of
            _mid = pred.get("match_id", "")
            _stake_planned = float(stake_by_mid.get(_mid, 0.0))
            _bet = actual_bet.get(_mid)
            if _bet:
                # 有实际出注 → 按**实际注的赔率**分层与判闸门
                _odds_used = _bet["odds"]
                _bet_sel = _bet["sel"]
            else:
                # 未出注 → 记录 1X2 主推方向（反事实：这注若出会落在哪一层）
                _odds_used = sel_odds
                _bet_sel = ["home", "draw", "away"][best_sel]
            _odds_layer = layer_of(_odds_used)
            _gate_blocked = False
            try:
                from engine.strategy.kelly import favorite_band_factor
                _gate_blocked = favorite_band_factor(_odds_used, _band_cfg) <= 0
            except Exception:
                _gate_blocked = False

            # 污染判定（2026-10-11）：融合链把联赛平局概率抬到不合理区间。
            # 巴甲曾被 league_draw_baseline 钉在 0.5025（真实平局率 0.266），
            # 这类样本会系统性带偏校准曲线，必须在结算时就标记出来，
            # 而不是等评估层回头猜。权威来源是 fusion_trace。
            _contaminated = False
            _contaminated_reason = ""
            try:
                from engine.integrity.quarantine import BAD_STEPS
                for _st in (pred.get("fusion_trace") or []):
                    _nm = _st.get("step")
                    _af = _st.get("after")
                    for _bad, _cap in BAD_STEPS:
                        if _nm == _bad and _af and len(_af) == 3:
                            if float(_af[1]) > _cap:
                                _contaminated = True
                                _contaminated_reason = (
                                    f"{_nm} 平局概率 {_af[1]:.4f} > 上限 {_cap}"
                                )
                                break
                    if _contaminated:
                        break
            except Exception:
                _contaminated = False

            # 命中
            hit = best_sel == actual_idx

            # 比分命中位置（闭环核心）：实际比分在 top_scores 中的排名
            # 1=最可能, 2=次可能, ..., 0=未进候选列表
            top_scores = pred.get("top_scores") or []
            score_rank = 0
            if hs is not None and as_ is not None:
                for _i, _it in enumerate(top_scores):
                    if (isinstance(_it, (list, tuple)) and len(_it) >= 2
                            and int(_it[0]) == hs and int(_it[1]) == as_):
                        score_rank = _i + 1
                        break
            score_top3_hit = 1 <= score_rank <= 3
            score_top5_hit = 1 <= score_rank <= 5
            score_top8_hit = 1 <= score_rank <= 8

            review = MatchReview(
                match_id=pred.get("match_id") or mid,  # 统一用预测完整 match_id（账本幂等键稳定）
                date=date_str,
                chain=self.chain_version,
                league=pred.get("competition", ""),
                actual_idx=actual_idx,
                model_raw=model_raw,
                market_fair=market_fair,
                djyy_prob=djyy_prob,
                djyy_backfilled=djyy_backfilled,
                final_prob=final_prob,
                confidence_tier=tier,
                odds_band=band,
                best_selection=best_sel,
                hit=hit,
                pnl=pred.get("pnl", 0),
                brier_model=brier_score(model_raw, actual_idx) if model_raw else None,
                brier_market=brier_score(market_fair, actual_idx) if market_fair else None,
                brier_djyy=brier_score(djyy_prob, actual_idx) if djyy_prob else None,
                brier_final=brier_score(final_prob, actual_idx),
                home_xg=pred.get("home_xg", 0),
                away_xg=pred.get("away_xg", 0),
                total_goals_actual=hs + as_,
                score_rank=score_rank,
                score_hit=score_rank > 0,
                score_top3_hit=score_top3_hit,
                score_top5_hit=score_top5_hit,
                score_top8_hit=score_top8_hit,
                # 双源比分 + 盘口信号（2026-08-05 结构升级）
                score_djyy_rank=int(pred.get("djyy_score_rank", -1) or -1),
                score_mc_rank=int(pred.get("mc_score_rank", -1) or -1),
                market_signal_hit=pred.get("market_signal_hit"),
                # 分层评价（2026-08-06 借鉴 MBS 方法论）
                log_loss_final=_log_loss(final_prob, actual_idx) if final_prob else None,
                rps_final=_rps(final_prob, actual_idx),
                rps_market=_rps(market_fair, actual_idx),
                rps_model=_rps(model_raw, actual_idx),
                goal_framework_hit=_goal_framework_hit(pred, hs + as_),
                prob_band=_prob_band(max(final_prob) if final_prob else 0),
                freshness_risk=(pred.get("freshness") or {}).get("risk", ""),
                as_of=pred.get("as_of", ""),
                kickoff=pred.get("kickoff", ""),
                # 有效权重 + 融合分支（2026-10-11）：审计链闭合的关键一环。
                # 无此字段时只能看到 model_raw/market_fair/djyy_prob 三路原始值，
                # 但"最终概率 = 三路按什么比例混合"完全不可反推——而名义权重
                # 与实际比例在源缺失时并不相同。
                fusion_effective_weights=pred.get("fusion_effective_weights"),
                fusion_source=pred.get("fusion_source", ""),
                # 下注决策记录（2026-10-11）：让 pnl=0.0 可解释
                odds_used=_odds_used,
                odds_layer=_odds_layer,
                bet_sel=_bet_sel,
                stake_planned=round(_stake_planned, 2),
                gate_blocked=_gate_blocked,
                # 污染判定：融合链把平局概率抬到不合理区间（2026-10-11）。
                # 权威来源是 fusion_trace —— 它记录了每一步对概率的实际改动。
                contaminated=_contaminated,
                contaminated_reason=_contaminated_reason,
            )
            reviews.append(review)

        if not reviews:
            return {"date": date_str, "n_matches": 0, "status": "no_matched"}

        # 追加到账本
        self.ledger.append(reviews)

        # 聚合报告
        report = self._aggregate(date_str, reviews)

        # 写 review.json
        review_path = daily_dir / "review.json"
        review_path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")

        return report

    @staticmethod
    def _build_diagnostics(reviews: list[MatchReview]) -> dict:
        labels = ("home", "draw", "away")
        source_attrs = {
            "final": "final_prob",
            "market": "market_fair",
            "model": "model_raw",
        }
        source_stats = {}
        confusion = {}
        for source, attr in source_attrs.items():
            pairs = [
                (getattr(r, attr), r.actual_idx)
                for r in reviews
                if _argmax3(getattr(r, attr)) is not None
            ]
            hits = sum(_argmax3(probs) == actual for probs, actual in pairs)
            top_probs = [max(float(v) for v in probs[:3]) for probs, _ in pairs]
            n = len(pairs)
            source_stats[source] = {
                "n": n,
                "hits": hits,
                "hit_rate": round(hits / n, 4) if n else None,
                "expected_hits": round(sum(top_probs), 4) if n else None,
                "tail_prob_le_observed": (
                    round(_poisson_binomial_prob_le(top_probs, hits), 6)
                    if n else None
                ),
            }
            matrix = {pred: {actual: 0 for actual in labels} for pred in labels}
            for probs, actual in pairs:
                matrix[labels[_argmax3(probs)]][labels[actual]] += 1
            confusion[source] = matrix

        market_pairs = [
            (_argmax3(r.final_prob), _argmax3(r.market_fair))
            for r in reviews
            if _argmax3(r.final_prob) is not None and _argmax3(r.market_fair) is not None
        ]
        agreements = sum(a == b for a, b in market_pairs)

        weight_rows = [
            r.fusion_effective_weights
            for r in reviews
            if isinstance(r.fusion_effective_weights, dict)
        ]
        avg_weights = {
            key: round(sum(float(w.get(key, 0.0)) for w in weight_rows) / len(weight_rows), 4)
            for key in ("model", "market", "djyy")
        } if weight_rows else {"model": None, "market": None, "djyy": None}

        return {
            "source_direction": source_stats,
            "direction_confusion": confusion,
            "market_agreement": {
                "n": len(market_pairs),
                "agreements": agreements,
                "rate": round(agreements / len(market_pairs), 4) if market_pairs else None,
            },
            "effective_weights": {
                "n": len(weight_rows),
                "average": avg_weights,
                "market_dominant_n": sum(float(w.get("market", 0.0)) >= 0.8 for w in weight_rows),
                "model_dominant_n": sum(float(w.get("model", 0.0)) >= 0.5 for w in weight_rows),
                "djyy_active_n": sum(float(w.get("djyy", 0.0)) > 0.0 for w in weight_rows),
            },
            "tail_probability_assumption": "independent Bernoulli using each source's top probability",
        }

    def _aggregate(self, date_str: str, reviews: list[MatchReview]) -> dict:
        """聚合统计"""
        n = len(reviews)
        hits = sum(1 for r in reviews if r.hit)

        # per-source 平均 Brier
        def _avg_brier(attr):
            vals = [getattr(r, attr) for r in reviews if getattr(r, attr) is not None]
            return round(sum(vals) / len(vals), 4) if vals else None

        source_brier = {
            "model": _avg_brier("brier_model"),
            "market": _avg_brier("brier_market"),
            "djyy": _avg_brier("brier_djyy"),
            "final": _avg_brier("brier_final"),
        }

        # 分维度命中率
        by_league = self._group_stats(reviews, "league")
        by_tier = self._group_stats(reviews, "confidence_tier")
        by_band = self._group_stats(reviews, "odds_band")

        # 比分命中分层（2026-08-05 闭环：推荐前三→前5的实证依据）
        # 注意 top1/3/5/8 是嵌套包含关系，命中 top1 也同时命中 top3/5/8
        score_stats = {
            "top1": sum(1 for r in reviews if r.score_rank == 1),
            "top3": sum(1 for r in reviews if r.score_top3_hit),
            "top5": sum(1 for r in reviews if r.score_top5_hit),
            "top8": sum(1 for r in reviews if r.score_top8_hit),
            "any": sum(1 for r in reviews if r.score_hit),
        }
        score_rank_hist = {}  # 命中位置分布: {1: n, 2: n, ...}
        for r in reviews:
            if r.score_rank > 0:
                score_rank_hist[r.score_rank] = score_rank_hist.get(r.score_rank, 0) + 1

        # 双源比分命中（2026-08-05）：DJYY vs MC 谁更准 → 数据决定融合权重
        def _src_hit(attr):
            items = [r for r in reviews if getattr(r, attr, -1) >= 0]
            return {"n": len(items), "hits": sum(1 for r in items if 1 <= getattr(r, attr) <= 5)}

        score_source_stats = {
            "djyy": _src_hit("score_djyy_rank"),
            "mc": _src_hit("score_mc_rank"),
        }
        # 盘口信号命中（累积验证盘口信号有效性）
        msig_items = [r for r in reviews if r.market_signal_hit is not None]
        market_signal_stats = {
            "n": len(msig_items),
            "hits": sum(1 for r in msig_items if r.market_signal_hit),
        }

        # 分层评价（2026-08-06 借鉴 MBS 8/3 批次自检）：结果/进球框架/比分 分开统计
        # LogLoss 概率质量（主指标，不随命中次数波动）
        _ll = [r.log_loss_final for r in reviews if r.log_loss_final is not None]
        # 进球框架命中（预测 Over2.5 方向 vs 实际总进球）
        _gf = [r for r in reviews if r.goal_framework_hit is not None]
        # 概率分段（MBS 实证 50-60% 段最危险 → 单独跟踪）
        _bands: dict[str, dict] = {}
        for r in reviews:
            if not r.prob_band:
                continue
            b = _bands.setdefault(r.prob_band, {"n": 0, "hits": 0})
            b["n"] += 1
            if r.hit:
                b["hits"] += 1
        # 新鲜度风险分层（验证护栏有效性）
        _fresh_groups: dict[str, dict] = {}
        for r in reviews:
            if not r.freshness_risk:
                continue
            g = _fresh_groups.setdefault(r.freshness_risk, {"n": 0, "hits": 0})
            g["n"] += 1
            if r.hit:
                g["hits"] += 1

        layered = {
            "log_loss_final": round(sum(_ll) / len(_ll), 4) if _ll else None,
            # RPS（2026-08-29）：新账本记录 rps_* 字段，老账本即时算
            "rps_final": round(sum(rps for r in reviews if (rps := getattr(r, "rps_final", None)) is not None)
                               / max(1, len([1 for r in reviews if getattr(r, "rps_final", None) is not None])), 4),
            "rps_market": round(sum(rps for r in reviews if (rps := getattr(r, "rps_market", None)) is not None)
                                / max(1, len([1 for r in reviews if getattr(r, "rps_market", None) is not None])), 4),
            "goal_framework": {
                "n": len(_gf),
                "hits": sum(1 for r in _gf if r.goal_framework_hit),
            },
            "prob_bands": {
                k: {"n": v["n"], "hit_rate": round(v["hits"] / v["n"], 4)}
                for k, v in sorted(_bands.items())
            },
            "freshness_groups": {
                k: {"n": v["n"], "hit_rate": round(v["hits"] / v["n"], 4)}
                for k, v in sorted(_fresh_groups.items())
            },
        }

        # 偏差检测
        biases = self._detect_biases(reviews)

        report = {
            "date": date_str,
            "n_matches": n,
            "hit_rate": round(hits / n, 4),
            "hits": hits,
            "source_brier": source_brier,
            "diagnostics": self._build_diagnostics(reviews),
            "by_league": by_league,
            "by_confidence_tier": by_tier,
            "by_odds_band": by_band,
            "score_stats": score_stats,
            "score_rank_hist": score_rank_hist,
            "score_source_stats": score_source_stats,
            "market_signal_stats": market_signal_stats,
            "layered": layered,
            "biases": [asdict(b) for b in biases],
            "total_pnl": round(sum(r.pnl for r in reviews), 2),
            "generated_at": datetime.now().isoformat(),
        }

        # SHA-256
        report["sha256"] = hashlib.sha256(
            json.dumps(report, sort_keys=True, ensure_ascii=False).encode()
        ).hexdigest()[:32]

        return report

    def _group_stats(self, reviews: list[MatchReview], attr: str) -> dict:
        """按某维度分组统计命中率+Brier+Wilson"""
        groups: dict[str, list] = {}
        for r in reviews:
            key = getattr(r, attr)
            groups.setdefault(key, []).append(r)

        result = {}
        for key, items in groups.items():
            n = len(items)
            hits = sum(1 for r in items if r.hit)
            briers = [r.brier_final for r in items]
            result[key] = {
                "n": n,
                "hit_rate": round(hits / n, 4),
                "wilson_lower": round(wilson_lower(hits, n), 4),
                "avg_brier": round(sum(briers) / n, 4),
            }
        return result

    def _detect_biases(self, reviews: list[MatchReview]) -> list[BiasFlag]:
        """检测系统偏差: 预测概率 vs 实际频率"""
        flags = []
        min_n = self.cfg.get("bias_min_samples", 5)
        gap_threshold = self.cfg.get("bias_gap_threshold", 0.10)

        # 按联赛检测主胜高估/低估
        leagues: dict[str, list] = {}
        for r in reviews:
            leagues.setdefault(r.league, []).append(r)

        for league, items in leagues.items():
            if len(items) < min_n:
                continue
            # 主胜: 预测平均 vs 实际频率
            pred_home_avg = sum(r.final_prob[0] for r in items) / len(items)
            actual_home_rate = sum(1 for r in items if r.actual_idx == 0) / len(items)
            gap = pred_home_avg - actual_home_rate
            if abs(gap) >= gap_threshold:
                flags.append(BiasFlag(
                    dimension="league",
                    key=league,
                    outcome="home",
                    predicted_avg=round(pred_home_avg, 4),
                    actual_rate=round(actual_home_rate, 4),
                    gap=round(gap, 4),
                    n=len(items),
                    severity="warn" if abs(gap) < 0.20 else "critical",
                    suggested_action="reduce home_adv_weight" if gap > 0 else "increase home_adv_weight",
                ))

        # 全局平局偏差
        pred_draw_avg = sum(r.final_prob[1] for r in reviews) / len(reviews)
        actual_draw_rate = sum(1 for r in reviews if r.actual_idx == 1) / len(reviews)
        draw_gap = pred_draw_avg - actual_draw_rate
        if len(reviews) >= min_n and abs(draw_gap) >= gap_threshold:
            flags.append(BiasFlag(
                dimension="outcome",
                key="all",
                outcome="draw",
                predicted_avg=round(pred_draw_avg, 4),
                actual_rate=round(actual_draw_rate, 4),
                gap=round(draw_gap, 4),
                n=len(reviews),
                severity="warn",
                suggested_action="increase market_weight (trust market on draws)" if draw_gap > 0 else "reduce draw_bias",
            ))

        return flags

    @staticmethod
    def _odds_band(odds: float) -> str:
        # 2026-10-11：口径统一到 engine/odds_bands.py（单一真源）。
        # 旧实现分 1.5-2.0 / 2.0-3.0，与下注闸门边界 1.8 和 ev_report 的
        # L1-L5 都不一致 —— 账本的 1.5-2.0 桶横跨闸门边界，导致
        # "odds 1.8-2.2 系统性亏损" 这类结论在账本里结构性不可见。
        # 保留本方法名与返回类型语义，仅改分层边界。
        from engine.odds_bands import layer_of
        return layer_of(odds)

    @staticmethod
    def _load_json(path: Path, default):
        if path.exists():
            try:
                return json.loads(path.read_text(encoding="utf-8"))
            except Exception:
                pass
        return default


class BiasDetector:
    """从滚动账本检测系统偏差 (用于联赛优化器先验提示)"""

    def __init__(self, ledger: ReviewLedger, config: dict | None = None):
        self.ledger = ledger
        self.cfg = config or {}

    def scan(self, window_matches: int = 200) -> list[BiasFlag]:
        """扫描最近 window_matches 场的系统偏差"""
        reviews = self.ledger.load_window(n_matches=window_matches)
        if len(reviews) < self.cfg.get("bias_min_samples", 10):
            return []

        reviewer = PostMatchReviewer(Path("."), self.cfg)
        return reviewer._detect_biases(reviews)
