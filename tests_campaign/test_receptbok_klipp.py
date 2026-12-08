"""Receptboken, del B: chatten och klippen sparar vilket recept de byggdes på, och lärorundan räknar vinnare per
recept. Låtsas-Claude; inga nätanrop."""

from __future__ import annotations

import shutil
import sqlite3

import pytest

from campaign import chat, pipeline, versions, vinnare
from campaign.cliplog import ClipLog

from .conftest import PAKET, needs_subtitles
from .test_api import client  # noqa: F401  (fixture)
from .test_chatt import _hit, _search, chatapp  # noqa: F401  (fixture)
from .test_natt_lage import _run
from .test_ny_version import vclip  # noqa: F401  (fixture)
from .test_nyfas4_vinnare import _campaign, _post
from .test_variant import GOOD, _claude

RECIPES = "CREATE TABLE recipes (id INTEGER PRIMARY KEY AUTOINCREMENT, title TEXT NOT NULL)"


def _recipe(log: ClipLog, title: str) -> int:
    """Ett recept som arbetare A:s tabell, med bara de kolumner som behövs här."""
    with sqlite3.connect(log.db_path) as db:
        db.execute(RECIPES.replace("CREATE TABLE", "CREATE TABLE IF NOT EXISTS"))
        return int(db.execute("INSERT INTO recipes (title) VALUES (?)", (title,)).lastrowid or 0)


# ---------- kolumnerna ----------


def test_an_old_database_gets_the_recipe_columns(tmp_path) -> None:
    path = tmp_path / "klipp.db"
    with sqlite3.connect(path) as db:  # klipp och chattar från före receptboken
        db.execute("CREATE TABLE clips (id INTEGER PRIMARY KEY AUTOINCREMENT, vod_id TEXT, profile TEXT, "
                   "start_s REAL, end_s REAL, title TEXT, format TEXT, signals TEXT, file TEXT, caption TEXT, "
                   "status TEXT, problems TEXT, warnings TEXT, review TEXT, platform TEXT, url TEXT, "
                   "views INTEGER, likes INTEGER, comments INTEGER, shares INTEGER, note TEXT, created TEXT, "
                   "updated TEXT)")
        db.execute("CREATE TABLE chats (id INTEGER PRIMARY KEY AUTOINCREMENT, profile TEXT, title TEXT, "
                   "messages TEXT, created TEXT, updated TEXT)")
        db.execute("INSERT INTO chats (profile, title, messages) VALUES ('p', 't', '[]')")
    log = ClipLog(path)
    store = chat.Chats(path)
    with sqlite3.connect(path) as db:
        assert "recipe_id" in {row[1] for row in db.execute("PRAGMA table_info(clips)")}
        assert "recipe_id" in {row[1] for row in db.execute("PRAGMA table_info(chats)")}
    assert store.get(1)["recipe_id"] is None  # en gammal chatt har inget recept
    clip_id = log.add(vod_id="v", profile="p", file="x.mp4", title="t", caption="c")
    assert log.get(clip_id)["recipe_id"] is None  # ett klipp utan recept påverkas inte


# ---------- chatten ----------


def test_a_new_chat_saves_the_recipe_id(client, chatapp) -> None:  # noqa: F811
    chatapp.script.answers += [_search(sources=["vodA"]), {"hits": [_hit()]}]
    answer = client.post("/campaign/profiles/skiimasktimmy/chats", json={"message": "like this", "recipe_id": 7})
    assert answer.status_code == 201, answer.text
    assert chat.Chats(chatapp.log.db_path).get(answer.json()["id"])["recipe_id"] == 7


def test_a_chat_without_a_recipe_has_none_and_a_bad_recipe_id_gives_422(client, chatapp) -> None:  # noqa: F811
    chatapp.script.answers += [_search(sources=["vodA"]), {"hits": [_hit()]}]
    answer = client.post("/campaign/profiles/skiimasktimmy/chats", json={"message": "new races"})
    assert chat.Chats(chatapp.log.db_path).get(answer.json()["id"])["recipe_id"] is None
    bad = client.post("/campaign/profiles/skiimasktimmy/chats", json={"message": "x", "recipe_id": "abc"})
    assert bad.status_code == 422


def test_a_clip_from_the_chat_gets_the_chats_recipe_id(client, chatapp, settings, monkeypatch) -> None:  # noqa: F811
    shutil.copy(PAKET / "config.timmy.yaml", settings.root / "config.timmy.yaml")
    (settings.work_dir / "vodA" / "vodA.mp4").write_bytes(b"video")
    chatapp.script.answers += [_search(sources=["vodA"]), {"hits": [_hit()]}]
    chat_id = client.post("/campaign/profiles/skiimasktimmy/chats",
                          json={"message": "like this", "recipe_id": 7}).json()["id"]
    [hit] = client.get(f"/campaign/chats/{chat_id}").json()["hits"]
    for run_id in range(1, 5):  # körningarna i fixturen finns också i clipsmiths databas, som i appen
        assert _run("done", "vodA") == run_id
    made = {}

    def finish(vod_id, profile, settings, game, run_id):
        made["id"] = chatapp.log.add(vod_id=vod_id, profile=profile.name, file="clip_01.mp4", title="t",
                                     caption="c")
        return [{"id": made["id"], "file": "clip_01_new_races.mp4"}]

    monkeypatch.setattr(pipeline, "cut_picks", lambda *a: None)
    monkeypatch.setattr(pipeline, "finish", finish)
    answer = client.post(f"/campaign/chats/{chat_id}/clips", json={"hit_ids": [hit["id"]]})
    assert answer.status_code == 202, answer.text
    [hit] = client.get(f"/campaign/chats/{chat_id}").json()["hits"]
    assert hit["clip_id"] == made["id"]
    assert chatapp.log.get(made["id"])["recipe_id"] == 7


# ---------- versioner ----------


@needs_subtitles
def test_a_variant_inherits_the_recipe_id(vclip, settings, monkeypatch) -> None:  # noqa: F811
    _, log, clip_id = vclip
    log.update(clip_id, status="renderad", recipe_id=4)
    _claude(monkeypatch, GOOD)
    new_id = versions.variant(settings, log, clip_id)
    assert log.get(new_id)["version_of"] == clip_id
    assert log.get(new_id)["recipe_id"] == 4


# ---------- lärorundan ----------


def _features(log: ClipLog, post_id: int) -> dict:
    with sqlite3.connect(log.db_path) as db:  # features räknas när inlägget läggs till: räkna om
        db.execute("UPDATE posts SET features = NULL")
    log.save_features(post_id)
    return log.post_features(post_id) or {}


def test_features_give_the_recipes_title(settings) -> None:
    log = ClipLog(settings.data_dir / "klipp.db")
    recipe_id = _recipe(log, "Calm call before the big win")
    post_id = _post(log)
    log.update(log.get_post(post_id)["clip_id"], recipe_id=recipe_id)
    assert _features(log, post_id)["recipe"] == "Calm call before the big win"


def test_features_give_none_without_a_recipe_a_missing_row_or_a_missing_table(settings) -> None:
    log = ClipLog(settings.data_dir / "klipp.db")
    post_id = _post(log)
    assert _features(log, post_id)["recipe"] is None  # inget recept
    log.update(log.get_post(post_id)["clip_id"], recipe_id=99)
    assert _features(log, post_id)["recipe"] is None  # tabellen recipes saknas
    _recipe(log, "Other")
    assert _features(log, post_id)["recipe"] is None  # raden saknas


def test_traits_count_winners_per_recipe(settings) -> None:
    log = ClipLog(settings.data_dir / "klipp.db")
    ids = _campaign(log, speeds=(400, 400, *[100] * 28))  # två vinnare, de två första
    recipe_id = _recipe(log, "Calm call")
    for post_id in ids[:3]:
        log.update(log.get_post(post_id)["clip_id"], recipe_id=recipe_id)
    with sqlite3.connect(log.db_path) as db:
        db.execute("UPDATE posts SET features = NULL")
    log.fill_features()
    recipe = {t["value"]: (t["winners"], t["total"]) for t in vinnare.traits(log, "skiimasktimmy")["traits"]
              if t["feature"] == "recipe"}
    assert recipe == {"Calm call": (2, 3), "unknown": (0, 27)}


@pytest.mark.parametrize("recipe_id", [None, 3])
def test_update_takes_the_recipe_id(settings, recipe_id) -> None:
    log = ClipLog(settings.data_dir / "klipp.db")
    clip_id = log.add(vod_id="v", profile="p", file="x.mp4", title="t", caption="c", recipe_id=5)
    log.update(clip_id, recipe_id=recipe_id)
    assert log.get(clip_id)["recipe_id"] == recipe_id
