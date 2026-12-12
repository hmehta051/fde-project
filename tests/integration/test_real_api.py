"""Runs against the real customer API (read-only). Opt in with: pytest -m integration"""

import json

import pytest

from samadhan.api import build_agent
from samadhan.config import Settings
from samadhan.facts import build_facts
from samadhan.support_api import InvalidStudentToken
from samadhan.timeutil import now_ist
from tests.support_fake import ADVAIT, KABEER, SAANVI
from tests.unit.test_facts import FORBIDDEN_EVERYWHERE

pytestmark = pytest.mark.integration


@pytest.fixture(scope="module")
def settings() -> Settings:
    cfg = Settings.from_env()
    if not cfg.support_api_key:
        pytest.skip("SUPPORT_API_KEY not configured")
    return cfg


@pytest.fixture
async def api(settings):
    _, client = build_agent(settings)
    yield client
    await client.aclose()


async def test_practice_tokens_resolve_to_the_documented_students(api):
    names = {s.key: (await api.session(s.token)).name for s in (ADVAIT, SAANVI, KABEER)}
    assert names == {"advait": "Advait Kelkar", "saanvi": "Saanvi Iyengar", "kabeer": "Kabeer Talwar"}


async def test_unknown_token_is_rejected(api):
    with pytest.raises(InvalidStudentToken):
        await api.session("stu_00000000000000000000000")


@pytest.mark.parametrize("student", [ADVAIT, SAANVI, KABEER], ids=lambda s: s.key)
async def test_snapshot_builds_a_clean_bounded_context(api, student):
    session = await api.session(student.token)
    snapshot = await api.snapshot(student.token, session)
    facts = build_facts(snapshot, now_ist())
    text = json.dumps(facts, ensure_ascii=False)
    assert [n for n in FORBIDDEN_EVERYWHERE if n in text] == []
    assert 500 < len(text) < 60_000
    assert len(snapshot.handbook) == 9
    # Whatever the API is doing today, a failed source must be reported rather than silently empty.
    assert set(snapshot.issues) == {name for name in ("fees",) if facts[name] == {"available": False}}


async def test_documented_facts_for_advait(api):
    session = await api.session(ADVAIT.token)
    facts = build_facts(await api.snapshot(ADVAIT.token, session), now_ist())
    assert facts["attendance"]["recent_classes"]
    assert facts["attendance"]["mandatory_classes_held"] >= 43
    released = [r["title"] for r in facts["assignments_and_evaluations"]["evaluations"]["released_results"]]
    assert released[:2] == ["Evaluation 1 — HTML, CSS & Git", "Evaluation 2 — JavaScript Fundamentals"]
    assert not any("Evaluation 3" in t for t in released)


async def test_documented_facts_for_kabeer(api):
    session = await api.session(KABEER.token)
    facts = build_facts(await api.snapshot(KABEER.token, session), now_ist())
    assert (facts["module_progress"]["modules_completed"], facts["module_progress"]["modules_total"]) == (
        5,
        12,
    )
    assert facts["class_schedule"]["live_classes"] is False
    assert facts["batch"]["refund_window"]["still_open"] is False
