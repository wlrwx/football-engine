#!/usr/bin/env python3
"""NJStats 新版纯 API 登录与 JWT 续期客户端（openApi protobuf 协议）。

协议来源：前端 `auth-store` 逆向（POST https://www.njstats.cn/njserver/openApi/）：
  - 请求信封 Request: {1: params(bytes), 2: page(message Page)}
  - 响应信封 Respond: {1: code(int32), 2: msg(string), 5: data(bytes)}
  - 网页登录: modId=0 (MI_LOGIN), msgId=15 (LMI_WEB_LOGIN)
      ReqWebLogin: {1: account, 2: pwd, 3: captchaId, 4: captcha}
      ResLogin:    {1: token(JWT), 2: role, 3: account, 4: name}
  - JWT 续期: modId=0 (MI_LOGIN), msgId=3 (LMI_RELOAD)
      ResReloadToken: {1: token(JWT)}
  - 用户信息: modId=1021 (MI_USER), msgId=0 (UMI_info)
      ResUserInfo: {1: UserInfo{1: accountId, 2: userName, 3: name, 4: vipLevel, 5: expireTime}}

安全与合规边界：
  - 凭据优先读环境变量 NJSTATS_ACCOUNT / NJSTATS_PASSWORD，其次读仓库外
    ~/.football-engine/njstats_account（0600，两行：账号、密码）。
  - 绝不在日志、异常或 stdout 打印密码或 JWT 明文。
  - 遇 code in (4201, 4202) 验证码风控时立刻停止并返回 kind="captcha" / exit 21，
    绝不尝试识别或绕过验证码。

用法：
  python scripts/njstats_api_login.py login [--push-secret]
  python scripts/njstats_api_login.py check
  python scripts/njstats_api_login.py ensure [--min-ttl-h 4]
"""
from __future__ import annotations

import argparse
import base64
import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path

import requests

ROOT = Path(__file__).resolve().parent.parent
SCRIPTS_DIR = Path(__file__).resolve().parent
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

from njstats_api_submit import API, PROXY, _field, decode_msg  # noqa: E402

HOME = Path.home()
FE_DIR = HOME / ".football-engine"
CREDS_FILE = FE_DIR / "njstats_account"
JWT_FILE = FE_DIR / "njstats_jwt"
HEALTH_FILE = FE_DIR / "njstats_session_health.json"

UA = "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"

MOD_LOGIN = 0
MSG_RELOAD = 3
MSG_WEB_LOGIN = 15

MOD_USER = 1021
MSG_USER_INFO = 0

CAPTCHA_CODES = frozenset({4201, 4202})
RATE_LIMIT_CODE = 4290

PHONE_RE = re.compile(r"^1\d{10}$")

RC_OK = 0
RC_AUTH_ERR = 1
RC_TRANSIENT = 2
RC_CAPTCHA = 21


def _valid_account(acct: str) -> bool:
    s = acct.strip()
    return bool(s) and (bool(PHONE_RE.match(s)) or ("@" in s and "." in s.split("@", 1)[-1]))


def read_account_creds(creds_file: Path = CREDS_FILE) -> tuple[str, str] | None:
    """读取凭据（优先环境变量，其次仓库外文件）；绝不把凭据写进异常。"""
    env_acct = (os.environ.get("NJSTATS_ACCOUNT") or "").strip()
    env_pwd = os.environ.get("NJSTATS_PASSWORD") or ""
    if env_acct and env_pwd:
        return (env_acct, env_pwd) if _valid_account(env_acct) else None
    try:
        lines = creds_file.read_text(encoding="utf-8").splitlines()
    except OSError:
        return None
    if len(lines) < 2:
        return None
    acct = lines[0].strip()
    pwd = lines[1]
    if not _valid_account(acct) or not pwd.strip():
        return None
    return acct, pwd


def mask_account(acct: str) -> str:
    s = (acct or "").strip()
    if PHONE_RE.match(s):
        return f"{s[:3]}****{s[-4:]}"
    if "@" in s:
        left, right = s.split("@", 1)
        return f"{left[:2]}***@{right}"
    return "***" if s else ""


def encode_request_envelope(params: bytes = b"", page: bytes = b"") -> bytes:
    out = b""
    if params:
        out += _field(1, params)
    if page:
        out += _field(2, page)
    return out


def parse_respond_envelope(buf: bytes) -> dict:
    code = 0
    msg = ""
    data = b""
    for fn, kind, val in decode_msg(buf):
        if fn == 1 and kind == "v":
            code = int(val)
        elif fn == 2 and kind == "s":
            msg = val.decode("utf-8", errors="replace")
        elif fn == 5 and kind == "s":
            data = val
    return {"code": code, "msg": msg, "data": data}


def encode_web_login(account: str, pwd: str) -> bytes:
    return _field(1, account.encode("utf-8")) + _field(2, pwd.encode("utf-8"))


def decode_res_login(data: bytes) -> dict:
    out = {"token": "", "role": 0, "account": "", "name": ""}
    for fn, kind, val in decode_msg(data):
        if fn == 1 and kind == "s":
            out["token"] = val.decode("utf-8", errors="replace").strip()
        elif fn == 2 and kind == "v":
            out["role"] = int(val)
        elif fn == 3 and kind == "s":
            out["account"] = val.decode("utf-8", errors="replace")
        elif fn == 4 and kind == "s":
            out["name"] = val.decode("utf-8", errors="replace")
    return out


def decode_res_reload(data: bytes) -> str:
    for fn, kind, val in decode_msg(data):
        if fn == 1 and kind == "s":
            return val.decode("utf-8", errors="replace").strip()
    return ""


def decode_user_info(data: bytes) -> dict:
    info_raw = b""
    for fn, kind, val in decode_msg(data):
        if fn == 1 and kind == "s":
            info_raw = val
            break
    out = {"account_id": 0, "user_name": "", "name": "", "vip_level": 0, "expire_time": ""}
    for fn, kind, val in decode_msg(info_raw):
        if fn == 1 and kind == "v":
            out["account_id"] = int(val)
        elif fn == 2 and kind == "s":
            out["user_name"] = val.decode("utf-8", errors="replace")
        elif fn == 3 and kind == "s":
            out["name"] = val.decode("utf-8", errors="replace")
        elif fn == 4 and kind == "v":
            out["vip_level"] = int(val)
        elif fn == 5 and kind == "s":
            out["expire_time"] = val.decode("utf-8", errors="replace")
    return out


def decode_jwt_meta(token: str, now_ts: float | None = None) -> dict:
    """仅解码 JWT payload 元信息（绝不返回 token 原文）。"""
    parts = (token or "").strip().split(".")
    if len(parts) != 3:
        return {"valid_shape": False, "exp": None, "iat": None, "id": None, "role": None, "ttl_h": None}
    b64 = parts[1] + "=" * (-len(parts[1]) % 4)
    try:
        payload = json.loads(base64.urlsafe_b64decode(b64).decode("utf-8"))
    except Exception:
        return {"valid_shape": False, "exp": None, "iat": None, "id": None, "role": None, "ttl_h": None}
    if not isinstance(payload, dict):
        return {"valid_shape": False, "exp": None, "iat": None, "id": None, "role": None, "ttl_h": None}
    exp = payload.get("exp")
    now_v = time.time() if now_ts is None else now_ts
    ttl_h = (float(exp) - now_v) / 3600.0 if isinstance(exp, (int, float)) else None
    return {
        "valid_shape": True,
        "exp": exp,
        "iat": payload.get("iat"),
        "id": payload.get("id"),
        "role": payload.get("role"),
        "ttl_h": round(ttl_h, 2) if ttl_h is not None else None,
    }


def _rpc_post(
    mod_id: int,
    msg_id: int,
    params: bytes = b"",
    token: str = "",
    timeout: int = 20,
    proxies: dict | None = None,
) -> tuple[int, dict, str]:
    headers = {
        "Content-Type": "application/x-protobuf",
        "modId": str(mod_id),
        "msgId": str(msg_id),
        "Origin": "https://www.njstats.cn",
        "Referer": "https://www.njstats.cn/",
        "User-Agent": UA,
    }
    if token:
        headers["Authorization"] = f"Bearer {token.strip()}"
    body = encode_request_envelope(params=params)
    try:
        r = requests.post(
            API,
            headers=headers,
            data=body,
            timeout=timeout,
            proxies=PROXY if proxies is None else proxies,
        )
    except requests.RequestException as exc:
        return 0, {"code": 0, "msg": type(exc).__name__, "data": b""}, "network"
    if 500 <= r.status_code < 600:
        return r.status_code, {"code": r.status_code, "msg": f"HTTP {r.status_code}", "data": b""}, "server"
    if r.status_code == 429:
        return 429, parse_respond_envelope(r.content), "rate_limit"
    if r.status_code == 401:
        return 401, parse_respond_envelope(r.content), "auth_error"
    ct = (r.headers.get("content-type") or "").lower()
    if "text/html" in ct:
        return r.status_code, {"code": r.status_code, "msg": "unexpected_html", "data": b""}, "server"
    if not r.ok:
        return r.status_code, parse_respond_envelope(r.content), "server"
    env = parse_respond_envelope(r.content)
    return r.status_code, env, ""


def web_login(account: str, pwd: str, timeout: int = 20, proxies: dict | None = None) -> dict:
    """调用 MI_LOGIN/LMI_WEB_LOGIN 纯 API 登录。遇验证码绝不绕过。"""
    http_st, env, err_kind = _rpc_post(
        MOD_LOGIN,
        MSG_WEB_LOGIN,
        params=encode_web_login(account, pwd),
        timeout=timeout,
        proxies=proxies,
    )
    if err_kind:
        return {
            "ok": False,
            "kind": err_kind,
            "http_status": http_st,
            "code": env["code"],
            "msg": env["msg"],
            "token": None,
            "account": "",
            "name": "",
        }
    code = env["code"]
    if code in CAPTCHA_CODES:
        return {
            "ok": False,
            "kind": "captcha",
            "http_status": http_st,
            "code": code,
            "msg": env["msg"] or "需要人机验证码",
            "token": None,
            "account": "",
            "name": "",
        }
    if code == RATE_LIMIT_CODE:
        return {
            "ok": False,
            "kind": "rate_limit",
            "http_status": http_st,
            "code": code,
            "msg": env["msg"] or "请求过于频繁",
            "token": None,
            "account": "",
            "name": "",
        }
    if code != 0:
        return {
            "ok": False,
            "kind": "auth_error",
            "http_status": http_st,
            "code": code,
            "msg": env["msg"] or f"login_failed_code_{code}",
            "token": None,
            "account": "",
            "name": "",
        }
    res = decode_res_login(env["data"])
    if not res["token"]:
        return {
            "ok": False,
            "kind": "auth_error",
            "http_status": http_st,
            "code": code,
            "msg": "missing_token_in_response",
            "token": None,
            "account": "",
            "name": "",
        }
    return {
        "ok": True,
        "kind": "ok",
        "http_status": http_st,
        "code": 0,
        "msg": env["msg"],
        "token": res["token"],
        "role": res["role"],
        "account": res["account"],
        "name": res["name"],
    }


def reload_token(token: str, timeout: int = 20, proxies: dict | None = None) -> dict:
    """调用 MI_LOGIN/LMI_RELOAD 静默换新 JWT。"""
    http_st, env, err_kind = _rpc_post(
        MOD_LOGIN,
        MSG_RELOAD,
        params=b"",
        token=token,
        timeout=timeout,
        proxies=proxies,
    )
    if err_kind:
        return {"ok": False, "kind": err_kind, "http_status": http_st, "code": env["code"], "msg": env["msg"], "token": None}
    if env["code"] != 0:
        kind = "rate_limit" if env["code"] == RATE_LIMIT_CODE else "auth_error"
        return {"ok": False, "kind": kind, "http_status": http_st, "code": env["code"], "msg": env["msg"], "token": None}
    new_tok = decode_res_reload(env["data"])
    if not new_tok:
        return {"ok": False, "kind": "auth_error", "http_status": http_st, "code": env["code"], "msg": "empty_reload_token", "token": None}
    return {"ok": True, "kind": "ok", "http_status": http_st, "code": 0, "msg": env["msg"], "token": new_tok}


def whoami(token: str, timeout: int = 20, proxies: dict | None = None) -> dict:
    """调用 MI_USER/UMI_info 校验 JWT 有效性并返回脱敏用户信息。"""
    http_st, env, err_kind = _rpc_post(
        MOD_USER,
        MSG_USER_INFO,
        params=b"",
        token=token,
        timeout=timeout,
        proxies=proxies,
    )
    if err_kind:
        return {"ok": False, "kind": err_kind, "http_status": http_st, "code": env["code"], "msg": env["msg"], "user": None}
    if env["code"] != 0:
        kind = "rate_limit" if env["code"] == RATE_LIMIT_CODE else "auth_error"
        return {"ok": False, "kind": kind, "http_status": http_st, "code": env["code"], "msg": env["msg"], "user": None}
    u = decode_user_info(env["data"])
    return {"ok": True, "kind": "ok", "http_status": http_st, "code": 0, "msg": env["msg"], "user": u}


def save_jwt(
    token: str,
    detail: str = "api_login",
    jwt_file: Path = JWT_FILE,
    health_file: Path = HEALTH_FILE,
) -> None:
    jwt_file.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    jwt_file.write_text(token.strip(), encoding="utf-8")
    os.chmod(jwt_file, 0o600)
    try:
        health_file.write_text(
            json.dumps(
                {
                    "result": "ok",
                    "at": time.strftime("%Y-%m-%d %H:%M:%S"),
                    "detail": detail,
                },
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )
        os.chmod(health_file, 0o600)
    except OSError:
        pass


def load_saved_jwt(jwt_file: Path = JWT_FILE) -> str:
    env_tok = (os.environ.get("NJSTATS_JWT") or "").strip()
    if env_tok:
        return env_tok
    try:
        return jwt_file.read_text(encoding="utf-8").strip()
    except OSError:
        return ""


def ensure_jwt(
    min_ttl_h: float = 4.0,
    force_login: bool = False,
    verify: bool = False,
    creds_file: Path = CREDS_FILE,
    jwt_file: Path = JWT_FILE,
    health_file: Path = HEALTH_FILE,
) -> tuple[str | None, str]:
    """确保拿到可用 JWT：缓存足够新鲜 → 尝试 LMI_RELOAD → 尝试 LMI_WEB_LOGIN。"""
    cur_tok = load_saved_jwt(jwt_file=jwt_file)
    if cur_tok and not force_login:
        meta = decode_jwt_meta(cur_tok)
        ttl_h = meta.get("ttl_h")
        if ttl_h is not None and ttl_h >= min_ttl_h:
            if not verify:
                return cur_tok, "cached"
            wi = whoami(cur_tok)
            if wi["ok"]:
                return cur_tok, "cached_verified"
        if meta.get("valid_shape"):
            rl = reload_token(cur_tok)
            if rl["ok"] and rl["token"]:
                save_jwt(rl["token"], detail="api_reload(LMI_RELOAD)", jwt_file=jwt_file, health_file=health_file)
                return rl["token"], "reloaded"

    creds = read_account_creds(creds_file=creds_file)
    if not creds:
        return None, "no_creds"
    acct, pwd = creds
    res = web_login(acct, pwd)
    if res["ok"] and res["token"]:
        save_jwt(res["token"], detail="api_login(LMI_WEB_LOGIN)", jwt_file=jwt_file, health_file=health_file)
        return res["token"], "logged_in"
    if res["kind"] in ("captcha", "auth_error"):
        return None, res["kind"]
    return None, "transient"


def push_secret(jwt: str) -> bool:
    """复用 njstats_duty 的 secret 推送；无 pynacl 或 token 时返回 False。"""
    try:
        import njstats_duty
        njstats_duty.push_secret(jwt)
        return True
    except Exception:
        pass
    try:
        from nacl.encoding import Base64Encoder
        from nacl.public import PublicKey, SealedBox
    except ImportError:
        print("api-login: 无 pynacl，跳过推 secret")
        return False
    gh_tok_path = FE_DIR / "github_token"
    try:
        gh_tok = gh_tok_path.read_text(encoding="utf-8").strip()
    except OSError:
        gh_tok = ""
    if not gh_tok:
        print("api-login: 无 ~/.football-engine/github_token，跳过推 secret")
        return False
    hdr = {"Authorization": f"Bearer {gh_tok}", "Accept": "application/vnd.github+json"}
    r_pk = requests.get(
        "https://api.github.com/repos/wlrwx/football-engine/actions/secrets/public-key",
        headers=hdr,
        timeout=15,
    )
    if not r_pk.ok:
        print(f"api-login: 获取 GitHub public-key 失败 HTTP {r_pk.status_code}")
        return False
    pk = r_pk.json()
    enc = SealedBox(PublicKey(pk["key"].encode("utf-8"), Base64Encoder())).encrypt(jwt.encode("utf-8"))
    val = base64.b64encode(enc).decode("ascii")
    r_put = requests.put(
        "https://api.github.com/repos/wlrwx/football-engine/actions/secrets/NJSTATS_JWT",
        headers=hdr,
        json={"encrypted_value": val, "key_id": pk["key_id"]},
        timeout=15,
    )
    if r_put.status_code in (201, 204):
        print("api-login: 已更新 GitHub Secret NJSTATS_JWT")
        return True
    print(f"api-login: 更新 GitHub Secret 失败 HTTP {r_put.status_code}")
    return False


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="NJStats 纯 API 登录与 JWT 管理")
    sub = ap.add_subparsers(dest="cmd", required=True)

    p_login = sub.add_parser("login", help="用账号密码直接调用 LMI_WEB_LOGIN 获取并落盘 JWT")
    p_login.add_argument("--push-secret", action="store_true", help="顺便更新 GitHub Secret NJSTATS_JWT")

    sub.add_parser("check", help="校验当前 JWT 有效期并调用 UMI_info")

    p_ens = sub.add_parser("ensure", help="按需续期或登录")
    p_ens.add_argument("--min-ttl-h", type=float, default=4.0)
    p_ens.add_argument("--verify", action="store_true")
    p_ens.add_argument("--push-secret", action="store_true")

    args = ap.parse_args(argv)
    if args.cmd == "login":
        creds = read_account_creds()
        if not creds:
            print("api-login: 无可用凭据（请配置 NJSTATS_ACCOUNT/NJSTATS_PASSWORD 或 ~/.football-engine/njstats_account）")
            return RC_AUTH_ERR
        acct, pwd = creds
        res = web_login(acct, pwd)
        if res["ok"] and res["token"]:
            save_jwt(res["token"], detail="api_login(LMI_WEB_LOGIN)")
            meta = decode_jwt_meta(res["token"])
            print(
                json.dumps(
                    {
                        "ok": True,
                        "action": "login",
                        "account": mask_account(res["account"] or acct),
                        "name": res["name"],
                        "role": res.get("role"),
                        "ttl_h": meta.get("ttl_h"),
                    },
                    ensure_ascii=False,
                )
            )
            if args.push_secret:
                push_secret(res["token"])
            return RC_OK
        print(
            json.dumps(
                {
                    "ok": False,
                    "kind": res["kind"],
                    "http_status": res["http_status"],
                    "code": res["code"],
                    "msg": res["msg"],
                },
                ensure_ascii=False,
            )
        )
        if res["kind"] == "captcha":
            return RC_CAPTCHA
        if res["kind"] == "auth_error":
            return RC_AUTH_ERR
        return RC_TRANSIENT

    if args.cmd == "check":
        tok = load_saved_jwt()
        if not tok:
            print(json.dumps({"ok": False, "reason": "no_jwt"}, ensure_ascii=False))
            return RC_AUTH_ERR
        meta = decode_jwt_meta(tok)
        wi = whoami(tok)
        out = {
            "ok": wi["ok"],
            "ttl_h": meta.get("ttl_h"),
            "role": meta.get("role"),
            "kind": wi["kind"],
            "code": wi["code"],
            "msg": wi["msg"],
        }
        if wi["ok"] and wi["user"]:
            out["account"] = mask_account(wi["user"].get("user_name", ""))
            out["name"] = wi["user"].get("name", "")
            out["vip_level"] = wi["user"].get("vip_level")
        print(json.dumps(out, ensure_ascii=False))
        return RC_OK if wi["ok"] else RC_AUTH_ERR

    if args.cmd == "ensure":
        tok, reason = ensure_jwt(min_ttl_h=args.min_ttl_h, verify=args.verify)
        if tok:
            meta = decode_jwt_meta(tok)
            print(json.dumps({"ok": True, "reason": reason, "ttl_h": meta.get("ttl_h")}, ensure_ascii=False))
            if args.push_secret and reason in ("reloaded", "logged_in"):
                push_secret(tok)
            return RC_OK
        print(json.dumps({"ok": False, "reason": reason}, ensure_ascii=False))
        if reason == "captcha":
            return RC_CAPTCHA
        if reason in ("auth_error", "no_creds"):
            return RC_AUTH_ERR
        return RC_TRANSIENT

    return subprocess.CompletedProcess([], 1).returncode


if __name__ == "__main__":
    for _stream in (sys.stdout, sys.stderr):
        if hasattr(_stream, "reconfigure"):
            _stream.reconfigure(encoding="utf-8", errors="replace")
    sys.exit(main())
