"""融合后统一后验进球矩阵（Unified Posterior Bivariate Poisson / Dixon-Coles Matrix）。

解决问题：
  1. 1X2 经过市场主导融合（如 93.75% 市场权重），但让球、波胆、总进球、半全场原先仍由
     未融合的原始模型 xG / MC 派生，导致多玩法之间数学分裂、假正 EV 频发。
  2. MonteCarloModel.handicap_smoothing=0.274 将不让球 1X2 胜平负概率直接掺入 ±1/±2 让球概率。
  3. handicap_ev.py 此前从截断的 top_scores（仅前 8 比分，丢掉 3-0/4-0/3-1 等尾部）反推让球，
     深盘概率严重失真。

本模块以融合后的最终 1X2 概率与参考总进球先验为约束，通过 L-BFGS-B 反解唯一一致的
(lambda_h*, lambda_a*) 与完整 11×11 Dixon-Coles 比分联合矩阵，由此单一矩阵解析导出：
  - 精确让球胜平负概率（HHAD，无截断、无错位平滑）
  - 完整总进球分布（TTG 0..7+）
  - 波胆候选（Top-N）及 5×5 前端热力矩阵（0,1,2,3,4+）
  - 双半场泊松卷积半全场分布（HAFU，边际概率与全场自洽）
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any

import numpy as np
from scipy.optimize import minimize


@dataclass
class PosteriorDistribution:
    """单场比赛数学自洽的多玩法后验分布包。"""

    lambda_home: float
    lambda_away: float
    rho: float
    probs_1x2: tuple[float, float, float]
    score_matrix: np.ndarray  # shape (max_goals+1, max_goals+1)
    fit_error: float = 0.0

    def handicap_probs(self, handicap: float) -> dict[str, float]:
        """竞彩让球胜平负精确概率（主队进球 - 客队进球 + handicap）。"""
        n = self.score_matrix.shape[0]
        hg = np.arange(n)[:, None]
        ag = np.arange(n)[None, :]
        margin = (hg - ag) + float(handicap)
        ph = float(self.score_matrix[margin > 1e-9].sum())
        pd = float(self.score_matrix[np.abs(margin) <= 1e-9].sum())
        pa = float(self.score_matrix[margin < -1e-9].sum())
        tot = ph + pd + pa
        if tot <= 0.0:
            return {"home": 1.0 / 3.0, "draw": 1.0 / 3.0, "away": 1.0 / 3.0}
        return {
            "home": round(ph / tot, 4),
            "draw": round(pd / tot, 4),
            "away": round(pa / tot, 4),
        }

    def total_goals_dist(self) -> list[list[Any]]:
        """竞彩总进球分布 [[0, p0], ..., [7, p7plus]]，和为 1。"""
        n = self.score_matrix.shape[0]
        hg = np.arange(n)[:, None]
        ag = np.arange(n)[None, :]
        tot_g = hg + ag
        out: list[list[Any]] = []
        for g in range(7):
            p = float(self.score_matrix[tot_g == g].sum())
            out.append([g, round(p, 4)])
        p7 = float(self.score_matrix[tot_g >= 7].sum())
        out.append([7, round(p7, 4)])
        return out

    def top_scores(self, top_n: int = 12) -> list[list[Any]]:
        """返回概率最高的 top_n 个比分 [[h, a, prob], ...]。"""
        n = self.score_matrix.shape[0]
        items = [
            (i, j, float(self.score_matrix[i, j]))
            for i in range(n)
            for j in range(n)
        ]
        items.sort(key=lambda x: -x[2])
        return [[i, j, round(p, 4)] for i, j, p in items[:top_n]]

    def score_heatmap_5x5(self) -> list[list[float]]:
        """5×5 热力矩阵（行=主队 0,1,2,3,4+；列=客队 0,1,2,3,4+），用于前端可视化。"""
        mat = self.score_matrix
        grid = np.zeros((5, 5), dtype=float)
        for i in range(mat.shape[0]):
            bi = min(i, 4)
            for j in range(mat.shape[1]):
                bj = min(j, 4)
                grid[bi, bj] += float(mat[i, j])
        return [[round(float(grid[r, c]), 4) for c in range(5)] for r in range(5)]

    def htft_probs(self, ht_ratio: float = 0.43) -> dict[str, float]:
        """双半场独立泊松卷积计算半全场（HH/HD/HA/DH/DD/DA/AH/AD/AA）。

        利用泊松可加性：上半场 ~ Poisson(r·λ), 下半场 ~ Poisson((1-r)·λ)，
        保证半全场求和后的全场边际分布与后验 λ 严格自洽。
        """
        r = max(0.30, min(0.55, float(ht_ratio)))
        h1_lam, a1_lam = self.lambda_home * r, self.lambda_away * r
        h2_lam, a2_lam = self.lambda_home * (1.0 - r), self.lambda_away * (1.0 - r)

        n = 7
        k = np.arange(n, dtype=float)
        fact = np.array([math.factorial(int(x)) for x in k], dtype=float)
        p_h1 = np.exp(-h1_lam) * (h1_lam ** k) / fact
        p_a1 = np.exp(-a1_lam) * (a1_lam ** k) / fact
        p_h2 = np.exp(-h2_lam) * (h2_lam ** k) / fact
        p_a2 = np.exp(-a2_lam) * (a2_lam ** k) / fact

        # 上半场净胜球分布 d1 in [-(n-1), n-1]，下半场净胜球分布 d2 in [-(n-1), n-1]
        m1 = np.outer(p_h1, p_a1)
        m2 = np.outer(p_h2, p_a2)
        m1 /= max(1e-12, float(m1.sum()))
        m2 /= max(1e-12, float(m2.sum()))

        offset = n - 1
        d1_dist = np.zeros(2 * offset + 1, dtype=float)
        d2_dist = np.zeros(2 * offset + 1, dtype=float)
        for i in range(n):
            for j in range(n):
                d1_dist[i - j + offset] += m1[i, j]
                d2_dist[i - j + offset] += m2[i, j]

        out = {
            "HH": 0.0, "HD": 0.0, "HA": 0.0,
            "DH": 0.0, "DD": 0.0, "DA": 0.0,
            "AH": 0.0, "AD": 0.0, "AA": 0.0,
        }
        for idx1, p1 in enumerate(d1_dist):
            if p1 <= 0.0:
                continue
            d1 = idx1 - offset
            ht_c = "H" if d1 > 0 else ("D" if d1 == 0 else "A")
            for idx2, p2 in enumerate(d2_dist):
                if p2 <= 0.0:
                    continue
                d_ft = d1 + (idx2 - offset)
                ft_c = "H" if d_ft > 0 else ("D" if d_ft == 0 else "A")
                out[ht_c + ft_c] += float(p1 * p2)

        tot = sum(out.values())
        if tot > 0.0:
            out = {k_: round(v / tot, 4) for k_, v in out.items()}
        return out


def build_dc_matrix(
    lambda_h: float,
    lambda_a: float,
    rho: float = -0.0884,
    max_goals: int = 10,
) -> np.ndarray:
    """构造归一化 Dixon-Coles 联合比分概率矩阵。"""
    n = max_goals + 1
    k = np.arange(n, dtype=float)
    fact = np.array([math.factorial(int(i)) for i in k], dtype=float)
    ph = np.exp(-lambda_h) * (lambda_h ** k) / fact
    pa = np.exp(-lambda_a) * (lambda_a ** k) / fact
    mat = np.outer(ph, pa)
    if rho != 0.0:
        mat[0, 0] *= max(0.0, 1.0 - lambda_h * lambda_a * rho)
        mat[0, 1] *= max(0.0, 1.0 + lambda_h * rho)
        mat[1, 0] *= max(0.0, 1.0 + lambda_a * rho)
        mat[1, 1] *= max(0.0, 1.0 - rho)
    mat = np.maximum(mat, 0.0)
    tot = float(mat.sum())
    if tot > 0.0:
        mat /= tot
    return mat


def _matrix_1x2(mat: np.ndarray) -> tuple[float, float, float]:
    ph = float(np.tril(mat, -1).sum())
    pd = float(np.trace(mat))
    pa = float(np.triu(mat, 1).sum())
    tot = ph + pd + pa
    if tot <= 0.0:
        return (1.0 / 3.0, 1.0 / 3.0, 1.0 / 3.0)
    return (ph / tot, pd / tot, pa / tot)


def invert_posterior_distribution(
    probs_1x2: tuple[float, float, float] | list[float],
    *,
    total_goals_prior: float | None = None,
    rho: float = -0.0884,
    max_goals: int = 10,
    total_prior_weight: float = 0.0025,
) -> PosteriorDistribution:
    """从融合后 1X2 概率（+ 可选总进球先验）反解唯一自洽的 11×11 后验分布。

    Args:
        probs_1x2: 融合后的 (p_home, p_draw, p_away)
        total_goals_prior: 参考总进球（如 Pinnacle 大小球反推总球数或联赛场均进球）
        rho: Dixon-Coles 低比分修正参数
        max_goals: 矩阵截断上限（默认 10，即 11×11）
        total_prior_weight: 总进球先验正则权重（避免平局概率偏低时总球漂移）
    """
    raw = [max(1e-4, float(x)) for x in probs_1x2[:3]]
    s = sum(raw)
    target_h, target_d, target_a = raw[0] / s, raw[1] / s, raw[2] / s

    prior_tot = (
        float(total_goals_prior)
        if (total_goals_prior is not None and math.isfinite(float(total_goals_prior)) and 1.2 <= float(total_goals_prior) <= 4.8)
        else max(1.6, min(3.6, 4.15 - 5.8 * target_d))
    )
    home_share = max(0.15, min(0.85, (target_h + 0.5 * target_d)))
    init_lh = max(0.2, min(4.2, prior_tot * home_share))
    init_la = max(0.2, min(4.2, prior_tot * (1.0 - home_share)))

    w_tot = max(0.0, float(total_prior_weight))

    def _obj(x: np.ndarray) -> float:
        lh = math.exp(float(x[0]))
        la = math.exp(float(x[1]))
        mat = build_dc_matrix(lh, la, rho=rho, max_goals=max_goals)
        ph, pd, pa = _matrix_1x2(mat)
        err = (ph - target_h) ** 2 + (pd - target_d) ** 2 + (pa - target_a) ** 2
        if w_tot > 0.0:
            err += w_tot * ((lh + la - prior_tot) ** 2)
        return err

    x0 = np.array([math.log(init_lh), math.log(init_la)], dtype=float)
    bounds = [(math.log(0.15), math.log(4.5)), (math.log(0.15), math.log(4.5))]
    res = minimize(_obj, x0, method="L-BFGS-B", bounds=bounds, options={"maxiter": 80})
    opt = res.x if (res is not None and res.x is not None) else x0
    lh = max(0.15, min(4.5, math.exp(float(opt[0]))))
    la = max(0.15, min(4.5, math.exp(float(opt[1]))))
    mat = build_dc_matrix(lh, la, rho=rho, max_goals=max_goals)
    fit_h, fit_d, fit_a = _matrix_1x2(mat)
    fit_err = math.sqrt((fit_h - target_h) ** 2 + (fit_d - target_d) ** 2 + (fit_a - target_a) ** 2)

    return PosteriorDistribution(
        lambda_home=round(lh, 3),
        lambda_away=round(la, 3),
        rho=float(rho),
        probs_1x2=(round(fit_h, 4), round(fit_d, 4), round(fit_a, 4)),
        score_matrix=mat,
        fit_error=round(fit_err, 5),
    )
