#!/usr/bin/env python3
"""一次性播种登录：弹出真浏览器窗口 → 用户手工登录 njstats.cn → 保存登录态。

保存两样东西：
  · JWT（localStorage 的 token）→ ~/.football-engine/njstats_jwt，duty 下单/取数直接用；
  · SESSION cookie（若站点给了）→ ~/.football-engine/njstats_session.json，供无头 mint 续期用。

2026-11-09 修：旧版只靠 `/api/user/current` 判成功、且只存 SESSION。厂商那个端点
5xx 时（11-04→07、11-09 都挂过），用户明明登录成功、token 已写进 localStorage，
脚本却永远判不了成功、又因抓不到 SESSION 一直空转到超时——表现为「登录后跳空白页、
没返回成功」。现在优先读 localStorage 的 token（登录成功前端必写，不依赖那个端点），
拿到就存 JWT；SESSION 有则一并存、没有也不阻塞。

用法：./.venv/bin/python3 scripts/njstats_seed_login.py   （5 分钟窗口内完成登录）
"""
from __future__ import annotations

import base64
import json
import re
import sys
import time
from pathlib import Path
from urllib.parse import urlsplit

HOME = Path.home()
PROFILE = HOME / ".football-engine" / "pwprofile"
OUT = HOME / ".football-engine" / "njstats_session.json"
JWT_FILE = HOME / ".football-engine" / "njstats_jwt"
HEALTH = HOME / ".football-engine" / "njstats_session_health.json"
BASE = "https://www.njstats.cn"
# 登录/取数的真端点：protobuf 信封（modId/msgId），不是 REST。_on_response 靠它认响应。
RPC_PATH = "/njserver/openApi/"


def _jwt_from_body(text: str) -> str | None:
    """从登录响应 JSON 里递归找第一枚像 JWT 的字符串（eyJ 前缀即可信凭据特征）。

    为什么要这层兜底（2026-11-22 实测）：登录接口已发回成功，但前端跳转撞上
    厂商 /api/user/* 502 白屏，localStorage 永远写不上 token——只轮询页面的
    老实现只能干等超时。响应体不依赖前端状态，拿到即存。
    """
    import json as _json

    try:
        node = _json.loads(text)
    except ValueError:
        return None
    stack = [node]
    while stack:
        cur = stack.pop()
        if isinstance(cur, dict):
            stack.extend(cur.values())
        elif isinstance(cur, list):
            stack.extend(cur)
        elif isinstance(cur, str) and cur.startswith("eyJ") and cur.count(".") == 2 and len(cur) > 40:
            return cur
    return None


def _looks_like_jwt(tok) -> bool:
    """三段式 + payload 能解出带 exp 的 JSON，才算真凭据。

    新写的 token 是要落进 `njstats_jwt` 被 duty 直接当凭据用的，宁可不存也别存
    进一坨碰巧以 eyJ 开头的字符串（protobuf 里什么字节都可能出现）。
    """
    if not isinstance(tok, str) or not tok.startswith("eyJ") or tok.count(".") != 2 or len(tok) < 40:
        return False
    payload = tok.split(".")[1]
    try:
        claims = json.loads(base64.urlsafe_b64decode(payload + "=" * (-len(payload) % 4)))
    except Exception:  # noqa: BLE001 - 非法 base64/JSON 一律不当凭据
        return False
    return isinstance(claims, dict) and bool(claims.get("exp"))


# protobuf 响应是二进制，JWT 以明文标量夹在里面，按字节扫比先猜协议稳。
_JWT_BYTES_RE = re.compile(rb"eyJ[A-Za-z0-9_\-]{5,}\.[A-Za-z0-9_\-]{5,}\.[A-Za-z0-9_\-]{5,}")


def _jwt_from_rpc_body(raw: bytes) -> str | None:
    """从登录 RPC（`/njserver/openApi/`，protobuf）响应体里抠出 JWT。

    2026-12-23 实测形状：登录接口本身是好的、前端也确实拿到了 token 并写进
    localStorage（profile 里留下了 iat=11:18 的新 JWT，账号 id 与仓库在用那枚一致），
    但前端随即跳转撞上厂商 /api/user/* 502 → 停在错误页。于是两条旧兜底全失效：
    响应嗅探只认 `/api/user/` 的 JSON（真响应走 openApi 的 protobuf），
    轮询 localStorage 又读的是错误页的 origin（读到空）。用户看到的就是
    「我能登录，但白屏、脚本没保存」。
    """
    if not raw:
        return None
    best: str | None = None
    for m in _JWT_BYTES_RE.finditer(raw):
        cand = m.group().decode("ascii", "ignore")
        if _looks_like_jwt(cand) and (best is None or len(cand) > len(best)):
            best = cand
    return best


def _is_site_origin(url: str) -> bool:
    """只认站点自己的 origin（njstats.cn 及其子域）。

    按子串匹配会把 njstats.news 这类同名字串当成自己人，把别人 origin 上的
    字符串当凭据存下去。
    """
    try:
        host = (urlsplit(url or "").hostname or "").lower()
    except ValueError:
        return False
    return host == "njstats.cn" or host.endswith(".njstats.cn")


def _storage_tokens(ctx) -> list[str]:
    """列出站点 origin 的 localStorage 里所有像 JWT 的值。

    读的是 context 而不是当前页：登录后页面可能已经跳到厂商 502 的错误页，
    那上面 `localStorage.getItem('token')` 恒为空，而 token 其实写在站点 origin 上。
    站点前端写过 token / auth_token / njstats_token 三种键名，所以按值形状认，
    不钉键名。拿不到 storage_state（旧版 playwright）就当没有，不报错。
    """
    out: list[str] = []
    try:
        state = ctx.storage_state()
    except Exception:  # noqa: BLE001 - 兜底数据源，读不到就退回原有两条路
        return out
    for origin in (state or {}).get("origins", []) or []:
        if not _is_site_origin(origin.get("origin") or ""):
            continue
        for item in origin.get("localStorage", []) or []:
            val = (item.get("value") or "").strip()
            if _looks_like_jwt(val) and val not in out:
                out.append(val)
    return out


def _fresh_token(ctx, stale: set[str] | None) -> str | None:
    """本次登录新写上的 token：排除 profile 里本来就在的那些。

    只清 localStorage 的 `token` 键不够——上次登录留下的未过期旧 token 可能以
    别的键名、或其它 origin 躺在同一个 persistent profile 里（2026-12-23 实测有一枚
    iat=12-20 的）。不分新旧就把它们存下去，会把旧凭据当本次播种成果上报。
    """
    skip = stale or set()
    return next((t for t in _storage_tokens(ctx) if t not in skip), None)


def _read_token(page) -> str | None:
    """先读 localStorage（不依赖厂商端点），读不到再退回 /api/user/current。"""
    try:
        tok = page.evaluate("() => localStorage.getItem('token')")
        if tok:
            return tok
    except Exception:
        pass
    try:
        return page.evaluate("""async () => {
          const r = await fetch('/api/user/current',{credentials:'include',cache:'no-store'});
          if (r.status !== 200) return null;
          const d = await r.json(); return d?.data?.token || null;
        }""")
    except Exception:
        return None


def _save(ctx, tok: str) -> bool:
    """存 JWT（必存）+ SESSION（有则存），并把健康状态置回 ok。返回是否拿到了 SESSION。"""
    JWT_FILE.write_text(tok.strip(), encoding="utf-8")
    JWT_FILE.chmod(0o600)
    cookies = {c["name"]: c["value"] for c in ctx.cookies([BASE])
               if c["domain"].endswith("njstats.cn")}
    # 播种成功 = 登录态全新，把摘要的「登录态将失效」预警立刻清掉；
    # 不等下一次无头续期才恢复，否则手工播种后红线还会挂着误导人。
    try:
        HEALTH.write_text(json.dumps(
            {"result": "ok", "at": time.strftime("%Y-%m-%d %H:%M:%S"),
             "detail": "人工播种"}, ensure_ascii=False), encoding="utf-8")
        HEALTH.chmod(0o600)
    except OSError:
        pass
    if cookies.get("SESSION"):
        OUT.write_text(json.dumps({"SESSION": cookies["SESSION"],
                                   "seeded_at": time.strftime("%F %T")}), encoding="utf-8")
        OUT.chmod(0o600)
        return True
    return False


def main() -> int:
    # playwright 只在本机播种时用，CI 不装它；延迟导入，_read_token/_save 才能被 CI 真跑。
    from playwright.sync_api import sync_playwright

    PROFILE.mkdir(parents=True, exist_ok=True)
    with sync_playwright() as pw:
        ctx = pw.chromium.launch_persistent_context(str(PROFILE), headless=False, viewport={"width": 1100, "height": 800},
                                                   args=["--no-proxy-server"])
        page = ctx.pages[0] if ctx.pages else ctx.new_page()
        page.goto(BASE + "/login", wait_until="domcontentloaded")
        # 2026-11-22 实测修复：登录页默认是「邮箱验证码」模式，DOM 里没有密码框，
        # 用户输不进去、脚本也等不到 token——「登录了却白屏/超时」的真根因
        # （厂商登录接口本身一直是好的）。必须先点「密码登录」切换模式。
        try:
            switch = page.get_by_text("密码登录", exact=False).first
            if switch.count():
                switch.click()
        except Exception:  # noqa: BLE001  模式切换失败不致命：用户仍可手动点
            pass
        # 清掉残留 token：之后凡是读到 token，必然是这次新登录写进去的，
        # 不会把上一轮的旧 token 误当成「已登录」。
        try:
            page.evaluate("() => localStorage.removeItem('token')")
        except Exception:
            pass
        print("浏览器已弹出（已自动切到密码登录模式）：请输入邮箱+密码完成登录，"
              "成功后本窗口自动关闭并保存（最长 5 分钟）")
        # 白屏兜底：登录/换发接口的响应体里只要有 JWT 就直接截获，
        # 不依赖前端把 token 写进 localStorage（2026-11-22 实测白屏形状）。
        # 2026-12-23 补：真登录响应走 /njserver/openApi/ 的 protobuf，不是 /api/user/ 的 JSON。
        captured: dict = {}

        def _on_response(resp):
            try:
                if captured.get("tok") or resp.status != 200:
                    return
                if "/api/user/" in resp.url:
                    tok = _jwt_from_body(resp.text())
                elif RPC_PATH in resp.url:
                    tok = _jwt_from_rpc_body(resp.body())
                else:
                    return
                if tok:
                    captured["tok"] = tok
            except Exception:
                pass  # 导航后 body 读不到是常态，还有 localStorage / storage_state 兜底
        page.on("response", _on_response)
        # 上面刚清过 localStorage 的 token，但 profile 里可能还躺着上一次登录的
        # **未过期**旧 token（本次实测就有一枚 iat=12-20 的）。先把它们记下来，
        # 只认这之后新出现的值，否则会把三天前的旧 token 当成本次登录成功存下去。
        stale = set(_storage_tokens(ctx))
        deadline = time.time() + 300
        while time.time() < deadline:
            tok = captured.get("tok") or _read_token(page)
            if not tok:
                tok = _fresh_token(ctx, stale)
            if tok:
                has_session = _save(ctx, tok)
                print("✅ JWT 已保存 →", JWT_FILE)
                if has_session:
                    print("✅ SESSION cookie 已保存 →", OUT)
                else:
                    print("ℹ 站点未给 SESSION cookie（不影响，duty 直接用 JWT）")
                ctx.close()
                return 0
            time.sleep(2)
        print("超时未完成登录，未保存")
        ctx.close()
        return 1


if __name__ == "__main__":
    sys.exit(main())
