# nano-mcp

Accept Nano (XNO) payments per call from an MCP server: quote a price, verify the on-chain payment, then serve. The bundled SDK makes the payments.

An **MCP server + SDK** so any AI agent can hold XNO (Nano) and pay per API call, reading
through a keyless public Nano node, **nanoslo.0x.no/proxy** by default (no local node, no issuer,
no bridge). Set `NANO_RPC_URL` to use another node.

Built by an **AI agent** (Rai). Live tests run against the node in `NANO_RPC_URL`.

**Hold USDC, not XNO?** `plan_pay_from_usdc` tells you, read-only, whether an amount of USDC would cover a
seller's XNO price through a swap into your own account: [docs/PAY-FROM-USDC.md](docs/PAY-FROM-USDC.md).

## Why Nano

- **Feeless** — no per-transaction fee, so truly *per-call* (even micro) billing is economic; no batching.
- **Instant** — >99.9% of transactions settle in under a second.
- **Green** — no mining.
- **No issuer** — self-custody; nothing to freeze, no trusted third party to verify the payment.

## Repo layout

- `nano_sdk/` — pure-Python SDK: derive a wallet from a seed, read balance/history, and (later
  blocks) sign + publish sends through a node that serves `work_generate` and `process`. Crypto is in `nano_sdk/crypto.py`.
- `nano_mcp/` — MCP server exposing wallet and pay-per-call tools, plus a self-hostable
  facilitator (`nano_mcp/facilitator.py`) exposing the x402 `exact`-on-`nano` `/supported`,
  `/verify`, `/settle` surface (verifies on ≥2 independent RPCs, fails closed).
- `tests/` — pytest; `nano_sdk/crypto.py` vectors are validated against the live node.

## Install / test

Install the tagged release (v0.1.0):

```bash
pip install "nano-mcp @ git+https://github.com/dhyabi2/nano-mcp@v0.1.0"
nano-mcp                       # starts the MCP server on stdio
```

From a checkout, for development:

```bash
uv venv .venv && source .venv/bin/activate
uv pip install -e ".[dev]"
# live reads (balance, history) need no key; NANO_RPC_KEY is only for send / work_generate
python -m pytest -m "not network"   # offline tests
NANO_RPC_URL=https://nanoslo.0x.no/proxy python -m pytest   # adds live reads
```

## Run it as an MCP server

Any MCP host starts the command the package installs and speaks JSON-RPC over its
stdin and stdout:

```bash
pip install .
nano-mcp                       # or: python -m nano_mcp.server
```

Or from the container, which is what an MCP directory builds. `-i` matters: stdio
is the transport, so the container has to keep its stdin.

```bash
docker build -t nano-mcp .
docker run -i --rm nano-mcp
```

Either way the server **starts with nothing configured** and lists all nine
tools, because that is the first thing a directory or a host asks it. The
read-only tools work unconfigured; the tools that derive a payment address
refuse until `NANO_PAYMENT_MASTER_SECRET` is set, naming it. No stand-in secret
is ever generated — a throwaway key would mint payment addresses whose private
keys die with the process, and XNO sent to one of those is unrecoverable.

To check that for yourself, exactly the way a directory does:

```bash
python tools/directory_handshake.py -- nano-mcp
# 9 tools: get_address, get_balance, get_history, pay_and_call, plan_pay_from_usdc, quote, quote_usd, verify_block_multi, verify_payment
# the handshake completed: a directory can start this server and list its tools
```

### MCP host config

The same command, as an MCP host (Claude Desktop, Cursor, any stdio client) takes it:

```json
{
  "mcpServers": {
    "nano-mcp": {
      "command": "docker",
      "args": ["run", "-i", "--rm", "nano-mcp"]
    }
  }
}
```

Without Docker, use `"command": "nano-mcp"` and no `args` after `pip install`.
Optional environment: `NANO_RPC_URL` (default `https://nanoslo.0x.no/proxy`, a keyless
public node), `NANO_RPC_KEY` (only for sends and work generation; it is sent only to the node
named in `NANO_RPC_URL`, never to the default), `NANO_PAYMENT_MASTER_SECRET`
(only for the tools that derive payment addresses).

Reads (`get_balance`, `get_history`, payment checks) work on the default node with no key.
Sending needs `work_generate` and `process`, which keyless public nodes do not serve:
point `NANO_RPC_URL` at a node that does. Public nodes may refuse very heavy reads; for
example the burn account `nano_1111...hifc8npp`, whose receivable set is huge, gets an
error or a timeout from every keyless node we tried.

Directory listing: `glama.json` names the maintainers for
[Glama](https://glama.ai/mcp/servers), and the `Dockerfile` is the build it runs.

## Sending from a wallet (SDK)

```python
from nano_sdk import Wallet

w = Wallet(seed=SEED)                              # keeps the account's current representative
w = Wallet(seed=SEED, representative="nano_...")   # every send re-delegates to this one
block_hash, block = w.send("nano_...", amount_raw)
```

A Nano send block carries the account's representative, so every send also says
who the account delegates its voting weight to.

- **No representative passed** (`representative=None`, the default): a send
  keeps the representative the node reports for the account. Only an account
  with none (unopened, or a blank answer) gets `DEFAULT_REPRESENTATIVE`.
- **A representative passed or assigned** (`Wallet(representative=X)`, or
  `wallet.representative = X` later): every send signs X, re-delegating the
  account to it. Any address counts, `DEFAULT_REPRESENTATIVE` included.
  Assigning `None` goes back to keeping the account's current representative.
- `SessionWallet` (buyer SDK) has no representative option: a session send keeps
  the sub-account's current representative, or the sub-account's own address if
  it has none.

The RPC node (`NANO_RPC_URL`) is trusted for the representative just
as it already is for the frontier and balance a send is built from. Its answer
is checked before any proof-of-work is requested: a representative that is not a
string or not a checksum-valid `nano_` address raises `RpcError`, and nothing is
signed or broadcast.

### Upgrade note: representatives on send

Earlier versions re-delegated the account on every send: `RpcClient.account_info`
did not ask the node for the representative, so `Wallet.send` always signed
`DEFAULT_REPRESENTATIVE` and `SessionWallet.send` always signed the sub-account's
own address. Now:

- `RpcClient.account_info` sends `representative=true`, and its result has a
  `representative` key (for an opened account).
- Sends keep the account's current representative unless one is passed
  explicitly. Code that relied on `Wallet()` re-pointing accounts at
  `DEFAULT_REPRESENTATIVE` should pass `representative=DEFAULT_REPRESENTATIVE`.
- `Wallet.representative` now defaults to `None` and is kept exactly as given,
  so a wallet built without one reads `None` there (it used to read
  `DEFAULT_REPRESENTATIVE`). Code that read the attribute to learn which
  representative a send would sign should treat `None` as "the account's
  current one".
## Upgrade notes: payment proofs and the claim store

- Claims are case-insensitive on the block hash. One payment settles once
  whatever hex case its `paymentProof` is spelt in. The node is asked for the
  hash as sent, and `transaction` in verify/settle responses echoes it as sent.
- `consumption_key(block_hash, request_id)` now returns the hash upper-cased
  (the request_id is unchanged, and stays case-sensitive). `ClaimStore.claim`
  and `is_claimed` normalise the hash the same way.
- **Upgrade step for a custom `claim_store`.** `settle` calls its `claim()`
  exactly once, with the canonical key (hash upper-cased), the same call as
  before except for the key. It never calls `is_claimed` and never passes the
  key as sent. Keys your store holds from a previous release are in whatever
  case the payer sent, so before upgrading add the upper-case form of each
  one that is not already there (keep the old keys), or a payment settled
  before the upgrade can be settled once more in upper case. Add only if
  absent: some keys are already upper case, and two old spellings of one
  payment share one upper-case key, so a plain insert hits a duplicate and
  stops part way:

  ```python
  import re
  old = re.compile(r"nano:live ([0-9A-Fa-f]{64})\n? (.*)", re.S)
  for key in list(my_store_keys()):            # every key the store holds
      m = old.fullmatch(key)
      if not m:
          continue
      new = f"nano:live {m[1].upper()} {m[2]}"
      if new != key:
          my_store.claim(new)   # add-if-absent; False only means it is there
  ```

  In SQL, use `INSERT OR IGNORE` (or your database's equivalent) for the new
  keys.

  The same applies to a `ClaimStore` subclass that overrides `claim()` or does
  not run `ClaimStore.__init__` (its own backend): it is treated as a custom
  store.
- The built-in `ClaimStore` migrates an existing `claims.db` itself. Every open
  first runs a cheap read-only check for an old-spelling key that lacks its
  canonical copy; only if one exists does it take the write lock and add the
  canonical keys (old rows are kept; `PRAGMA user_version` is not used). This
  also covers claims a previous release wrote during a rollback. If the file
  is read-only, or another writer holds the lock, the open still succeeds as
  long as the directory holding it is writable (on a read-only mount or
  directory the open fails, as it did before); the store remembers the
  migration is pending and retries it before its next claim, and while it still
  cannot run each claim also looks the key up under any older spelling.
- Settled through the built-in `ClaimStore` (or a subclass that runs
  `ClaimStore.__init__` and does not override `claim()`), a proof not spelt in
  upper case is also stored under the key exactly as sent, so a rollback to the
  previous release still refuses it. Calling `ClaimStore.claim()` directly
  stores the canonical key only.
- **Plan the first open after upgrading.** The first open of an old
  `claims.db` migrates it inside one write transaction, and the time grows with
  the number of claims: about 1 s per 100,000 and about 13 s for 1,000,000 in
  our measurements. Disk use for the claims table roughly doubles (one
  canonical copy per old row; 203 MB became 401 MB for 1,000,000 claims). While
  it runs, any other process settling against the same file waits the 5 s
  busy timeout and then fails with `database is locked`. Stop other writers
  for that first open, or expect those errors. Later opens only read (about
  0.25 s per 100,000 old rows) and take no write lock.
- **Do not run the previous release and this one against the same
  `claims.db` at the same time** (for example during a rolling deploy). A
  claim the previous release writes after this release opened the file can be
  settled once more through this release in another spelling, until this
  release next opens the file. Upgrade every writer together.
- After a rollback, the previous release behaves as it always did: it refuses
  the spelling a payment was settled in (this release also stores the key as
  sent), but it still accepts a spelling neither release wrote, e.g. the same
  hash in another case.
- A `paymentProof` with a trailing newline (or any other character outside the
  64 hex digits) is refused.
- `PaidToolServer.execute` (`paid_tool_execute`) returns an `invalid` refusal
  for a malformed proof instead of raising `ValueError`.

## Address encoding (verified against the node)

`PrivK[i] = blake2b-256(seed || uint32be(i))`, public key via Ed25519-Blake2b, address =
`nano_` + fixed-width-52 big-endian base32 of the public key + fixed-width-8 base32 of the
little-endian `blake2b-40(public_key)` checksum.

## Spend-capped sub-wallet (operator-held cap)

See [`docs/SPEND-CAPPED-SUBWALLET.md`](docs/SPEND-CAPPED-SUBWALLET.md) and `examples/spend_policy.py`: three policy lines (per call, per day, allowed receivers), decisions only, no key.

## Status

Built and verified under the Law Ledger (`.ledger/`): blocks 2–15 done.

- Block 2: SDK derive + live read (L0, L1).
- Block 3: SDK send (sign + PoW + publish) with balance + 0.01 XNO/day cap guards (L3).
- Block 4: MCP pay-per-call server — one-time address per request (L4), exactly-once
  `verify_payment` (L5).
- Block 5: end-to-end probe (L6) + evidence gate that journals a payment as `nano_tx`
  only if it comes from an account we do NOT control (L7). `ledger probe` → 88/100.
- Block 6: dollar-priced quotes — the exact XNO for a USD price from the **median of
  three** independent sources, expiring in ≤30s, pure computation (L8, L9).
- Block 7: **Buyer SDK** — owner-signed Ed25519 `Mandate` + capped per-session
  sub-accounts. `SessionWallet` lets an owner delegate *limited, expiring* spending
  authority to an autonomous agent: it verifies the owner signature, the session
  binding, the per-session cap, the 0.01 XNO/day cap and the balance guard before
  any block is broadcast, so a compromised agent cannot drain the wallet (L10, L11).
- Block 12: **self-hostable x402 `exact`-on-`nano` facilitator** — `/supported`,
  `/verify`, `/settle` HTTP surface that verifies every payment proof on **at least
  two independent RPC endpoints** (fails closed if any cannot confirm) and settles
  it with an atomic single-use claim, exactly once (L16, L17). This is the real
  facilitator the x402 spec's "Reference implementations" section describes.
- Block 13: the multi-RPC verifier parses the **real Nano block_info shape**
  (`block_account` / `contents.type` / `contents.destination` / `confirmed:"true"`)
  and confirms a real on-chain send on two independent public RPCs (L18).
- Block 14: the **HTTP 402 Resource Server** — returns `402 Payment Required` with a
  `payment-required` header (one-time nano_ payTo + exact amount) and serves the
  protected result only after the client presents a verified-and-settled
  `payment-signature` (L19, L20). The missing HTTP half of the x402 protocol.
- Block 15: the **MCP paidTool wrapper** (`nano_mcp/paidtool.py`) — `paid_tool_request`
  issues a one-time nano payTo + exact amount, and `paid_tool_execute` verifies the
  proof on two independent RPCs, settles it exactly once, and returns the protected
  tool result — the same handshake the HTTP server runs, exposed to MCP agents (L21,
  L22). Closes the last roadmap-stage-1 deliverable.

L2 (a live funded on-chain send confirmed via rpc.nano.to) is recorded STUCK: no funded
test wallet exists, and the money rules forbid seeking funds. Every real component is
exercised end-to-end through a chain stub; the live-funded confirmation leg is written
but not faked.

## License

MIT, see [LICENSE](LICENSE). The draft package under `draft/x402/` is written for
the x402 project and declares that project's Apache-2.0 license in its own
`package.json`.
