"""Agent layer: routing, default-deny tool policy, tool validation, orchestrator answers with citations through the
HTTP API (conversations, streaming, ownership), A2A endpoints with the official client, hybrid retrieval with a
stand-in embedder. No language model is called here (LLM_PROVIDER=none): answers are the extractive, cited ones."""

import asyncio

import pytest

from test_platform import PW, login  # noqa: F401 - shared sign-in helper
from test_platform import api  # noqa: F401 - module fixture reused


def test_routing_rules_pick_the_right_agents():
    from agents.specialists import route

    assert route("Why is C-0123456789 on hold?")[0] == "audit"
    assert "procurement" in route("What is still open on PO 1234?")
    assert "payments" in route("Which payments are due this week?")
    assert route("hello there") == ["knowledge"]
    assert route("What does our policy say about price tolerance and who may approve?") == ["knowledge"]


def test_policy_lookup_finds_the_approval_section():
    from agents.tools import policy_lookup

    secs = [s["section"] for s in policy_lookup(None, "who may approve an invoice?")]
    assert any("Approval" in s for s in secs)


def test_tool_policy_is_default_deny():
    from agents.policy import AGENT_TOOLS, authorize
    from agents.tools import TOOLS
    from services.runtime import AppError
    from conftest import principal

    assert set().union(*AGENT_TOOLS.values()) <= set(TOOLS), "policy names a tool that does not exist"
    with pytest.raises(AppError) as e:
        authorize("knowledge", "po_status", principal())
    assert e.value.code == "FORBIDDEN"
    with pytest.raises(AppError):
        authorize("unknown-agent", "search_documents", principal())
    with pytest.raises(AppError):
        authorize("knowledge", "search_documents", principal(scopes=("write",)))  # no read scope
    authorize("knowledge", "search_documents", principal())


def test_tool_arguments_are_validated():
    from agents import tools
    from services.runtime import AppError

    for name, args in (("nope", {}), ("po_status", {}), ("po_status", {"po_number": 1, "extra": 2})):
        with pytest.raises(AppError) as e:
            tools.call(None, name, args)
        assert e.value.code == "VALIDATION_ERROR"


def test_assistant_answers_with_citations_and_keeps_the_conversation_private(api):  # noqa: F811
    clerk = login(api, "clerk")
    case_id = clerk.get("/v1/cases").json()["items"][0]["case_id"]
    conv = clerk.post("/v1/assistant/conversations", json={}).json()["conversation_id"]
    r = clerk.post(f"/v1/assistant/conversations/{conv}/messages", json={"text": f"Why is {case_id} in its state?"})
    assert r.status_code == 200, r.text
    out = r.json()
    assert out["agents"][0]["agent"] == "audit" and out["agents"][0]["calls"][0]["tool"] == "case_status"
    assert out["mode"] == "extractive" and out["citations"], "no model: answer is the cited facts"
    assert any(c.get("case_id") == case_id for c in out["citations"])
    assert out["proposals"][0] == {"kind": "open_case", "case_id": case_id, "label": f"Open case {case_id}",
                                   "note": out["proposals"][0]["note"]}
    turns = clerk.get(f"/v1/assistant/conversations/{conv}").json()["turns"]
    assert [t["role"] for t in turns] == ["user", "assistant"] and turns[1]["data"]["citations"]
    assert clerk.get("/v1/assistant/conversations").json()["items"][0]["conversation_id"] == conv
    other = login(api, "auditor")
    assert other.get(f"/v1/assistant/conversations/{conv}").status_code == 404, "another user's conversation"
    assert other.post(f"/v1/assistant/conversations/{conv}/messages", json={"text": "hi there"}).status_code == 404


def test_assistant_streams_progress_then_the_answer(api):  # noqa: F811
    import json

    c = login(api, "payments")
    conv = c.post("/v1/assistant/conversations", json={"title": "dues"}).json()["conversation_id"]
    with c.stream("POST", f"/v1/assistant/conversations/{conv}/stream", json={"text": "What payments are due in 30 days?"}) as r:
        events = [json.loads(line[6:]) for line in r.iter_lines() if line.startswith("data: ")]
    kinds = [e["type"] for e in events]
    assert kinds[0] == "route" and "agent_start" in kinds and kinds[-1] == "done"
    done = events[-1]
    assert done["agents"][0]["calls"][0]["tool"] == "payments_due"
    assert "never moves money" in done["answer"]


def test_agents_list_shows_orchestrator_specialists_and_their_tools(api):  # noqa: F811
    agents = {a["name"]: a for a in login(api, "clerk").get("/v1/assistant/agents").json()["agents"]}
    assert agents["assistant"]["kind"] == "orchestrator"
    assert agents["procurement"]["tools"] == ["contract_terms", "po_status", "sanctions_check", "supplier_info"]


def test_a2a_agent_card_and_message_with_the_official_client(api, svc):  # noqa: F811
    import httpx

    from agents.bus import _send
    from load_reference import issue_token

    card = api.get("/a2a/procurement/.well-known/agent-card.json").json()
    assert card["name"] == "Procurement agent" and {s["id"] for s in card["skills"]} >= {"po_status"}
    assert "bearer" in card["securitySchemes"]

    token = issue_token(svc.settings, "wwi", "a2a-test-agent", "agent")
    base = svc.settings.public_base_url.rstrip("/")

    async def ask(tok: str, agent: str, text: str) -> str:
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=api.app), base_url=base, timeout=30) as h:
            return await _send(f"{base}/a2a/{agent}", text, tok, httpx_client=h)

    reply = asyncio.run(ask(token, "payments", "What is due in 7 days?"))
    assert "queued payment(s) due by" in reply
    assert "FORBIDDEN" in asyncio.run(ask("", "assistant", "What is due?")), "no token: no data"


class FakeEmbedder:
    """Deterministic stand-in: a bag of letters, so similar words get similar vectors (no model needed)."""
    model = "test-letters"

    def embed(self, texts, timeout=60):
        out = []
        for t in texts:
            v = [0.0] * 26
            for ch in t.lower():
                if "a" <= ch <= "z":
                    v[ord(ch) - 97] += 1.0
            out.append([x + 0.001 for x in v])
        return out


def test_hybrid_retrieval_embeds_new_chunks_and_fuses_keyword_and_vector(svc, seeded):
    from retrieval.hybrid import HybridRetriever, embed_pending
    from services.db import tenant_tx

    with tenant_tx(svc.settings.app_dsn, "wwi", svc.settings) as conn:
        added = embed_pending(conn, FakeEmbedder(), limit=500)
        assert added > 0
        assert embed_pending(conn, FakeEmbedder(), limit=500) == 0, "already embedded chunks are skipped"
        kw_only = HybridRetriever(None).search(conn, "invoice", 5)
        both = HybridRetriever(FakeEmbedder()).search(conn, "invoice", 5)
        assert kw_only and both
        assert both[0].score >= kw_only[0].score, "a chunk found by both retrievers ranks higher"
    with tenant_tx(svc.settings.app_dsn, "nwt", svc.settings) as conn:
        hits = HybridRetriever(FakeEmbedder()).search(conn, "invoice", 50)
        assert all(h.document_id not in {d["result"]["document_id"] for d in seeded["wwi"]} for h in hits), "tenant leak"


def test_masterdata_drop_folder_becomes_a_preview_for_an_admin(svc, seeded, tmp_path, monkeypatch):
    import jobs
    from services import excel
    from services.db import tenant_tx
    from services.runtime import Ctx

    monkeypatch.setattr(svc.settings, "masterdata_inbox", str(tmp_path))
    with tenant_tx(svc.settings.app_dsn, "wwi", svc.settings) as conn:
        from conftest import principal
        data = excel.export_entity(Ctx(svc, principal(scopes=("read", "admin")), conn), "suppliers")
    (tmp_path / "wwi" / "suppliers").mkdir(parents=True)
    (tmp_path / "wwi" / "suppliers" / "vendors.xlsx").write_bytes(data)
    (tmp_path / "wwi" / "suppliers" / "broken.xlsx").write_bytes(b"not a spreadsheet")
    out = jobs.job_masterdata(svc, "wwi")
    results = {f["file"]: f["result"] for f in out["files"]}
    assert ":" in results["broken.xlsx"], "a bad file is refused with its reason"
    assert not list((tmp_path / "wwi" / "suppliers").glob("*.xlsx")), "processed files leave the inbox"
    with tenant_tx(svc.settings.app_dsn, "wwi", svc.settings) as conn:
        b = conn.execute("select status, created_by from import_batch where batch_id = %s", (results["vendors.xlsx"],)).fetchone()
        assert b["status"] == "preview" and b["created_by"] == "scheduler", "nothing is applied without a person"


def test_sanctions_refresh_refuses_a_bad_download(svc, monkeypatch):
    import httpx

    import jobs

    monkeypatch.setattr(svc.settings, "sanctions_refresh_url", "https://example.invalid/sdn.csv")
    monkeypatch.setattr(httpx, "get", lambda *a, **k: httpx.Response(200, content=b"<html>maintenance</html>",
                                                                     request=httpx.Request("GET", a[0])))
    with pytest.raises(ValueError, match="does not look like the SDN CSV"):
        jobs.job_sanctions(svc)


def test_small_talk_asks_no_agent():
    from agents.specialists import route
    for t in ("hi", "Hello!", "thanks", "who are you?", "ok"):
        assert route(t) == [], t
    assert route("which invoices mention a late fee") == ["knowledge"]
