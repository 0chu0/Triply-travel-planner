"""API 关键路径测试：注册 / 发送验证码。

用最小 FastAPI app + 覆盖 get_db（不触发真实 DB/LLM/MCP），只验证
「在进入数据库操作之前」的校验分支，稳定、零外部依赖。
"""
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api.v1 import users
from app.models.base import get_db


@pytest.fixture
def client():
    app = FastAPI()
    app.include_router(users.router, prefix="/api/v1")

    async def _fake_db():
        # 这些用例都在触库前就返回，给个占位即可
        yield None

    app.dependency_overrides[get_db] = _fake_db
    return TestClient(app)


def test_send_code_rejects_non_qq163(client):
    r = client.post("/api/v1/users/send-code", json={"email": "foo@gmail.com"})
    assert r.status_code == 400
    assert "QQ" in r.json()["detail"] or "163" in r.json()["detail"]


def test_send_code_ok(client, monkeypatch):
    # mock 掉真实 SMTP 发信
    monkeypatch.setattr(users, "send_verification_code", lambda e: (True, "验证码已发送"))
    r = client.post("/api/v1/users/send-code", json={"email": "foo@qq.com"})
    assert r.status_code == 200
    assert r.json()["message"] == "验证码已发送"


def test_register_password_mismatch(client):
    r = client.post("/api/v1/users/register", json={
        "username": "u1", "email": "foo@qq.com",
        "password": "abc123", "confirm_password": "abc124",
        "verification_code": "1234",
    })
    assert r.status_code == 400
    assert "密码" in r.json()["detail"]


def test_register_rejects_non_qq163(client):
    r = client.post("/api/v1/users/register", json={
        "username": "u1", "email": "foo@gmail.com",
        "password": "abc123", "confirm_password": "abc123",
        "verification_code": "1234",
    })
    assert r.status_code == 400


def test_register_bad_code(client):
    r = client.post("/api/v1/users/register", json={
        "username": "u1", "email": "foo@qq.com",
        "password": "abc123", "confirm_password": "abc123",
        "verification_code": "0000",   # 没有发过码 → 校验失败
    })
    assert r.status_code == 400
    assert "验证码" in r.json()["detail"]