"""Fas 5 (A11): MCP-verktygen för receptet anropar rätt vägar i appen. Låtsas-appen, inga anrop till :8000."""
# ruff: noqa: F811  (fixturerna importeras från andra testfiler)

from __future__ import annotations

import json

import pytest

from .test_mcp_server import _call, _tools, app  # noqa: F401  (fixturen)

RECIPE = {"version": 3, "clip_id": 5, "tracks": []}


@pytest.mark.parametrize(
    ("tool", "arguments", "method", "path", "body"),
    [
        ("get_recipe", {"clip_id": 5}, "GET", "/campaign/clips/5/edit", None),
        ("start_editing", {"clip_id": 5}, "POST", "/campaign/clips/5/editing", None),
        (
            "save_recipe",
            {"clip_id": 5, "recipe": RECIPE, "base_version": 3},
            "PUT",
            "/campaign/clips/5/edit",
            {"recipe": RECIPE, "base_version": 3},
        ),
        (
            "auto_cuts",
            {"clip_id": 5, "kind": "fillers", "base_version": 3},
            "POST",
            "/campaign/clips/5/edit/auto-cuts",
            {"kind": "fillers", "base_version": 3},
        ),
        ("finish_editing", {"clip_id": 5}, "POST", "/campaign/clips/5/edit/done", None),
        ("list_music", {"clip_id": 5}, "GET", "/campaign/music", None),
    ],
)
def test_a11_recipe_tools_call_the_right_route(app, tool, arguments, method, path, body) -> None:  # noqa: F811
    result = _call(tool, arguments)
    assert not result.is_error, result
    (request,) = app.requests
    assert (request.method, request.url.path) == (method, path)
    if tool == "list_music":  # klippets kampanj väljer låtarna
        assert request.url.params["clip_id"] == "5"
    if body is not None:
        assert json.loads(request.content) == body


def test_recipe_tools_have_the_right_annotations() -> None:
    tools = _tools()
    for name in ("get_recipe", "list_music"):
        assert tools[name].annotations.read_only_hint is True, name
    for name in ("save_recipe", "start_editing", "auto_cuts", "finish_editing"):
        assert tools[name].annotations.read_only_hint is False, name
        assert tools[name].annotations.open_world_hint is False, name
    described = tools["save_recipe"].description
    assert "captions" in described and "base_version" in described and "keyframes" in described
    assert "Robin" in tools["finish_editing"].description
