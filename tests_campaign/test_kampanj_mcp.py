"""MCP-verktygen för kampanjsessionen. Låtsas-appen via httpx.MockTransport: inga anrop till :8000."""

from __future__ import annotations

import json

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
        assert "budget Robin approved for your open campaign session counts as his yes" in " ".join(
            tool.description.split()
        ), tool.name
    for name in PUBLISHING:
        assert "counts as his yes" not in " ".join(tools[name].description.split()), name


def test_budget_and_take_over_need_robins_yes():
    tools = _tools()
    assert "Robin" in tools["update_campaign_session"].description
    assert "budget_usd" in tools["update_campaign_session"].description
    assert "take_over" in tools["open_campaign_session"].description
    assert "Robin" in tools["open_campaign_session"].description
    assert "get_book_recipe" in tools["analyze_reference"].description


def _headers(app) -> list[tuple[str | None, str | None]]:  # noqa: F811
    return [(r.headers.get("x-kampanj-owner"), r.headers.get("x-kampanj-session")) for r in app.requests]


def test_the_session_follows_every_call_after_open_until_closed(app):  # noqa: F811
    _call("summary", {})
    app.answer = httpx.Response(201, json={"id": 4})
    opened = _call("open_campaign_session", {"ref": "a/b", "title": "A", "name": "A"})
    assert "agare-1" not in opened.content[0].text
    _call("start_run", {"link": "2926877904", "profile": "x"})
    _call("update_campaign_session", {"session_id": 4, "closed": True})
    _call("summary", {})
    assert _headers(app) == [
        ("agare-1", None), ("agare-1", None), ("agare-1", "4"), ("agare-1", "4"), ("agare-1", None),
    ]  # fmt: skip


def test_a_refused_open_or_close_keeps_the_session(app):  # noqa: F811
    app.answer = httpx.Response(201, json={"id": 4})
    _call("open_campaign_session", {"ref": "a/b", "title": "A", "name": "A"})
    app.answer = httpx.Response(409, json={"detail": "Kampanjen sköts av Kampanj: B."})
    assert _call("open_campaign_session", {"ref": "c/d", "title": "C", "name": "C"}).is_error
    assert _call("update_campaign_session", {"session_id": 4, "closed": True}).is_error
    _call("start_run", {"link": "2926877904", "profile": "x"})
    # Öppna skickas utan sessionen: en stängd session får annars 409 och kan aldrig öppna en ny.
    assert [session for _, session in _headers(app)] == [None, None, "4", "4"]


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
