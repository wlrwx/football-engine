#!/usr/bin/env python3
"""NJStats 新版整站数据纯 API 只读客户端（openApi protobuf 协议）。

依赖 scripts/njstats_api_login.py 获取 Bearer JWT（默认自动续期/登录；
也支持 --anon 匿名探测公开免费接口）。

已实测免费可用接口：
  - intel   (modId=2002/0 + 1008/0): 赛前结构化情报（伤停/停赛/复出/教练）+ 伤停计数
  - matches (modId=2000/1):          赛程 + xG/xGA + 主客多家机构（含平博）初即赔率
  - lottery (modId=1004/0, 1004/1):  竞彩足球全玩法官方赔率（spf/rq/bf/jq/bqc）+ 赛后可见概率
  - leagues (modId=2001/2):          134 联赛赛季信息与主场优势统计

边界声明：
  - 纯只读查询工具：不写 review_ledger.jsonl、不改模型/融合/策略权重、不绕过会员墙。
  - 输出均为 UTF-8 JSON。

用法：
  python scripts/njstats_site_api.py intel
  python scripts/njstats_site_api.py matches [--page-size 50]
  python scripts/njstats_site_api.py lottery [--date 2026-12-30]
  python scripts/njstats_site_api.py leagues
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import requests

SCRIPTS_DIR = Path(__file__).resolve().parent
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import njstats_api_login as al  # noqa: E402
from njstats_api_submit import API, PROXY, _field, _field_v, decode_msg  # noqa: E402

MOD_LOTTERY = 1004
MSG_LOTTERY_DATES = 0
MSG_LOTTERY_LIST = 1
LOTTERY_TYPE_JC = 1

MOD_INTELLIGENCE = 1008
MSG_INTEL_LIST = 1

MOD_OLD_MATCH = 2000
MSG_MATCH_LIST = 1

MOD_OLD_LEAGUE = 2001
MSG_LEAGUE_LIST = 2

MOD_HOME = 2002
MSG_HOME_ALL = 0


def _s(v: bytes | str) -> str:
    if isinstance(v, bytes):
        return v.decode("utf-8", errors="replace")
    return str(v)


def _rpc(
    mod_id: int,
    msg_id: int,
    params: bytes = b"",
    page: bytes = b"",
    token: str = "",
    timeout: int = 20,
) -> dict:
    headers = {
        "Content-Type": "application/x-protobuf",
        "modId": str(mod_id),
        "msgId": str(msg_id),
        "Origin": "https://www.njstats.cn",
        "Referer": "https://www.njstats.cn/",
        "User-Agent": al.UA,
    }
    if token:
        headers["Authorization"] = f"Bearer {token.strip()}"
    body = al.encode_request_envelope(params=params, page=page)
    r = requests.post(API, headers=headers, data=body, timeout=timeout, proxies=PROXY)
    if not r.ok:
        raise RuntimeError(f"openApi {mod_id}/{msg_id} HTTP {r.status_code}")
    env = al.parse_respond_envelope(r.content)
    if env["code"] != 0:
        raise RuntimeError(f"openApi {mod_id}/{msg_id} code={env['code']} msg={env['msg']}")
    return env


def _to_float(val: str) -> float | None:
    try:
        return float(val)
    except (TypeError, ValueError):
        return None


def decode_home_intel(data: bytes) -> list[dict]:
    """解析 2002/0 (HomeAllInOneRes) 的 field 4 (HomeIntelSection -> HomeIntelMatch[])."""
    out: list[dict] = []
    for fn, k, v in decode_msg(data):
        if fn != 4 or k != "s":
            continue
        for sfn, sk, sv in decode_msg(v):
            if sfn != 1 or sk != "s":
                continue
            item = {
                "oid": "",
                "competition_id": "",
                "league": "",
                "kickoff_ts": "",
                "home": "",
                "away": "",
                "intel_count": 0,
                "side": "",
                "title": "",
                "summary": "",
                "pub_time": "",
            }
            for ifn, ik, iv in decode_msg(sv):
                if ifn == 1 and ik == "s":
                    item["oid"] = _s(iv)
                elif ifn == 2 and ik == "s":
                    item["competition_id"] = _s(iv)
                elif ifn == 3 and ik == "s":
                    item["league"] = _s(iv)
                elif ifn == 4 and ik == "s":
                    item["kickoff_ts"] = _s(iv)
                elif ifn == 5 and ik == "s":
                    item["home"] = _s(iv)
                elif ifn == 6 and ik == "s":
                    item["away"] = _s(iv)
                elif ifn == 9 and ik == "v":
                    item["intel_count"] = int(iv)
                elif ifn == 10 and ik == "s":
                    item["side"] = _s(iv)
                elif ifn == 11 and ik == "s":
                    item["summary"] = _s(iv)
                elif ifn == 12 and ik == "s":
                    item["pub_time"] = _s(iv)
                elif ifn == 13 and ik == "s":
                    item["title"] = _s(iv)
            if item["oid"] or item["title"]:
                out.append(item)
    return out


def decode_injury_counts(data: bytes) -> list[dict]:
    """解析 1008/1 (ResIntelligenceInjuryMsg) 的每场主/客伤停人数与出场占比。"""
    out: list[dict] = []
    for fn, k, sv in decode_msg(data):
        if fn != 1 or k != "s":
            continue
        row = {
            "oid": "",
            "league": "",
            "home": "",
            "away": "",
            "home_injury_count": 0,
            "home_played_rate": 0,
            "away_injury_count": 0,
            "away_played_rate": 0,
        }
        for ifn, ik, iv in decode_msg(sv):
            if ifn == 1 and ik == "s":
                for mfn, mk, mv in decode_msg(iv):
                    if mfn == 1 and mk == "s":
                        row["oid"] = _s(mv)
                    elif mfn == 2 and mk == "s":
                        for lfn, lk, lv in decode_msg(mv):
                            if lfn == 3 and lk == "s":
                                row["league"] = _s(lv)
                    elif mfn == 3 and mk == "s":
                        for tfn, tk, tv in decode_msg(mv):
                            if tfn == 3 and tk == "s":
                                row["home"] = _s(tv)
                    elif mfn == 4 and mk == "s":
                        for tfn, tk, tv in decode_msg(mv):
                            if tfn == 3 and tk == "s":
                                row["away"] = _s(tv)
            elif ifn == 2 and ik == "s":
                for tfn, tk, tv in decode_msg(iv):
                    if tfn == 1 and tk == "v":
                        row["home_injury_count"] = int(tv)
                    elif tfn == 2 and tk == "v":
                        row["home_played_rate"] = int(tv)
            elif ifn == 3 and ik == "s":
                for tfn, tk, tv in decode_msg(iv):
                    if tfn == 1 and tk == "v":
                        row["away_injury_count"] = int(tv)
                    elif tfn == 2 and tk == "v":
                        row["away_played_rate"] = int(tv)
        if row["oid"]:
            out.append(row)
    return out


def decode_lottery_dates(data: bytes) -> dict:
    pages: list[dict] = []
    now_page = ""
    for fn, k, v in decode_msg(data):
        if fn == 1 and k == "s":
            p = {"page": "", "end_time": ""}
            for sfn, sk, sv in decode_msg(v):
                if sfn == 1 and sk == "s":
                    p["page"] = _s(sv)
                elif sfn == 2 and sk == "s":
                    p["end_time"] = _s(sv)
            if p["page"]:
                pages.append(p)
        elif fn == 2 and k == "s":
            now_page = _s(v)
    return {"now_page": now_page, "pages": pages}


def _decode_team_name(raw: bytes) -> str:
    for fn, k, v in decode_msg(raw):
        if fn == 1 and k == "s":
            return _s(v)
    return ""


def decode_lottery_list(data: bytes) -> list[dict]:
    """解析 1004/1 (ResLotteryList -> LotteryInfo[])。"""
    items: list[dict] = []
    for fn, k, v in decode_msg(data):
        if fn != 1 or k != "s":
            continue
        row = {
            "match_id": "",
            "issue": "",
            "issue_num": 0,
            "league": "",
            "home": "",
            "away": "",
            "kickoff_ts": "",
            "match_status": 0,
            "sell_status": 0,
            "vip_lock": False,
            "spf": "",
            "rq": "",
            "bf": "",
            "jq": "",
            "bqc": "",
            "percent_list": [],
        }
        for ifn, ik, iv in decode_msg(v):
            if ifn == 1 and ik == "s":
                row["match_id"] = _s(iv)
            elif ifn == 2 and ik == "s":
                row["issue"] = _s(iv)
            elif ifn == 3 and ik == "s":
                row["league"] = _s(iv)
            elif ifn == 4 and ik == "s":
                row["home"] = _decode_team_name(iv)
            elif ifn == 5 and ik == "s":
                row["away"] = _decode_team_name(iv)
            elif ifn == 6 and ik == "s":
                row["spf"] = _s(iv)
            elif ifn == 7 and ik == "s":
                row["rq"] = _s(iv)
            elif ifn == 8 and ik == "s":
                row["bf"] = _s(iv)
            elif ifn == 9 and ik == "s":
                row["jq"] = _s(iv)
            elif ifn == 10 and ik == "s":
                row["bqc"] = _s(iv)
            elif ifn == 13 and ik == "s":
                row["kickoff_ts"] = _s(iv)
            elif ifn == 14 and ik == "v":
                row["vip_lock"] = bool(iv)
            elif ifn == 15 and ik == "v":
                row["match_status"] = int(iv)
            elif ifn == 16 and ik == "v":
                row["issue_num"] = int(iv)
            elif ifn == 18 and ik == "v":
                row["percent_list"].append(int(iv))
            elif ifn == 20 and ik == "v":
                row["sell_status"] = int(iv)
        if row["match_id"]:
            items.append(row)
    return items


def decode_matches(data: bytes) -> list[dict]:
    """解析 2000/1 赛程与内嵌的 xG/xGA + 多机构初即赔率。"""
    out: list[dict] = []
    for fn, k, v in decode_msg(data):
        if fn != 1 or k != "s":
            continue
        row: dict = {
            "oid": "",
            "league": "",
            "league_en": "",
            "home": "",
            "away": "",
            "status": "",
            "kickoff_ts": "",
            "date": "",
            "xg_home": None,
            "xga_home": None,
            "xg_away": None,
            "xga_away": None,
            "odds": [],
        }
        for ifn, ik, iv in decode_msg(v):
            if ifn == 1 and ik == "s":
                row["oid"] = _s(iv)
            elif ifn == 2 and ik == "s":
                for lfn, lk, lv in decode_msg(iv):
                    if lfn == 2 and lk == "s":
                        row["league_en"] = _s(lv)
                    elif lfn == 3 and lk == "s":
                        row["league"] = _s(lv)
            elif ifn == 3 and ik == "s":
                for tfn, tk, tv in decode_msg(iv):
                    if tfn == 3 and tk == "s":
                        row["home"] = _s(tv)
            elif ifn == 4 and ik == "s":
                for tfn, tk, tv in decode_msg(iv):
                    if tfn == 3 and tk == "s":
                        row["away"] = _s(tv)
            elif ifn == 5 and ik == "s":
                row["status"] = _s(iv)
            elif ifn == 6 and ik == "s":
                row["kickoff_ts"] = _s(iv)
            elif ifn == 8 and ik == "s":
                row["date"] = _s(iv)
            elif ifn == 22 and ik == "s":
                for sfn, sk, sv in decode_msg(iv):
                    if sfn == 5 and sk == "s":
                        row["xg_home"] = _to_float(_s(sv))
                    elif sfn == 6 and sk == "s":
                        row["xga_home"] = _to_float(_s(sv))
                    elif sfn == 10 and sk == "s":
                        row["xg_away"] = _to_float(_s(sv))
                    elif sfn == 11 and sk == "s":
                        row["xga_away"] = _to_float(_s(sv))
            elif ifn == 24 and ik == "s":
                o: dict = {"company": "", "market": "", "vals": [], "changes": []}
                for ofn, ok, ov in decode_msg(iv):
                    if ofn == 2 and ok == "s":
                        o["company"] = _s(ov)
                    elif ofn == 3 and ok == "s":
                        o["market"] = _s(ov)
                    elif ofn == 4 and ok == "s":
                        o["vals"].append(_s(ov))
                    elif ofn == 5 and ok == "s":
                        o["changes"].append(_s(ov))
                if o["company"] and o["market"]:
                    row["odds"].append(o)
        if row["oid"]:
            out.append(row)
    return out


def decode_leagues(data: bytes) -> list[dict]:
    """解析 2001/2 联赛清单与赛季进度。"""
    out: list[dict] = []
    for fn, k, v in decode_msg(data):
        if fn != 1 or k != "s":
            continue
        row = {
            "season_id": "",
            "season": "",
            "league": "",
            "league_en": "",
            "country": "",
            "total_matches": 0,
            "played_matches": 0,
            "progress_pct": 0,
        }
        for ifn, ik, iv in decode_msg(v):
            if ifn == 1 and ik == "s":
                row["season_id"] = _s(iv)
            elif ifn == 2 and ik == "s":
                row["season"] = _s(iv)
            elif ifn == 3 and ik == "s":
                for lfn, lk, lv in decode_msg(iv):
                    if lfn == 2 and lk == "s":
                        row["league_en"] = _s(lv)
                    elif lfn == 3 and lk == "s":
                        row["league"] = _s(lv)
                    elif lfn == 4 and lk == "s":
                        row["country"] = _s(lv)
            elif ifn == 4 and ik == "v":
                row["total_matches"] = int(iv)
            elif ifn == 5 and ik == "v":
                row["played_matches"] = int(iv)
            elif ifn == 6 and ik == "v":
                row["progress_pct"] = int(iv)
        if row["season_id"]:
            out.append(row)
    return out


def _resolve_token(anon: bool = False) -> str:
    if anon:
        return ""
    tok, reason = al.ensure_jwt(min_ttl_h=2.0)
    if not tok:
        raise RuntimeError(f"无法获取 NJStats JWT（reason={reason}）")
    return tok


def fetch_home_intel(token: str | None = None, anon: bool = False) -> dict:
    tok = _resolve_token(anon) if token is None else token
    env_home = _rpc(MOD_HOME, MSG_HOME_ALL, token=tok)
    intel = decode_home_intel(env_home["data"])
    injuries: list[dict] = []
    try:
        env_inj = _rpc(MOD_INTELLIGENCE, MSG_INTEL_LIST, token=tok)
        injuries = decode_injury_counts(env_inj["data"])
    except Exception:
        pass
    return {"intel_count": len(intel), "intel": intel, "injury_count": len(injuries), "injuries": injuries}


def fetch_matches(page: int = 1, page_size: int = 50, token: str | None = None, anon: bool = False) -> dict:
    tok = _resolve_token(anon) if token is None else token
    page_msg = _field_v(1, page) + _field_v(2, page_size)
    env = _rpc(MOD_OLD_MATCH, MSG_MATCH_LIST, page=page_msg, token=tok)
    matches = decode_matches(env["data"])
    return {"count": len(matches), "matches": matches}


def fetch_lottery(date: str | None = None, token: str | None = None, anon: bool = False) -> dict:
    tok = _resolve_token(anon) if token is None else token
    dates_env = _rpc(MOD_LOTTERY, MSG_LOTTERY_DATES, params=_field_v(1, LOTTERY_TYPE_JC), token=tok)
    dates_info = decode_lottery_dates(dates_env["data"])
    target = date or dates_info["now_page"]
    items: list[dict] = []
    if target:
        list_env = _rpc(
            MOD_LOTTERY,
            MSG_LOTTERY_LIST,
            params=_field_v(1, LOTTERY_TYPE_JC) + _field(2, target.encode("utf-8")),
            token=tok,
        )
        items = decode_lottery_list(list_env["data"])
    return {"date": target, "available_dates": dates_info["pages"], "count": len(items), "matches": items}


def fetch_leagues(token: str | None = None, anon: bool = False) -> dict:
    tok = _resolve_token(anon) if token is None else token
    env = _rpc(MOD_OLD_LEAGUE, MSG_LEAGUE_LIST, token=tok)
    leagues = decode_leagues(env["data"])
    return {"count": len(leagues), "leagues": leagues}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="NJStats 整站数据纯 API 只读客户端")
    ap.add_argument("--anon", action="store_true", help="匿名模式（不带 JWT）")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("intel", help="赛前结构化情报 + 伤停计数")
    p_m = sub.add_parser("matches", help="赛程 + xG/xGA + 多机构（含平博）初即赔率")
    p_m.add_argument("--page", type=int, default=1)
    p_m.add_argument("--page-size", type=int, default=50)
    p_l = sub.add_parser("lottery", help="竞彩足球全玩法官方赔率")
    p_l.add_argument("--date", default="", help="YYYY-MM-DD（默认当前期）")
    sub.add_parser("leagues", help="联赛进度与赛季清单")

    args = ap.parse_args(argv)
    try:
        if args.cmd == "intel":
            out = fetch_home_intel(anon=args.anon)
        elif args.cmd == "matches":
            out = fetch_matches(page=args.page, page_size=args.page_size, anon=args.anon)
        elif args.cmd == "lottery":
            out = fetch_lottery(date=args.date or None, anon=args.anon)
        elif args.cmd == "leagues":
            out = fetch_leagues(anon=args.anon)
        else:
            return 1
    except Exception as exc:
        print(json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False))
        return 1
    print(json.dumps({"ok": True, **out}, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    for _stream in (sys.stdout, sys.stderr):
        if hasattr(_stream, "reconfigure"):
            _stream.reconfigure(encoding="utf-8", errors="replace")
    sys.exit(main())
