"""General på och av (beslut 8): GET /campaign/general/settings ger active, PUT /campaign/general/active sparar
raden active i profiles/_ingen.yaml och rör inget annat i filen."""

# ruff: noqa: F811  (fixturerna importeras)
from __future__ import annotations

from .test_general import KEY, client, general  # noqa: F401  (fixturer)


def test_general_is_on_when_the_file_has_no_active(client) -> None:
    assert client.get("/campaign/general/settings").json()["active"] is True


def test_general_can_be_turned_off_and_on_and_the_rest_of_the_file_is_kept(client, general) -> None:
    path = general.profiles_dir / "_ingen.yaml"
    before = path.read_text()

    off = client.put("/campaign/general/active", json={"active": False}, headers=KEY)

    assert off.status_code == 200, off.text
    assert off.json()["active"] is False
    assert client.get("/campaign/general/settings").json()["active"] is False
    text = path.read_text()
    assert "active: false" in text
    assert [
        line for line in text.splitlines() if not line.startswith("active:")
    ] == before.splitlines()

    on = client.put("/campaign/general/active", json={"active": True}, headers=KEY)

    assert on.json()["active"] is True
    assert client.get("/campaign/general/settings").json()["active"] is True
    assert [
        line for line in path.read_text().splitlines() if not line.startswith("active:")
    ] == before.splitlines()


def test_turning_general_off_needs_the_api_key(client, general) -> None:
    before = (general.profiles_dir / "_ingen.yaml").read_text()
    assert client.put("/campaign/general/active", json={"active": False}).status_code == 401
    assert (general.profiles_dir / "_ingen.yaml").read_text() == before


def test_saving_general_settings_keeps_general_off(client) -> None:
    client.put("/campaign/general/active", json={"active": False}, headers=KEY)
    body = {
        "forbidden_words": [],
        "overlay": {"required": False, "file": None},
        "caption": {"template": "{title}", "hashtags": []},
    }
    assert (
        client.put("/campaign/general/settings", json=body, headers=KEY).json()["active"] is False
    )


def test_turning_general_off_writes_a_comment_that_fits_general(client, general) -> None:
    client.put("/campaign/general/active", json={"active": False}, headers=KEY)
    line = next(
        x
        for x in (general.profiles_dir / "_ingen.yaml").read_text().splitlines()
        if x.startswith("active:")
    )
    assert "Working in" in line
    assert "except under Campaigns" not in line
