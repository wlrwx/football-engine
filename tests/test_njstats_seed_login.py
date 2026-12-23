"""播种登录的取 token / 存登录态逻辑（2026-11-09）。

钉的是这次真实踩到的坑：厂商 `/api/user/current` 端点 5xx 时，用户明明登录成功、
token 已写进 localStorage，旧脚本却只认那个端点、又只存 SESSION，于是永远判不了
成功、空转到超时（表现为「登录后跳空白页、没返回成功」）。

这里用假浏览器真跑 _read_token / _save，不依赖网络、不开真窗口：
1. 优先读 localStorage，厂商端点挂了也能拿到 token；
2. localStorage 没有才退回 /api/user/current；
3. _save 必存 JWT；SESSION 有则存、没有不阻塞。
"""
from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SPEC = importlib.util.spec_from_file_location(
    "njstats_seed_login", ROOT / "scripts" / "njstats_seed_login.py")
seed = importlib.util.module_from_spec(SPEC)
sys.modules["njstats_seed_login"] = seed
SPEC.loader.exec_module(seed)


class FakePage:
    """按脚本内容分流：localStorage 读 / 清、/api/user/current 读。"""

    def __init__(self, ls_token=None, api_token=None, ls_raises=False):
        self.ls_token = ls_token
        self.api_token = api_token
        self.ls_raises = ls_raises
        self.api_calls = 0

    def evaluate(self, script):
        if "removeItem" in script:
            self.ls_token = None
            return None
        if "localStorage.getItem" in script:
            if self.ls_raises:
                raise RuntimeError("页面还没加载好")
            return self.ls_token
        if "/api/user/current" in script:
            self.api_calls += 1
            return self.api_token
        return None


class FakeCtx:
    def __init__(self, cookies):
        self._cookies = cookies

    def cookies(self, urls):
        return self._cookies


def test_read_token_prefers_localstorage_without_calling_vendor():
    page = FakePage(ls_token="jwt-from-login", api_token="should-not-be-used")
    assert seed._read_token(page) == "jwt-from-login"
    assert page.api_calls == 0, "localStorage 有 token 就不该再打厂商端点"


def test_read_token_falls_back_to_vendor_when_localstorage_empty():
    page = FakePage(ls_token=None, api_token="jwt-from-api")
    assert seed._read_token(page) == "jwt-from-api"
    assert page.api_calls == 1


def test_read_token_survives_localstorage_error_and_uses_vendor():
    page = FakePage(ls_token=None, api_token="jwt", ls_raises=True)
    assert seed._read_token(page) == "jwt"


def test_read_token_none_when_both_empty():
    assert seed._read_token(FakePage()) is None


def test_save_always_writes_jwt_and_session_when_present(tmp_path, monkeypatch):
    jwt = tmp_path / "njstats_jwt"
    sess = tmp_path / "njstats_session.json"
    health = tmp_path / "njstats_session_health.json"
    monkeypatch.setattr(seed, "JWT_FILE", jwt)
    monkeypatch.setattr(seed, "OUT", sess)
    monkeypatch.setattr(seed, "HEALTH", health)
    ctx = FakeCtx([{"name": "SESSION", "value": "s3cret", "domain": ".njstats.cn"}])
    assert seed._save(ctx, "  jwt-token  ") is True
    assert jwt.read_text(encoding="utf-8") == "jwt-token", "要去掉首尾空白"
    assert json.loads(sess.read_text(encoding="utf-8"))["SESSION"] == "s3cret"
    assert json.loads(health.read_text(encoding="utf-8"))["result"] == "ok", \
        "播种成功要立刻清掉「登录态将失效」预警，别等下一次无头续期"
    # 权限位只在 POSIX 有意义；Windows 不映射 Unix mode（chmod 调用本身保留）。
    if sys.platform != "win32":
        assert jwt.stat().st_mode & 0o777 == 0o600


def test_save_writes_jwt_even_without_session_cookie(tmp_path, monkeypatch):
    """今天实测站点没给 SESSION——绝不能因此不存 JWT、更不能判失败。"""
    jwt = tmp_path / "njstats_jwt"
    sess = tmp_path / "njstats_session.json"
    monkeypatch.setattr(seed, "JWT_FILE", jwt)
    monkeypatch.setattr(seed, "OUT", sess)
    monkeypatch.setattr(seed, "HEALTH", tmp_path / "h.json")
    ctx = FakeCtx([{"name": "other", "value": "x", "domain": ".njstats.cn"}])
    assert seed._save(ctx, "jwt-token") is False
    assert jwt.read_text(encoding="utf-8") == "jwt-token"
    assert not sess.exists(), "没有 SESSION 就不该写 session 文件"


# ---- 白屏兜底：从登录响应体截 JWT（2026-11-22 实测：登录成功但前端卡白屏，
# localStorage 永远写不上；响应体不依赖前端状态，拿到即存）----
JWT_A = "eyJhbGciOiJIUzI1NiJ9." + "e" * 30 + "." + "s" * 30
JWT_B = "eyJ0eXAiOiJKV1QiLCJhbGciOiJIUzI1NiJ9." + "x" * 40 + "." + "y" * 40


def test_jwt_from_body_finds_nested_shapes():
    assert seed._jwt_from_body(json.dumps({"data": {"token": JWT_A}})) == JWT_A
    assert seed._jwt_from_body(json.dumps({"result": [{"jwt": JWT_B}]})) == JWT_B


def test_jwt_from_body_rejects_non_jwt_shapes():
    assert seed._jwt_from_body("not json") is None
    assert seed._jwt_from_body(json.dumps({"code": 401, "msg": "bad"})) is None
    assert seed._jwt_from_body(json.dumps({"token": "short.not.jwt"})) is None
    assert seed._jwt_from_body(json.dumps({"data": {"token": "eyJx.y"} })) is None


# ---- 2026-12-23 实测：用户确实登录成功（profile 里留下 iat=11:18、账号 id 与在用量
# 一致的新 JWT），但前端跳转撞上厂商 /api/user/* 502 停在错误页：响应嗅探只认
# /api/user/ 的 JSON（真响应走 /njserver/openApi/ 的 protobuf），轮询又读的是
# 错误页的 origin（恒为空）。于是「能登录、白屏、脚本没保存」。
# 下面钉的是补上的两条兜底 + 不许把 profile 里的旧 token 当本次登录成功。
def make_jwt(days: int = 10, uid: int = 1) -> str:
    """payload 真能解出 exp 的 JWT：新兜底按 payload 认凭据，"e"*30 那种假形状不算。"""
    import base64 as _b64
    import time as _t

    def seg(obj: dict) -> str:
        return _b64.urlsafe_b64encode(json.dumps(obj).encode()).decode().rstrip("=")

    now = int(_t.time())
    return f"{seg({'alg': 'HS256', 'typ': 'JWT'})}.{seg({'id': uid, 'iat': now, 'exp': now + days * 86400})}.{'s' * 32}"


class FakeStateCtx:
    """只实现 storage_state()，形状照 playwright 的返回。"""

    def __init__(self, origins, raises=False):
        self._origins = origins
        self.raises = raises

    def storage_state(self):
        if self.raises:
            raise RuntimeError("persistent context 不给读 storage_state")
        return {"cookies": [], "origins": self._origins}

    def cookies(self, urls):
        return []


def _origin(url, pairs):
    return {"origin": url, "localStorage": [{"name": k, "value": v} for k, v in pairs]}


def test_looks_like_jwt_requires_decodable_exp():
    assert seed._looks_like_jwt(make_jwt())
    assert not seed._looks_like_jwt("eyJhbGciOiJIUzI1NiJ9." + "e" * 30 + "." + "s" * 30)
    assert not seed._looks_like_jwt("")
    assert not seed._looks_like_jwt(None)


def test_jwt_from_rpc_body_finds_token_inside_protobuf():
    tok = make_jwt()
    body = b"\x0a\x0f\x12\rResLogin\x00\xff" + tok.encode() + b"\x00\x12\x04USER"
    assert seed._jwt_from_rpc_body(body) == tok


def test_jwt_from_rpc_body_rejects_garbage_and_truncation():
    assert seed._jwt_from_rpc_body(b"") is None
    assert seed._jwt_from_rpc_body(b"\x00\x01not a token") is None
    # 前缀像 JWT 但 payload 解不出 exp：protobuf 里什么字节都有，不能当凭据
    assert seed._jwt_from_rpc_body(b"eyJhbGciOiJIUzI1NiJ9." + b"e" * 30 + b"." + b"s" * 30) is None


def test_jwt_from_rpc_body_prefers_the_valid_one():
    junk = "eyJhbGciOiJIUzI1NiJ9." + "e" * 30 + "." + "s" * 30
    tok = make_jwt()
    assert seed._jwt_from_rpc_body(junk.encode() + b"\x00" + tok.encode()) == tok


def test_storage_tokens_reads_site_origin_by_value_shape():
    tok, other = make_jwt(), make_jwt(uid=2)
    ctx = FakeStateCtx([
        _origin("https://www.njstats.cn", [("auth_token", "not-a-jwt"), ("token", tok)]),
        _origin("https://njstats.news", [("token", other)]),
    ])
    assert seed._storage_tokens(ctx) == [tok], "只认 njstats 的 origin，且不钉死键名"


def test_storage_tokens_returns_empty_when_state_unavailable():
    assert seed._storage_tokens(FakeStateCtx([], raises=True)) == []


def test_fresh_token_ignores_stale_tokens_left_in_profile():
    old, new = make_jwt(), make_jwt(uid=7)
    ctx = FakeStateCtx([_origin("https://www.njstats.cn", [("token", new), ("auth_token", old)])])
    assert seed._fresh_token(ctx, {old}) == new
    assert seed._fresh_token(ctx, {old, new}) is None, "全是旧值时不能谎报登录成功"
