import httpx
import pytest

from samadhan.support_api import InvalidStudentToken, SourceUnavailable, SupportAPI, SupportAPIError
from tests.support_fake import ADVAIT, API_KEY, BASE_URL, KABEER, SAANVI, STUDENTS


def student_calls(server, suffix: str) -> int:
    """Count requests to a per-student resource (the handbook also has a 'fees' article)."""
    return sum(c.startswith("/students/") and c.split("?")[0].endswith(suffix) for c in server.calls)


class TestSession:
    async def test_resolves_identity_and_sends_both_credentials(self, api, server):
        session = await api.session(ADVAIT.token)
        assert (session.student_id, session.batch_id, session.roll_no) == (418273, 101, "FSW24-0101")
        assert server.headers[0]["X-API-Key"] == API_KEY
        assert server.headers[0]["X-Student-Token"] == ADVAIT.token

    async def test_unknown_token_is_rejected(self, api):
        with pytest.raises(InvalidStudentToken):
            await api.session("stu_does_not_exist")

    async def test_bad_api_key_is_a_configuration_error_not_a_student_error(self, server):
        async with httpx.AsyncClient(transport=server.transport) as client:
            bad = SupportAPI(BASE_URL, "wrong-key", client=client, retries=0)
            with pytest.raises(SupportAPIError) as caught:
                await bad.session(ADVAIT.token)
            assert not isinstance(caught.value, InvalidStudentToken)

    async def test_session_is_cached(self, api, server):
        await api.session(ADVAIT.token)
        await api.session(ADVAIT.token)
        assert server.calls.count("/session") == 1


class TestSnapshot:
    async def test_loads_every_source_and_follows_attendance_pagination(self, api, server):
        session = await api.session(ADVAIT.token)
        snap = await api.snapshot(ADVAIT.token, session)
        assert snap.issues == {}
        assert len(snap.attendance) == 50  # 3 pages of up to 20
        assert any("attendance?per_page=20" in c for c in server.calls)
        assert any("page=3" in c for c in server.calls)
        assert len(snap.handbook) == 9
        assert snap.fees["plan"] == "emi" and len(snap.lectures) == 67

    @pytest.mark.parametrize("student", STUDENTS, ids=lambda s: s.key)
    async def test_only_the_callers_own_resources_are_requested(self, api, server, student):
        """The customer API does not isolate students, so our own requests must."""
        session = await api.session(student.token)
        await api.snapshot(student.token, session)
        others = {s.student_id for s in STUDENTS} - {student.student_id}
        other_batches = {s.batch_id for s in STUDENTS} - {student.batch_id}
        for call in server.calls:
            path = call.split("?")[0]
            assert path != "/students", "the global student lookup must never be used"
            assert not any(f"/students/{sid}" in path for sid in others), call
            assert not any(f"/batches/{bid}" in path for bid in other_batches), call

    async def test_failed_source_is_recorded_after_retries_and_the_rest_still_loads(self, api, server):
        session = await api.session(SAANVI.token)
        snap = await api.snapshot(SAANVI.token, session)
        assert snap.fees is None and "fees" in snap.issues
        assert snap.attendance and snap.policies and snap.batch  # unaffected sources are intact
        assert student_calls(server, "/fees") == 3  # 1 try + 2 retries

    async def test_transient_error_is_retried_and_succeeds(self, api, server):
        server.script_statuses("/fees", [500, 200])
        session = await api.session(ADVAIT.token)
        snap = await api.snapshot(ADVAIT.token, session)
        assert snap.fees is not None and snap.issues == {}
        assert student_calls(server, "/fees") == 2

    async def test_client_errors_are_not_retried(self, api, server):
        server.script_statuses("/tickets", [404])
        session = await api.session(ADVAIT.token)
        snap = await api.snapshot(ADVAIT.token, session)
        assert snap.tickets is None and "tickets" in snap.issues
        assert student_calls(server, "/tickets") == 1

    async def test_token_expiring_mid_snapshot_is_surfaced(self, api, server):
        session = await api.session(ADVAIT.token)
        server.script_statuses("/fees", [401])
        with pytest.raises(InvalidStudentToken):
            await api.snapshot(ADVAIT.token, session)

    async def test_complete_snapshot_is_cached_but_degraded_one_is_not(self, api, server):
        advait = await api.session(ADVAIT.token)
        await api.snapshot(ADVAIT.token, advait)
        calls = len(server.calls)
        await api.snapshot(ADVAIT.token, advait)
        assert len(server.calls) == calls  # served from cache

        saanvi = await api.session(SAANVI.token)
        await api.snapshot(SAANVI.token, saanvi)
        fee_calls = student_calls(server, "/fees")
        await api.snapshot(SAANVI.token, saanvi)
        assert student_calls(server, "/fees") > fee_calls  # retried next turn

    async def test_handbook_is_fetched_once_and_shared_across_students(self, api, server):
        for student in (ADVAIT, KABEER):
            session = await api.session(student.token)
            await api.snapshot(student.token, session)
        assert server.calls.count("/handbook") == 1

    async def test_network_timeouts_are_treated_as_unavailable(self):
        def handler(request: httpx.Request) -> httpx.Response:
            raise httpx.ConnectTimeout("boom", request=request)

        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            broken = SupportAPI(BASE_URL, API_KEY, client=client, retries=1, backoff=0)
            with pytest.raises(SourceUnavailable):
                await broken.session(ADVAIT.token)


async def test_handbook_slugs_cannot_escape_the_handbook_path():
    requested: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        requested.append(path)
        if path.endswith("/handbook"):
            return httpx.Response(
                200, json={"data": [{"slug": "fees"}, {"slug": "../students/1"}, {"slug": "a b"}]}
            )
        return httpx.Response(200, json={"slug": "fees", "title": "t", "body_md": "body"})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        api = SupportAPI(BASE_URL, API_KEY, client=client)
        articles = await api._load_handbook("tok")
    assert [a["slug"] for a in articles] == ["fees"]
    article_requests = [p for p in requested if "/handbook/" in p]
    assert [p.rsplit("/handbook/", 1)[1] for p in article_requests] == ["fees"]  # no traversal, no spaces
