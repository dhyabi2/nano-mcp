"""Thin JSON-RPC client over a public Nano node (stock node RPC over HTTP POST JSON).

The default node is the keyless public proxy at nanoslo.0x.no. Reads (version,
account_balance, account_info, account_history, block_info, ...) are free and need no key.
Sending needs `work_generate` and `process`, which keyless public nodes do not serve: set
NANO_RPC_URL to a node that does (and NANO_RPC_KEY if it wants one).
"""
from __future__ import annotations

import os
from urllib.parse import urlsplit

import httpx

from .crypto import validate_address

DEFAULT_RPC_URL = "https://nanoslo.0x.no/proxy"


class RpcError(RuntimeError):
    """Raised for every answer that is not a usable node reply.

    That is: a non-2xx response, a body that is not JSON, a body that is not a JSON object, and
    a JSON object carrying an `error` key. A caller handling RpcError has handled all of them.
    """


def representative_from_info(info: dict) -> str | None:
    """The representative a node's `account_info` answer reports, validated.

    Returns None when the answer carries no usable representative -- the key is
    absent (an unopened account, or a node that ignored `representative=true`),
    null, or blank -- so the caller can take its own fallback.

    Anything else is about to be hashed and signed into a block, so it is checked
    here, before a `work_generate` round-trip is spent or anything is signed: a
    value that is not a string, or a string that is not a checksum-valid nano_
    address, is not a usable node reply and raises RpcError.
    """
    rep = info.get("representative") if isinstance(info, dict) else None
    if rep is None:
        return None
    if not isinstance(rep, str):
        raise RpcError(f"account_info returned a representative that is not a string: "
                       f"{type(rep).__name__} {str(rep)[:100]!r}")
    if not rep.strip():
        return None
    if not validate_address(rep):
        raise RpcError(f"account_info returned a malformed representative: {rep[:100]!r}")
    return rep


class RpcClient:
    def __init__(self, url: str | None = None, api_key: str | None = None, timeout: float = 30.0):
        chosen = url or os.environ.get("NANO_RPC_URL")
        self.url = chosen or DEFAULT_RPC_URL
        # The key belongs to the node the user chose. With no URL chosen the request goes to the
        # built-in default, which is not the node the key was issued by, so the key is not sent.
        if api_key is not None:
            self.api_key = api_key
        else:
            self.api_key = os.environ.get("NANO_RPC_KEY") if chosen else None
        self.timeout = timeout
        self.host = urlsplit(self.url).hostname or "rpc node"

    def call(self, **payload) -> dict:
        headers = {"Content-Type": "application/json"}
        if self.api_key:
            headers["x-api-key"] = self.api_key
        resp = httpx.post(self.url, json=payload, headers=headers, timeout=self.timeout)
        if resp.status_code != 200:
            raise RpcError(f"{self.host} HTTP {resp.status_code}: {resp.text[:300]}")
        try:
            data = resp.json()
        except ValueError as ex:
            # A 200 carrying something that is not JSON is not a node answer: it is whatever sat
            # between us and the node - a proxy error page, a captive portal, a CDN interstitial.
            # json.JSONDecodeError is a ValueError, so it escaped `except RpcError` entirely.
            raise RpcError(f"{self.host} returned a {resp.status_code} that is not JSON: "
                           f"{resp.text[:300]!r}") from ex
        if not isinstance(data, dict):
            # Every documented action answers with a JSON object, and `call` is annotated `-> dict`.
            # Returning a list or a bare scalar pushed the failure into the caller, which then did
            # data["balance"] on it and raised TypeError far from the cause.
            raise RpcError(f"{self.host} returned {type(data).__name__}, not a JSON object: "
                           f"{str(data)[:300]}")
        if "error" in data:
            raise RpcError(f"rpc error: {data['error']}")
        return data

    # ---- read actions (free) ----
    def version(self) -> dict:
        return self.call(action="version")

    def account_balance(self, account: str) -> dict:
        """account: a nano_ address."""
        return self.call(action="account_balance", account=account)

    def account_info(self, account: str) -> dict:
        """Account state, INCLUDING the representative.

        `representative="true"` is not optional padding: a stock Nano node, and
        rpc.nano.to with it, returns `frontier`, `balance`, `open_block`,
        `representative_block`, `block_count`, `confirmation_height` and
        `modified_timestamp` and NO `representative` key unless this flag is set
        (checked against the live node, 2026-10-12). Both send paths read
        `info.get("representative", <fallback>)` to carry the account's existing
        representative into the block they sign, and without the flag that read
        never found one, so every send silently re-delegated the account.
        """
        return self.call(action="account_info", account=account, representative="true")

    def account_history(self, account: str, count: int = 10, offset: int = 0, sorting: str = "desc") -> dict:
        return self.call(action="account_history", account=account, count=count, offset=offset, sorting=sorting)

    def block_info(self, block_hash: str) -> dict:
        # json_block="true": a stock node otherwise returns `contents` as a JSON string, not an
        # object. Some wrapper nodes normalise it either way, which is why this once looked optional.
        return self.call(action="block_info", json_block="true", hash=block_hash)

    def pending(self, account: str, count: int = 10) -> dict:
        return self.call(action="pending", account=account, count=count)

    # ---- write / PoW actions (may require NANO_RPC_KEY) ----
    def work_generate(self, hash: str) -> dict:
        """Generate proof-of-work for a block. `hash` is the frontier (previous)."""
        return self.call(action="work_generate", hash=hash)

    def process(self, block: dict, subtype: str | None = None) -> dict:
        """Broadcast a signed block. Returns {"hash": <block hash>} on success.

        Submitting `subtype` (send/open/receive/change) is recommended by
        docs.nano.org to avoid incorrect sends and will be required and, in older
        wording, 'highly recommended'.
        """
        payload: dict = {"action": "process", "json_block": "true", "block": block}
        if subtype:
            payload["subtype"] = subtype
        return self.call(**payload)