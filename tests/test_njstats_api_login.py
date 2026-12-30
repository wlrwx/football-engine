"""NJStats 纯 API 登录与续期客户端单测（全 mock，零真实凭据、零触网）。"""
from __future__ import annotations

import base64
import json
import os
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))

import njstats_api_login as al
from njstats_api_submit import _field, _field_v


def _fake_jwt(exp_offset_s: int = 36000, role: str = "USER", uid: str = "u1") -> str:
    hdr = base64.urlsafe_b64encode(b'{"alg":"HS256"}').rstrip(b"=").decode("ascii")
    payload = base64.urlsafe_b64encode(
        json.dumps({"id": uid, "role": role, "iat": int(time.time()), "exp": int(time.time()) + exp_offset_s}).encode("utf-8")
    ).rstrip(b"=").decode("ascii")
    return f"{hdr}.{payload}.sig_placeholder"


def _respond_bytes(code: int = 0, msg: str = "suc", data: bytes = b"") -> bytes:
    out = b""
    if code:
        out += _field_v(1, code)
    if msg:
        out += _field(2, msg.encode("utf-8"))
    if data:
        out += _field(5, data)
    return out


class _FakeResp:
    def __init__(self, status_code: int, content: bytes, ct: str = "application/octet-stream"):
        self.status_code = status_code
        self.content = content
        self.headers = {"content-type": ct}
        self.ok = 200 <= status_code < 300


def test_read_account_creds_phone_and_email_and_env(tmp_path, monkeypatch):
    monkeypatch.delenv("NJSTATS_ACCOUNT", raising=False)
    monkeypatch.delenv("NJSTATS_PASSWORD", raising=False)
    cf = tmp_path / "acct"
    cf.write_text("13800138000\nDummyPass!\n", encoding="utf-8")
    assert al.read_account_creds(cf) == ("13800138000", "DummyPass!")

    cf.write_text("user@example.com\nDummyPass!\n", encoding="utf-8")
    assert al.read_account_creds(cf) == ("user@example.com", "DummyPass!")

    cf.write_text("invalid_user\nDummyPass!\n", encoding="utf-8")
    assert al.read_account_creds(cf) is None

    monkeypatch.setenv("NJSTATS_ACCOUNT", "13900139000")
    monkeypatch.setenv("NJSTATS_PASSWORD", "EnvPass!")
    assert al.read_account_creds(cf) == ("13900139000", "EnvPass!")


def test_web_login_success_and_mask():
    tok = _fake_jwt()
    login_data = (
        _field(1, tok.encode("utf-8"))
        + _field_v(2, 10000)
        + _field(3, b"13800138000")
        + _field(4, "Tester".encode("utf-8"))
    )
    orig_post = al.requests.post
    try:
        al.requests.post = lambda *a, **kw: _FakeResp(200, _respond_bytes(0, "suc", login_data))
        res = al.web_login("13800138000", "DummyPass!")
        assert res["ok"] is True
        assert res["kind"] == "ok"
        assert res["token"] == tok
        assert res["name"] == "Tester"
        assert al.mask_account("13800138000") == "138****8000"
    finally:
        al.requests.post = orig_post


def test_web_login_captcha_auth_ratelimit_and_5xx(monkeypatch):
    for code, expect_kind in ((4201, "captcha"), (4202, "captcha"), (4290, "rate_limit"), (4001, "auth_error")):
        monkeypatch.setattr(al.requests, "post", lambda *a, c=code, **kw: _FakeResp(200, _respond_bytes(c, "err")))
        res = al.web_login("13800138000", "bad")
        assert res["ok"] is False and res["kind"] == expect_kind

    monkeypatch.setattr(al.requests, "post", lambda *a, **kw: _FakeResp(502, b"bad gateway"))
    res = al.web_login("13800138000", "bad")
    assert res["ok"] is False and res["kind"] == "server"


def test_ensure_jwt_prefers_cache_then_reload_then_login(tmp_path, monkeypatch):
    jf = tmp_path / "jwt"
    hf = tmp_path / "health.json"
    cf = tmp_path / "acct"
    cf.write_text("13800138000\nDummyPass!\n", encoding="utf-8")
    monkeypatch.delenv("NJSTATS_JWT", raising=False)
    monkeypatch.delenv("NJSTATS_ACCOUNT", raising=False)
    monkeypatch.delenv("NJSTATS_PASSWORD", raising=False)

    # 1) Fresh cached JWT -> no network
    fresh = _fake_jwt(exp_offset_s=12 * 3600)
    jf.write_text(fresh, encoding="utf-8")
    tok, reason = al.ensure_jwt(min_ttl_h=4.0, creds_file=cf, jwt_file=jf, health_file=hf)
    assert tok == fresh and reason == "cached"

    # 2) Expiring JWT -> LMI_RELOAD succeeds
    expiring = _fake_jwt(exp_offset_s=3600)
    reloaded = _fake_jwt(exp_offset_s=240 * 3600)
    jf.write_text(expiring, encoding="utf-8")
    monkeypatch.setattr(al, "reload_token", lambda *a, **kw: {"ok": True, "token": reloaded})
    tok2, reason2 = al.ensure_jwt(min_ttl_h=4.0, creds_file=cf, jwt_file=jf, health_file=hf)
    assert tok2 == reloaded and reason2 == "reloaded"
    assert jf.read_text(encoding="utf-8") == reloaded
    if os.name != "nt":
        assert (jf.stat().st_mode & 0o777) == 0o600

    # 3) Reload fails -> LMI_WEB_LOGIN fallback
    fresh_login = _fake_jwt(exp_offset_s=240 * 3600, uid="u2")
    jf.write_text(expiring, encoding="utf-8")
    monkeypatch.setattr(al, "reload_token", lambda *a, **kw: {"ok": False, "kind": "auth_error", "token": None})
    monkeypatch.setattr(al, "web_login", lambda *a, **kw: {"ok": True, "kind": "ok", "token": fresh_login})
    tok3, reason3 = al.ensure_jwt(min_ttl_h=4.0, creds_file=cf, jwt_file=jf, health_file=hf)
    assert tok3 == fresh_login and reason3 == "logged_in"

    # 4) Captcha triggers hard stop (never bypassed)
    jf.unlink()
    monkeypatch.setattr(al, "web_login", lambda *a, **kw: {"ok": False, "kind": "captcha", "token": None})
    tok4, reason4 = al.ensure_jwt(min_ttl_h=4.0, creds_file=cf, jwt_file=jf, health_file=hf)
    assert tok4 is None and reason4 == "captcha"
