"""The delivery contract, exercised over HTTP."""

import httpx
import pytest

from samadhan.api import create_app
from tests.support_fake import ADVAIT, KABEER, ScriptedLLM, decision_json, user_turns


@pytest.fixture
def http(make_agent, settings):
    def factory(llm=None):
        app = create_app(settings, agent=make_agent(llm or ScriptedLLM()))
        return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://bot")

    return factory


def payload(student=ADVAIT, message="When is my next EMI?", conversation_id="c-123"):
    return {"student_token": student.token, "conversation_id": conversation_id, "message": message}


async def test_ask_returns_the_contract_shape(http):
    async with http(ScriptedLLM(decision_json("answered", "Your next EMI is ₹6,250."))) as client:
        response = await client.post("/ask", json=payload())
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("application/json")
    assert response.json() == {
        "reply": "Your next EMI is ₹6,250.",
        "action": "answered",
        "handoff_summary": "",
    }


@pytest.mark.parametrize("action", ["answered", "clarify", "handoff"])
async def test_every_accepted_action_value_round_trips(http, action):
    summary = "Needs review." if action == "handoff" else ""
    async with http(ScriptedLLM(decision_json(action, "reply", summary))) as client:
        body = (await client.post("/ask", json=payload())).json()
    assert body["action"] == action
    assert bool(body["handoff_summary"]) == (action == "handoff")


async def test_handoff_summary_is_always_present_for_handoffs(http):
    async with http(ScriptedLLM(decision_json("handoff", "Passed on.", ""))) as client:
        body = (await client.post("/ask", json=payload(KABEER, "refund please"))).json()
    assert body["action"] == "handoff" and body["handoff_summary"].strip()


async def test_unknown_token_gets_401_with_a_parseable_contract_body(http):
    async with http() as client:
        response = await client.post(
            "/ask", json={"student_token": "stu_unknown", "conversation_id": "c", "message": "hi"}
        )
    assert response.status_code == 401
    body = response.json()
    assert set(body) == {"reply", "action", "handoff_summary"} and body["action"] == "clarify"
    assert "stu_unknown" not in response.text


async def test_conversation_continues_across_http_requests(http):
    llm = ScriptedLLM(decision_json("clarify", "Which one?"), decision_json("answered", "42/50"))
    async with http(llm) as client:
        await client.post("/ask", json=payload(message="What did I score?", conversation_id="same"))
        second = await client.post("/ask", json=payload(message="Evaluation 2", conversation_id="same"))
    assert second.json()["action"] == "answered"
    assert user_turns(llm.calls[1]) == ["What did I score?", "Evaluation 2"]


async def test_numeric_conversation_id_is_accepted(http):
    async with http() as client:
        response = await client.post("/ask", json={**payload(), "conversation_id": 123})
    assert response.status_code == 200


async def test_missing_conversation_id_is_tolerated(http):
    body = payload()
    del body["conversation_id"]
    async with http() as client:
        assert (await client.post("/ask", json=body)).status_code == 200


async def test_blank_message_gets_a_clarifying_prompt(http):
    llm = ScriptedLLM()
    async with http(llm) as client:
        body = (await client.post("/ask", json=payload(message="   "))).json()
    assert body["action"] == "clarify" and llm.calls == []


@pytest.mark.parametrize(
    "bad", [{}, {"conversation_id": "c", "message": "hi"}, {"student_token": "", "message": "hi"}]
)
async def test_missing_token_is_a_422(http, bad):
    async with http() as client:
        assert (await client.post("/ask", json=bad)).status_code == 422


async def test_malformed_json_is_a_422_not_a_crash(http):
    async with http() as client:
        response = await client.post(
            "/ask", content="{not json", headers={"content-type": "application/json"}
        )
    assert response.status_code == 422


async def test_oversized_message_is_truncated_not_rejected(http):
    llm = ScriptedLLM()
    async with http(llm) as client:
        response = await client.post("/ask", json=payload(message="x" * 50_000))
    assert response.status_code == 200 and len(user_turns(llm.calls[0])[0]) == 4000


async def test_unexpected_server_error_still_returns_a_valid_body(http):
    async with http(ScriptedLLM(RuntimeError("boom"))) as client:
        response = await client.post("/ask", json=payload())
    assert response.status_code == 200 and response.json()["action"] == "handoff"


async def test_healthz(http):
    async with http() as client:
        body = (await client.get("/healthz")).json()
    assert body == {"status": "ok", "llm_configured": True, "support_api_configured": True}


async def test_root_serves_the_chat_page_without_touching_the_contract(http):
    async with http() as client:
        page = await client.get("/")
        assert page.status_code == 200
        assert page.headers["content-type"].startswith("text/html")
        assert "/ask" in page.text
        assert (await client.post("/ask", json=payload())).status_code == 200
