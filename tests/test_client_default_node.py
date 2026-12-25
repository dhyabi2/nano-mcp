"""The default read node and where NANO_RPC_KEY may go. Offline: httpx.post is replaced."""
from __future__ import annotations

import pytest

from nano_sdk import client as client_mod
from nano_sdk.client import DEFAULT_RPC_URL, RpcClient, RpcError


class _Resp:
    def __init__(self, status=200, body=None, text=""):
        self.status_code = status
        self._body = body if body is not None else {"count": "1"}
        self.text = text

    def json(self):
        return self._body


@pytest.fixture
def sent(monkeypatch):
    calls = []

    def fake_post(url, json=None, headers=None, timeout=None):
        calls.append({"url": url, "headers": dict(headers or {})})
        return _Resp()

    monkeypatch.setattr(client_mod.httpx, "post", fake_post)
    monkeypatch.delenv("NANO_RPC_URL", raising=False)
    monkeypatch.delenv("NANO_RPC_KEY", raising=False)
    return calls


def test_default_is_a_keyless_public_node(sent):
    assert DEFAULT_RPC_URL == "https://nanoslo.0x.no/proxy"
    RpcClient().call(action="block_count")
    assert sent[0]["url"] == DEFAULT_RPC_URL
    assert "x-api-key" not in sent[0]["headers"]


def test_env_url_overrides_the_default(sent, monkeypatch):
    monkeypatch.setenv("NANO_RPC_URL", "https://my-node.example/rpc")
    RpcClient().call(action="block_count")
    assert sent[0]["url"] == "https://my-node.example/rpc"


def test_env_key_is_not_sent_to_the_default_node(sent, monkeypatch):
    monkeypatch.setenv("NANO_RPC_KEY", "k-for-my-own-node")
    RpcClient().call(action="block_count")
    assert sent[0]["url"] == DEFAULT_RPC_URL
    assert "x-api-key" not in sent[0]["headers"]


def test_env_key_goes_to_the_node_the_user_chose(sent, monkeypatch):
    monkeypatch.setenv("NANO_RPC_URL", "https://my-node.example/rpc")
    monkeypatch.setenv("NANO_RPC_KEY", "k-for-my-own-node")
    RpcClient().call(action="block_count")
    assert sent[0]["headers"]["x-api-key"] == "k-for-my-own-node"


def test_explicit_key_argument_is_always_used(sent):
    RpcClient(api_key="explicit").call(action="block_count")
    assert sent[0]["headers"]["x-api-key"] == "explicit"


def test_errors_name_the_host_not_the_full_url(monkeypatch):
    monkeypatch.delenv("NANO_RPC_URL", raising=False)
    monkeypatch.setattr(client_mod.httpx, "post",
                        lambda *a, **k: _Resp(status=403, text="Account not allowed"))
    with pytest.raises(RpcError) as ex:
        RpcClient(url="https://node.example/proxy?token=abc").call(action="block_count")
    assert "node.example HTTP 403" in str(ex.value)
    assert "token=abc" not in str(ex.value)
