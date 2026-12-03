"""MCP server contract tests (PLAN.md §5.7, M3): schemas, scopes, tenant isolation, error envelope, audit chain,
decision agreement with the ground truth, and real stdio + HTTP transports.

Needs Postgres loaded (`docker compose up -d postgres && uv run python -m load_app_db`); skipped otherwise."""

import hashlib
import json
import os
import socket
import subprocess
import sys
import time
from pathlib import Path

import anyio
import pytest

pytestmark = pytest.mark.anyio
SNAPSHOT = Path(__file__).parent / "snapshots" / "mcp_tools.json"


@pytest.fixture(scope="module")
def anyio_backend():
    return "asyncio"


@pytest.fixture(scope="module")
def env():
    psycopg = pytest.importorskip("psycopg")
    from pydantic import ValidationError

    from settings import Settings

    try:
        s = Settings()
        with psycopg.connect(s.postgres_dsn, connect_timeout=3) as c:
            if c.execute("select count(*) from invoice").fetchone()[0] == 0:
                pytest.skip("app DB empty: run load_app_db")
    except (psycopg.OperationalError, psycopg.errors.UndefinedTable, ValidationError):
        pytest.skip("app DB not available")
    from mcp_server.server import Services

    return s, Services.from_settings(s, "snapshot")


def principal(tenant="wwi", scopes=("read", "write"), name="test-agent"):
    from mcp_server.auth import Principal

    return Principal(tenant, name, "agent", frozenset(scopes))


def client(env, p, limiter=None):
    from mcp.client import Client

    from mcp_server.server import build_server

    s, svc = env
    if limiter is not None:
        svc = type(svc)(svc.settings, svc.screener, svc.erps, limiter)
    return Client(build_server(svc, local_principal=p))


async def call(c, name, **args):
    r = await c.call_tool(name, args)
    return r.is_error, json.loads(r.content[0].text)


# ---------------- contract: schemas are snapshotted (§5.6) ----------------
async def test_tool_schemas_match_snapshot(env):
    async with client(env, principal()) as c:
        tools = {t.name: {"input": t.input_schema, "annotations": t.annotations.model_dump(exclude_none=True, by_alias=True)}
                 for t in (await c.list_tools()).tools}
    if os.getenv("UPDATE_SNAPSHOTS") or not SNAPSHOT.exists():
        SNAPSHOT.parent.mkdir(exist_ok=True)
        SNAPSHOT.write_text(json.dumps(tools, indent=1, sort_keys=True))
    assert tools == json.loads(SNAPSHOT.read_text()), "tool contract changed: bump version or UPDATE_SNAPSHOTS=1"
    assert all(t["annotations"]["readOnlyHint"] for t in tools.values())
    assert not any("tenant" in json.dumps(t["input"]) for t in tools.values()), "tenant must never be an argument"


# ---------------- auth ----------------
async def test_no_principal_is_forbidden(env):
    async with client(env, None) as c:
        err, body = await call(c, "vendor_get_profile", supplier_id="S004")
    assert err and body["code"] == "FORBIDDEN"


async def test_missing_scope_is_forbidden(env):
    async with client(env, principal(scopes=("audit",))) as c:
        err, body = await call(c, "assurance_evaluate_invoice", invoice_id="wwi-inv-0001")
    assert err and body["code"] == "FORBIDDEN" and "read" in body["message"]


async def test_rate_limit(env):
    from mcp_server.auth import RateLimiter

    async with client(env, principal(name="rl"), RateLimiter(2)) as c:
        codes = [(await call(c, "vendor_get_profile", supplier_id="S004"))[1].get("code") for _ in range(3)]
    assert codes[:2] == [None, None] and codes[2] == "RATE_LIMITED"


# ---------------- validation + envelope ----------------
@pytest.mark.parametrize("args, code", [({"supplier_id": "S004", "tenant_id": "nwt"}, "VALIDATION_ERROR"),
                                        ({"supplier_id": "S004'; drop table supplier;--"}, None),
                                        ({"supplier_id": "NOPE"}, "NOT_FOUND")])
async def test_validation_and_error_envelope(env, args, code):
    async with client(env, principal()) as c:
        r = await c.call_tool("vendor_get_profile", args)
    assert r.is_error
    if code:  # SDK-level pydantic rejections (bad pattern) are plain text; ours are the JSON envelope
        body = json.loads(r.content[0].text)
        assert body["code"] == code and set(body) >= {"code", "message", "retryable"}


# ---------------- tenant isolation ----------------
ID_TOOLS = [("intake_classify_document", "document_id", "{t}-oth-0001"), ("intake_detect_duplicate", "document_id", "{t}-inv-0001"),
            ("invoice_extract_fields", "document_id", "{t}-inv-0001"), ("invoice_get", "invoice_id", "{t}-inv-0001"),
            ("assurance_evaluate_invoice", "invoice_id", "{t}-inv-0001")]


@pytest.mark.parametrize("tool, arg, pattern", ID_TOOLS)
async def test_tenant_cannot_read_other_tenant(env, tool, arg, pattern):
    async with client(env, principal("wwi")) as c:
        own_err, _ = await call(c, tool, **{arg: pattern.format(t="wwi")})
        err, body = await call(c, tool, **{arg: pattern.format(t="nwt")})
    assert not own_err
    assert err and body["code"] == "NOT_FOUND"


async def test_listing_only_shows_own_tenant(env):
    for tenant in ("wwi", "nwt"):
        async with client(env, principal(tenant)) as c:
            seen, offset = [], 0
            while offset is not None:
                _, body = await call(c, "intake_list_new", limit=100, offset=offset)
                seen += [d["document_id"] for d in body["items"]]
                offset = body["next_offset"]
        assert seen and all(d.startswith(tenant + "-") for d in seen)


async def test_cross_tenant_resource_is_not_found(env):
    from mcp.shared.exceptions import MCPError

    async with client(env, principal("wwi")) as c:
        assert (await c.read_resource("contract://C-WWI-S004")).contents
        with pytest.raises(MCPError):
            await c.read_resource("contract://C-NWT-S004")


def test_rls_without_tenant_sees_nothing(env):
    import psycopg

    s, _ = env
    with psycopg.connect(s.app_dsn) as conn:
        assert conn.execute("select count(*) from invoice").fetchone()[0] == 0


# ---------------- audit ----------------
async def test_every_call_is_audited_and_chain_verifies(env):
    import psycopg

    s, _ = env
    name = f"audit-{time.time_ns()}"
    async with client(env, principal(name=name)) as c:
        await call(c, "vendor_get_profile", supplier_id="S004")
        await call(c, "vendor_get_profile", supplier_id="NOPE")
    with psycopg.connect(s.postgres_dsn) as conn:
        mine = conn.execute("select action, result_code from audit_event where principal = %s order by id", (name,)).fetchall()
        rows = conn.execute("select tenant_id, ts, principal, action, args_hash, result_code, prev_hash, hash "
                            "from audit_event where tenant_id = 'wwi' order by id").fetchall()
    assert mine == [("vendor_get_profile", "OK"), ("vendor_get_profile", "NOT_FOUND")]
    prev = "0" * 64
    for t, ts, pr, action, ah, rc, prev_hash, h in rows:
        assert prev_hash == prev
        with psycopg.connect(s.postgres_dsn) as conn:  # recompute with Postgres' own timestamp text form
            ts_text = conn.execute("select %s::timestamptz::text", (ts,)).fetchone()[0]
        assert h == hashlib.sha256(f"{prev}|{t}|{ts_text}|{pr}|{action}|{ah}|{rc}".encode()).hexdigest()
        prev = h


# ---------------- end-to-end decisions through the server (on EXTRACTED fields, M4) ----------------
async def test_server_decisions_are_safe_and_accurate(env):
    """Fields now come from OCR/extraction, so a misread may cost a false hold, never an unsafe payment."""
    truth = [json.loads(line) for line in open("data/eval/ground_truth.jsonl")]
    from mcp_server.auth import RateLimiter

    rec = {"approve": "ready_to_pay", "hold": "hold", "reject": "reject"}
    results = []
    for tenant in ("wwi", "nwt"):
        async with client(env, principal(tenant), RateLimiter(10_000)) as c:  # bulk run, not an abuse test
            for d in (d for d in truth if d["tenant_id"] == tenant and d["doc_type"] == "invoice" and d["split"] == "test"):
                _, body = await call(c, "assurance_evaluate_invoice", invoice_id=d["doc_id"])
                results.append((d["doc_id"], rec[d["expected"]["decision"]], body.get("recommendation", body.get("code"))))
    unsafe = [r for r in results if r[2] == "ready_to_pay" and r[1] != "ready_to_pay"]
    accuracy = sum(r[1] == r[2] for r in results) / len(results)
    assert not unsafe, unsafe
    assert accuracy >= 0.95, [r for r in results if r[1] != r[2]][:10]


def test_sanctions_list_reloads_only_when_the_file_changes(env, tmp_path):
    import psycopg

    from load_app_db import load_sanctions

    s, _ = env
    with psycopg.connect(s.postgres_dsn) as conn, conn.cursor() as cur:
        assert load_sanctions(cur, Path(s.sdn_path)) == "unchanged"
        sdn = tmp_path / "sdn.csv"
        sdn.write_text('1,"ACME SANCTIONED LTD",-0-,\n2,"DOE, John",individual,\n')
        assert load_sanctions(cur, sdn) == "loaded 1"  # entities only, individuals never loaded
        conn.rollback()


# ---------------- real transports ----------------
def _free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


async def test_stdio_transport(env):
    from mcp.client import Client
    from mcp.client.stdio import StdioServerParameters

    from load_app_db import issue_token

    s, _ = env
    token = issue_token(s, "wwi", f"stdio-{time.time_ns()}", "agent")
    params = StdioServerParameters(command=sys.executable, args=["-m", "mcp_server.server", "--erp", "snapshot"],
                                   env={**os.environ, "ASSURANCE_TOKEN": token}, cwd=os.getcwd())
    async with Client(params) as c:
        err, body = await call(c, "assurance_evaluate_invoice", invoice_id="wwi-inv-0003")
    assert not err and body["recommendation"] == "reject"


async def test_http_transport_requires_valid_bearer_token(env):
    import httpx2
    from mcp.client import Client
    from mcp.client.streamable_http import streamable_http_client

    from load_app_db import issue_token

    s, _ = env
    port = _free_port()
    url = f"http://127.0.0.1:{port}/mcp"
    proc = subprocess.Popen([sys.executable, "-m", "mcp_server.server", "--http", "--port", str(port), "--erp", "snapshot"],
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        for _ in range(100):
            try:
                socket.create_connection(("127.0.0.1", port), 0.2).close()
                break
            except OSError:
                await anyio.sleep(0.1)
        async with httpx2.AsyncClient() as h:
            assert (await h.post(url, json={})).status_code == 401
            assert (await h.post(url, json={}, headers={"Authorization": "Bearer not-a-token"})).status_code == 401
        token = issue_token(s, "nwt", f"http-{time.time_ns()}", "agent")
        async with httpx2.AsyncClient(headers={"Authorization": f"Bearer {token}"}) as h:
            async with Client(streamable_http_client(url, http_client=h)) as c:
                ok_err, own = await call(c, "invoice_get", invoice_id="nwt-inv-0001")
                err, other = await call(c, "invoice_get", invoice_id="wwi-inv-0001")
        assert not ok_err and own["invoice_id"] == "nwt-inv-0001"
        assert err and other["code"] == "NOT_FOUND"  # tenant came from the token, not the request
    finally:
        proc.terminate()
        proc.wait(10)
