"""MCP-verktygen för kampanjsessionen. Låtsas-appen via httpx.MockTransport: inga anrop till :8000."""

from __future__ import annotations

import json
import re
from pathlib import Path

import httpx
import pytest

from campaign import mcp_server

from .test_mcp_server import PUBLISHING, _call, _tools, app  # noqa: F401  (app är en fixture)

READING = {
    "campaign_candidates", "campaign_brief", "campaign_draft", "list_campaign_sessions",
    "get_campaign_session", "campaign_examples", "campaign_learning", "campaign_taste",
    "list_book_recipes", "get_book_recipe",
}  # fmt: skip
WRITING = {"open_campaign_session", "update_campaign_session", "collect_viral"}
PAID = {"analyse_taste", "start_local_run"}


@pytest.fixture(autouse=True)
def _fresh_process(monkeypatch):
    """Varje test börjar som en ny MCP-process, utan sparad session."""
    monkeypatch.setattr(mcp_server, "_session_id", None)
    monkeypatch.setenv("CLAUDE_CODE_HOST_SESSION_ID", "agare-1")


@pytest.mark.parametrize(
    ("tool", "arguments", "method", "path", "body"),
    [
        ("campaign_candidates", {"limit": 5}, "GET", "/campaign/scout/candidates?limit=5", None),
        ("campaign_brief", {"ref": "kazlic/clips"}, "GET", "/campaign/scout/kazlic%2Fclips/brief", None),
        ("campaign_draft", {"url": "https://contentrewards.com/c/x"}, "GET",
         "/campaign/profiles/draft?url=https%3A%2F%2Fcontentrewards.com%2Fc%2Fx", None),
        ("list_campaign_sessions", {}, "GET", "/campaign/sessions", None),
        ("get_campaign_session", {"session_id": 3}, "GET", "/campaign/sessions/3", None),
        ("open_campaign_session", {"ref": "a/b", "title": "Kazlic", "name": "Kampanj: Kazlic"}, "POST",
         "/campaign/sessions", {"ref": "a/b", "title": "Kazlic", "name": "Kampanj: Kazlic", "take_over": False}),
        ("update_campaign_session", {"session_id": 3, "step": "make", "budget_usd": 0, "waiting": ""}, "PATCH",
         "/campaign/sessions/3", {"step": "make", "budget_usd": 0, "waiting": ""}),
        ("update_campaign_session", {"session_id": 3, "note_kind": "lesson", "note": "Kort hook."}, "PATCH",
         "/campaign/sessions/3", {"note": {"kind": "lesson", "text": "Kort hook."}}),
        ("campaign_examples", {"profile_id": "kazlic"}, "GET", "/campaign/profiles/kazlic/examples", None),
        ("campaign_learning", {"profile_id": "kazlic"}, "GET", "/campaign/profiles/kazlic/learning", None),
        ("campaign_taste", {"profile_id": "kazlic"}, "GET", "/campaign/profiles/kazlic/taste", None),
        ("collect_viral", {"profile_id": "kazlic"}, "POST", "/campaign/profiles/kazlic/viral/collect", None),
        ("analyse_taste", {"profile_id": "kazlic"}, "POST", "/campaign/profiles/kazlic/taste/analyse", None),
        ("list_book_recipes", {"genre": "prat"}, "GET", "/campaign/receptbok?genre=prat", None),
        ("get_book_recipe", {"recipe_id": 7}, "GET", "/campaign/receptbok/7", None),
        ("start_local_run", {"path": "/Volumes/SSD/a.mp4", "profile": "kazlic", "max_s": 30}, "POST",
         "/campaign/runs/local", {"path": "/Volumes/SSD/a.mp4", "profile": "kazlic", "max_s": 30}),
        ("start_run", {"link": " https://www.youtube.com/watch?v=abc ", "profile": "kazlic"}, "POST",
         "/campaign/runs", {"url": "https://www.youtube.com/watch?v=abc", "profile": "kazlic"}),
    ],
)  # fmt: skip
def test_each_tool_calls_its_route(app, tool, arguments, method, path, body):  # noqa: F811
    app.answer = httpx.Response(200, json={"id": 3, "sessions": []})
    result = _call(tool, arguments)
    assert not result.is_error, result.content
    (request,) = app.requests
    assert (request.method, request.url.raw_path.decode()) == (method, path)
    if body is not None:
        assert json.loads(request.content) == body


@pytest.mark.parametrize(
    "link", ["https://clips.twitch.tv/Abc", "https://m.twitch.tv/timmy", "bara text", "file:///etc/hosts"]
)
def test_other_twitch_links_and_plain_text_are_refused_without_a_call(app, link):  # noqa: F811
    assert _call("start_run", {"link": link, "profile": "x"}).is_error
    assert app.requests == []


def test_no_new_tool_posts_joins_or_approves():
    tools = _tools()
    new = READING | WRITING | PAID
    assert new <= set(tools)
    assert not new & PUBLISHING
    for name in new:
        assert not tools[name].annotations.destructive_hint, name
        assert not {"status", "privacy", "privacy_level"} & set(tools[name].input_schema["properties"]), name
    assert not [name for name in tools if "join" in name or "submit" in name and name != "mark_submitted"]


def test_annotations_and_paid_tools():
    tools = _tools()
    for name in READING:
        assert tools[name].annotations.read_only_hint is True, name
    for name in WRITING:
        assert tools[name].annotations.read_only_hint is False, name
    for name in PAID:
        assert tools[name].annotations.open_world_hint is True, name


def test_an_approved_budget_counts_as_yes_for_paid_tools_but_never_for_publishing():
    tools = _tools()
    paid = [tool for tool in tools.values() if tool.description.startswith("Costs money")]
    assert PAID | {"start_run", "analyze_reference"} <= {tool.name for tool in paid}
    for tool in paid:
        assert "(budget_usd above 0) counts as his yes" in " ".join(
            tool.description.split()
        ), tool.name
    for name in PUBLISHING:
        assert "counts as his yes" not in " ".join(tools[name].description.split()), name


def _dummy(schema: dict):
    """Ett giltigt värde för ett fält i ett verktyg."""
    schema = schema.get("anyOf", [schema])[0]
    if "enum" in schema:
        return schema["enum"][0]
    if schema["type"] == "array":
        return [_dummy(schema["items"])]
    return {"integer": 3, "number": 1.5, "boolean": True, "string": "x", "object": {}}[schema["type"]]


def test_no_tool_can_approve_a_budget(app, tmp_path):  # noqa: F811
    """Alla verktyg körs med alla fält ifyllda. Inget når vägen som Robins Approve använder."""
    app.answer = httpx.Response(200, json={"id": 3, "sessions": []})
    png = tmp_path / "x.png"
    png.write_bytes(b"x")
    special = {"link": "2926877904", "png_path": str(png)}
    for name, tool in _tools().items():
        sent = len(app.requests)
        fields = tool.input_schema.get("properties", {})
        result = _call(name, {key: special.get(key, _dummy(schema)) for key, schema in fields.items()})
        assert not result.is_error and len(app.requests) > sent, (name, result.content)
    paths = {(r.method, r.url.path) for r in app.requests}
    assert ("PATCH", "/campaign/sessions/3") in paths
    assert not [path for _, path in paths if path.startswith("/campaign/sessions") and path.endswith("/budget")]


def test_a_budget_is_only_a_proposal_and_take_over_needs_robins_yes():
    tools = _tools()
    described = " ".join(tools["update_campaign_session"].description.split())
    assert "A higher sum is only a proposal" in described and "budget_wanted_usd" in described
    assert "until Robin approves it" in described and "A lower sum applies at once" in described
    assert "take_over" in tools["open_campaign_session"].description
    assert "Robin" in tools["open_campaign_session"].description
    assert "get_book_recipe" in tools["analyze_reference"].description


def _headers(app) -> list[tuple[str | None, str | None]]:  # noqa: F811
    return [(r.headers.get("x-kampanj-owner"), r.headers.get("x-kampanj-session")) for r in app.requests]


def _answer(session_id: int = 4, owner: str = "agare-1", closed_at: str | None = None) -> httpx.Response:
    return httpx.Response(200, json={"id": session_id, "owner": owner, "closed_at": closed_at})


def _open(ref: str = "a/b"):
    return _call("open_campaign_session", {"ref": ref, "title": "A", "name": "A"})


def _sent(app) -> str | None:  # noqa: F811
    """Sessionen som nästa anrop räknas på."""
    _call("summary", {})
    return _headers(app)[-1][1]


def test_the_session_follows_every_call_after_open_also_when_closed(app):  # noqa: F811
    assert _sent(app) is None
    app.answer = _answer()
    assert "agare-1" not in _open().content[0].text
    assert _sent(app) == "4"
    app.answer = _answer(closed_at="2026-12-28T20:00:00+00:00")
    _call("update_campaign_session", {"session_id": 4, "closed": True})
    assert _sent(app) == "4"  # appen svarar 409, så inget betalt anrop går utan ram
    app.answer = _answer(5)
    _open("c/d")
    assert _sent(app) == "5"
    assert {owner for owner, _ in _headers(app)} == {"agare-1"}


@pytest.mark.parametrize("tool", ["get_campaign_session", "update_campaign_session"])
def test_after_a_restart_the_own_session_is_found_again(app, tool):  # noqa: F811
    app.answer = _answer(owner="nagon-annan")
    _call("get_campaign_session", {"session_id": 4})
    assert _sent(app) is None
    app.answer = _answer()
    _call(tool, {"session_id": 4})
    assert _sent(app) == "4"


def test_a_refused_or_lost_session_never_makes_paid_calls_free(app):  # noqa: F811
    app.answer = _answer()
    _open()
    app.answer = httpx.Response(409, json={"detail": "The campaign is taken by B."})
    assert _open("c/d").is_error
    assert _call("update_campaign_session", {"session_id": 4, "closed": True}).is_error
    app.answer = _answer(owner="den-som-tog-over")
    assert "den-som-tog-over" not in _call("get_campaign_session", {"session_id": 4}).content[0].text
    assert _sent(app) == "4"  # appen svarar 409, så inget betalt anrop går utan ram


def test_the_owners_are_not_shown_in_the_list(app):  # noqa: F811
    app.answer = httpx.Response(200, json={"sessions": [{"id": 1, "owner": "hemlig", "free": True}], "lessons": []})
    text = _call("list_campaign_sessions", {}).content[0].text
    assert "hemlig" not in text and json.loads(text)["sessions"] == [{"id": 1, "free": True}]


def test_against_the_real_routes(settings, monkeypatch):
    """Öppna, spara, neka en annan ägare och stäng, genom appens riktiga vägar."""
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from campaign import api, kampanjsession_api

    web = FastAPI()
    web.include_router(kampanjsession_api.router)
    web.add_middleware(kampanjsession_api.SessionGuard)
    web.post("/campaign/profiles/{profile_id}/taste/analyse")(lambda profile_id: {"started": True})
    web.dependency_overrides[api.get_settings] = lambda: settings
    monkeypatch.setattr(mcp_server, "http_client", lambda: TestClient(web, base_url=mcp_server.BASE_URL))
    monkeypatch.setattr(mcp_server, "api_key", lambda: None)

    first = json.loads(_open().content[0].text)["id"]
    saved = _call("update_campaign_session", {
        "session_id": first, "step": "join", "next_step": "Skapa kampanjen", "waiting": "Robin: gå med",
        "tiktok": "@klipp", "note_kind": "choice", "note": "Bäst betalt"})  # fmt: skip
    assert not saved.is_error, saved.content
    session = json.loads(_call("get_campaign_session", {"session_id": first}).content[0].text)
    assert (session["step"], session["tiktok"]) == ("join", "klipp")
    assert [n["text"] for n in session["notes"]] == ["Bäst betalt"]
    assert json.loads(_call("update_campaign_session", {"session_id": first, "waiting": ""}).content[0].text)[
        "waiting"] is None  # fmt: skip

    monkeypatch.setenv("CLAUDE_CODE_HOST_SESSION_ID", "agare-2")
    assert _open().is_error
    assert _call("update_campaign_session", {"session_id": first, "next_step": "x"}).is_error
    monkeypatch.setenv("CLAUDE_CODE_HOST_SESSION_ID", "agare-1")
    assert not _call("update_campaign_session", {"session_id": first, "closed": True}).is_error
    refused = _call("analyse_taste", {"profile_id": "kazlic"})
    assert refused.is_error and "closed" in refused.content[0].text
    again = json.loads(_open().content[0].text)  # samma kampanj igen: en ny session med tomt minne
    assert again["id"] != first and (again["notes"], again["budget_usd"]) == ([], 0)
    assert not _call("analyse_taste", {"profile_id": "kazlic"}).is_error
    assert not _open("c/d").is_error


def _restart(monkeypatch) -> None:
    """Claude Code startar om MCP-servern: numret glöms, ägaren är kvar."""
    monkeypatch.setattr(mcp_server, "_session_id", None)


@pytest.fixture
def real_app(settings, monkeypatch):
    """Den riktiga appen med SessionGuard. Inget jobb får starta och inget får hämtas."""
    from fastapi.testclient import TestClient

    from campaign import api
    from campaign.scout import Scout
    from clipsmith.api.app import app as web
    from clipsmith.api.deps import get_db

    monkeypatch.delenv("CLIPSMITH_API_KEY", raising=False)
    monkeypatch.setattr(Scout, "run_once", lambda self: None)
    monkeypatch.setitem(web.dependency_overrides, api.get_settings, lambda: settings)
    monkeypatch.setitem(web.dependency_overrides, get_db, lambda: None)
    client = TestClient(web, base_url=mcp_server.BASE_URL, raise_server_exceptions=False)
    monkeypatch.setattr(mcp_server, "http_client", lambda: client)
    monkeypatch.setattr(mcp_server, "api_key", lambda: None)
    return client


@pytest.mark.parametrize("lost", ["closed", "taken over"])
def test_after_a_restart_a_lost_session_never_makes_paid_calls_free(real_app, monkeypatch, lost):
    mine = json.loads(_open().content[0].text)["id"]
    if lost == "closed":
        assert not _call("update_campaign_session", {"session_id": mine, "closed": True}).is_error
    else:
        monkeypatch.setenv("CLAUDE_CODE_HOST_SESSION_ID", "agare-2")
        taken = {"ref": "a/b", "title": "A", "name": "B", "take_over": True}
        assert not _call("open_campaign_session", taken).is_error
        monkeypatch.setenv("CLAUDE_CODE_HOST_SESSION_ID", "agare-1")
    _restart(monkeypatch)
    refused = _call("refresh_scout", {})
    assert refused.is_error and "409" in refused.content[0].text
    assert "open_campaign_session" in refused.content[0].text
    assert not _call("list_campaign_sessions", {}).is_error  # läsa går alltid
    assert not _open("c/d").is_error  # öppna också, och då gäller den nya sessionens ram
    _restart(monkeypatch)
    assert "cost frame" in _call("refresh_scout", {}).content[0].text


def test_a_claude_session_without_a_campaign_works_as_before(real_app, monkeypatch):
    _open()
    monkeypatch.setenv("CLAUDE_CODE_HOST_SESSION_ID", "vanlig")
    _restart(monkeypatch)
    assert not _call("refresh_scout", {}).is_error


def _paid_calls() -> list[tuple[str, dict]]:
    """Varje verktyg som kostar pengar, med alla fält ifyllda. chat_send har två vägar."""
    calls = [("chat_send", {"profile_id": "x", "message": "x"})]
    for name, tool in _tools().items():
        if tool.description.startswith("Costs money"):
            fields = tool.input_schema.get("properties", {})
            calls.append((name, {k: "2926877904" if k == "link" else _dummy(v) for k, v in fields.items()}))
    return calls


def test_every_paid_tool_says_no_at_once_without_a_frame(real_app, settings):
    from campaign.budget import budget_from_settings, session_scope

    calls = _paid_calls()
    before = {str(call): _call(*call).content[0].text for call in calls}  # en vanlig Claude-session
    assert not [text for text in before.values() if "cost frame" in text]

    one = json.loads(_open().content[0].text)["id"]

    def refused(reason: str) -> list[str]:
        """Verktygen som inte nekas med skälet och med vad Robin ska göra."""
        texts = {call[0]: _call(*call).content[0].text for call in calls}
        return [name for name, text in texts.items()
                if not (reason in text and "Robin approves it" in text and "start page" in text)]  # fmt: skip

    assert refused("no approved cost frame") == []
    assert not _call("update_campaign_session", {"session_id": one, "budget_usd": 1}).is_error
    assert refused("no approved cost frame") == []  # bara ett förslag
    assert real_app.post(f"/campaign/sessions/{one}/budget", json={"usd": 1}).status_code == 200
    # med en ram är svaret detsamma som utan session
    assert {str(call): _call(*call).content[0].text for call in calls} == before
    with session_scope(one):
        budget_from_settings(settings).record_apify(1, "test")
    assert refused("cost frame is spent") == []


@pytest.mark.parametrize(
    ("host", "own", "expected"), [("h", "s", "h"), ("", "s", "s"), (None, "s", "s")]
)
def test_the_owner_is_the_host_session_or_the_session(app, monkeypatch, host, own, expected):  # noqa: F811
    monkeypatch.delenv("CLAUDE_CODE_HOST_SESSION_ID")
    if host is not None:
        monkeypatch.setenv("CLAUDE_CODE_HOST_SESSION_ID", host)
    monkeypatch.setenv("CLAUDE_CODE_SESSION_ID", own)
    _call("summary", {})
    assert _headers(app) == [(expected, None)]


def test_without_a_claude_session_the_process_has_one_owner(app, monkeypatch):  # noqa: F811
    monkeypatch.delenv("CLAUDE_CODE_HOST_SESSION_ID")
    monkeypatch.delenv("CLAUDE_CODE_SESSION_ID", raising=False)
    _call("summary", {})
    _call("summary", {})
    (first, _), (second, _) = _headers(app)
    assert first and first == second


def test_the_real_brief_route_decodes_the_slash(settings, monkeypatch):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from campaign import api, scout_api
    from campaign.scout import Scout

    with Scout(settings)._db() as db:
        db.execute("INSERT INTO scout_campaigns (ref, data) VALUES ('kazlic/clips', '{}')")
    web = FastAPI()
    web.include_router(scout_api.router)
    web.dependency_overrides[api.get_settings] = lambda: settings
    monkeypatch.setattr(mcp_server, "http_client", lambda: TestClient(web, base_url=mcp_server.BASE_URL))
    monkeypatch.setattr(mcp_server, "api_key", lambda: None)
    result = _call("campaign_brief", {"ref": "kazlic/clips"})
    assert not result.is_error, result.content
    assert json.loads(result.content[0].text)["ref"] == "kazlic/clips"
    assert "candidates" in json.loads(_call("campaign_candidates", {"limit": 3}).content[0].text)


SKILL = Path(__file__).resolve().parent.parent / ".claude" / "skills" / "kampanj" / "SKILL.md"


def test_the_skill_only_names_tools_that_exist():
    text = SKILL.read_text(encoding="utf-8")
    prefixes = "campaign|check|list|account|refresh|open|update|create|get|save|collect|analy[sz]e|start|clip|edit|finish|send|schedule|tiktok|add|mark"
    named = set(re.findall(rf"`((?:{prefixes})_[a-z_]+)`", text))
    assert {"open_campaign_session", "campaign_brief", "schedule_upload"} <= named
    assert named - {"open_id"} <= set(_tools())  # open_id är ett fält, inte ett verktyg


def test_the_skills_campaign_yaml_marks_the_clip_as_paid_exactly_once(tmp_path):
    from campaign.caption import build_caption, check_caption
    from campaign.profile import load_profile

    yaml = re.search(r"```yaml\n(.*?)```", SKILL.read_text(encoding="utf-8"), re.DOTALL).group(1)
    (tmp_path / "x.yaml").write_text(f"name: x\nstreamer: X\n{yaml}", encoding="utf-8")
    profile = load_profile("x", tmp_path)
    caption = build_caption("Han säger det rakt ut", profile)
    assert caption.startswith("#ad ") and caption.split().count("#ad") == 1
    assert check_caption(caption, profile) == []
    assert check_caption(caption.removeprefix("#ad "), profile) == ["Caption is missing '#ad'."]
    assert profile.text == "#ad" and profile.text_required and profile.hook_text
