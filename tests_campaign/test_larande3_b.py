"""Appen ändrar sig själv (etapp 3, del B): mönster i virala klipp ändrar kampanjens egna val, varje ändring
loggas i profile_changes, en notis per runda och Ångra per nyckel. Påhittad samling och notis, allt i tmp."""

from __future__ import annotations

import json
import random
import shutil
import threading

import pytest
import yaml
from fastapi import FastAPI
from fastapi.testclient import TestClient

from campaign import api, larande, pipeline, profiles_api, samling, scout, taste
from campaign import profile_edit as edit
from campaign.profile import load_profile
from campaign.profile_changes import ProfileChanges

from .conftest import PAKET

START_REFRESH = pipeline.start_taste_refresh  # conftest stänger av den i alla tester


@pytest.fixture
def setup(settings, monkeypatch):
    """Timmys profil och config i tmp, påhittad samling och notis. Svarar med listan av notiser."""
    shutil.copy(PAKET / "config.timmy.yaml", settings.root / "config.timmy.yaml")
    settings.general = []  # Apify-klippen som general_posts svarar med
    monkeypatch.setattr(samling, "refresh_general", lambda s: "3 new clips", raising=False)
    monkeypatch.setattr(samling, "general_posts", lambda s: settings.general, raising=False)
    notes: list[tuple[str, str | None]] = []
    monkeypatch.setattr(scout, "notify_mac", lambda message, url=None: notes.append((message, url)))
    return notes


def _profile(settings, name="skiimasktimmy"):
    return load_profile(name, settings.profiles_dir)


def _post(views_per_day: float, length_s: float, hashtags: list[str] | None = None) -> dict:
    return {
        "url": f"https://www.tiktok.com/@a/video/{views_per_day:.0f}{length_s:.0f}",
        "platform": "tiktok",
        "views": int(views_per_day * 10),
        "views_per_day": views_per_day,
        "length_s": length_s,
        "hashtags": hashtags or [],
        "created": "2026-11-20T00:00:00+00:00",
    }


def _posts(top_length=40.0, low_length=20.0, top_tags=None, low_tags=None, n=10) -> list[dict]:
    """n toppklipp, n i mitten och n låga."""
    return (
        [_post(10_000 + i, top_length, top_tags) for i in range(n)]
        + [_post(1_000 + i, 30.0) for i in range(n)]
        + [_post(10 + i, low_length, low_tags) for i in range(n)]
    )


def _cr(views_per_day: float, **taste_fields) -> dict:
    return {
        "id": f"cr{views_per_day}",
        "url": f"https://www.tiktok.com/@b/video/{views_per_day:.0f}",
        "source": "content_rewards",
        "title": "",
        "views": int(views_per_day * 10),
        "views_per_day": views_per_day,
        "measured": True,
        "taste": taste_fields,
    }


def _save_cr(settings, clips: list[dict], name="skiimasktimmy") -> None:
    path = settings.data_dir / "viral" / f"{name}.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(clips), encoding="utf-8")


def _yaml(settings, name="skiimasktimmy") -> dict:
    return yaml.safe_load((settings.profiles_dir / f"{name}.yaml").read_text(encoding="utf-8"))


def _config_clip(settings) -> tuple[int, int]:
    clip = yaml.safe_load((settings.root / "config.timmy.yaml").read_text(encoding="utf-8"))["clip"]
    return clip["min_seconds"], clip["max_seconds"]


def _changes(settings, name="skiimasktimmy") -> list[dict]:
    return ProfileChanges(settings.data_dir / "klipp.db").list(name)


def _app_set_the_length(settings) -> None:
    """Loggen säger att appen skrev längden som gäller, så att en runda får ändra den."""
    log = ProfileChanges(settings.data_dir / "klipp.db")
    for key, value in zip(profiles_api.CONFIG_KEYS, _config_clip(settings), strict=True):
        log.add("skiimasktimmy", key, 1, value, "earlier round")


# ---------- 1. Tabellen ----------


def test_larande3_the_table_keeps_values_as_json_newest_first(settings) -> None:
    log = ProfileChanges(settings.data_dir / "klipp.db")
    first = log.add("skiimasktimmy", "caption.hashtags", ["#a"], ["#a", "#b"], "why 1")
    second = log.add("skiimasktimmy", "edit.cold_open", True, False, "why 2")
    log.add("annan", "edit.cold_open", True, False, "other campaign")

    rows = ProfileChanges(settings.data_dir / "klipp.db").list(
        "skiimasktimmy"
    )  # tabellen finns kvar

    assert [r["id"] for r in rows] == [second, first]
    assert rows[1]["old_value"] == ["#a"] and rows[1]["new_value"] == ["#a", "#b"]
    assert (
        rows[0]["new_value"] is False
        and rows[0]["status"] == "active"
        and rows[0]["undone_at"] is None
    )
    assert set(rows[0]) == {
        "id",
        "key",
        "old_value",
        "new_value",
        "why",
        "at",
        "undone_at",
        "status",
    }
    assert log.get("annan", first) is None  # en annan kampanjs ändring syns inte


# ---------- 2 och 4. Sparvägen ----------


def test_larande3_only_the_listed_keys_may_change(settings, setup) -> None:
    for key in (
        "clip.min_seconds_in_profile",
        "payment.cpm_usd",
        "caption.must_include",
        "on_screen_text.text",
    ):
        with pytest.raises(ValueError):
            profiles_api.save_change("skiimasktimmy", key, 1, "why", settings)
    assert _changes(settings) == []


def test_larande3_a_saved_change_keeps_comments_writes_a_backup_and_is_logged(
    settings, setup
) -> None:
    before = (settings.profiles_dir / "skiimasktimmy.yaml").read_text(encoding="utf-8")

    change_id = profiles_api.save_change(
        "skiimasktimmy", "edit.cold_open", False, "Top clips skip it.", settings
    )

    after = (settings.profiles_dir / "skiimasktimmy.yaml").read_text(encoding="utf-8")
    assert _yaml(settings)["edit"]["cold_open"] is False
    assert "# kampanjens krav" in after  # kommentarerna finns kvar
    assert (settings.profiles_dir / ".skiimasktimmy.yaml.bak").read_text(encoding="utf-8") == before
    [row] = _changes(settings)
    assert (row["id"], row["key"], row["old_value"], row["new_value"]) == (
        change_id,
        "edit.cold_open",
        True,
        False,
    )
    # samma värde igen: ingen ändring och ingen rad
    assert (
        profiles_api.save_change("skiimasktimmy", "edit.cold_open", False, "again", settings)
        is None
    )
    assert len(_changes(settings)) == 1


def test_larande3_a_change_that_breaks_the_profile_is_not_saved(settings, setup) -> None:
    before = (settings.profiles_dir / "skiimasktimmy.yaml").read_text(encoding="utf-8")
    with pytest.raises(ValueError):
        profiles_api.save_change(
            "skiimasktimmy", "on_screen_text.hook_style", "comic", "why", settings
        )
    with pytest.raises(ValueError):  # utanför kampanjens 7–60 s
        profiles_api.save_change("skiimasktimmy", "clip.max_seconds", 90, "why", settings)
    assert (settings.profiles_dir / "skiimasktimmy.yaml").read_text(encoding="utf-8") == before
    assert _config_clip(settings) == (15, 45)
    assert _changes(settings) == []


# ---------- 5. Rundan ----------


def test_larande3_length_follows_the_top_clips_within_the_campaign(settings, setup) -> None:
    _app_set_the_length(settings)
    settings.general = _posts(top_length=40.0, low_length=20.0)

    changes = larande.run_round(_profile(settings), settings)

    assert _config_clip(settings) == (30, 50)
    assert {c["key"]: c["new_value"] for c in changes} == {
        "clip.min_seconds": 30,
        "clip.max_seconds": 50,
    }
    assert all("40" in c["why"] for c in changes)
    # samma mönster nästa runda: värdet är redan det nya, inget ändras eller loggas
    assert larande.run_round(_profile(settings), settings) == []
    assert [c["status"] for c in _changes(settings)] == ["active"] * 2 + ["replaced"] * 2


def test_larande3_length_is_clamped_to_the_campaign_limits(settings, setup) -> None:
    _app_set_the_length(settings)
    settings.general = _posts(top_length=58.0, low_length=20.0)
    larande.run_round(_profile(settings), settings)
    assert _config_clip(settings) == (48, 60)  # 58 + 10 är över kampanjens 60 s


def test_larande3_nothing_changes_under_30_clips_or_without_a_clear_pattern(
    settings, setup
) -> None:
    _app_set_the_length(settings)
    settings.general = _posts(n=9)  # 27 klipp
    assert larande.run_round(_profile(settings), settings) == []
    settings.general = _posts(top_length=32.0, low_length=28.0)  # 4 s skillnad
    assert larande.run_round(_profile(settings), settings) == []
    assert _config_clip(settings) == (15, 45)
    assert setup == []  # ingen notis


def test_larande3_cold_open_and_hook_style_follow_the_content_rewards_clips(
    settings, setup
) -> None:
    _save_cr(
        settings,
        [_cr(10_000 + i, cold_open=False, hook_style="serif") for i in range(10)]
        + [_cr(1_000 + i, cold_open=True, hook_style="sans") for i in range(10)]
        + [_cr(10 + i, cold_open=True, hook_style="sans") for i in range(10)],
    )

    changes = larande.run_round(_profile(settings), settings)

    data = _yaml(settings)
    assert data["edit"]["cold_open"] is False
    assert data["on_screen_text"]["hook_style"] == "serif"
    assert {c["key"] for c in changes} == {"edit.cold_open", "on_screen_text.hook_style"}


def test_larande3_unknown_cold_open_and_hook_style_do_not_count(settings, setup) -> None:
    _save_cr(
        settings,
        [_cr(10_000 + i, hook_style=None) for i in range(15)]
        + [_cr(10 + i, cold_open=False, hook_style="serif") for i in range(15)],
    )
    assert larande.run_round(_profile(settings), settings) == []


def test_larande3_hashtags_skip_must_include_and_known_tags_and_stay_under_the_cap(
    settings, setup
) -> None:
    path = settings.profiles_dir / "skiimasktimmy.yaml"
    text = edit.update_profile(
        path.read_text(encoding="utf-8"),
        {
            "caption.must_include": ["twitch.tv/skiimasktimmy", "#clutch"],
            "caption.max_extra_hashtags": 7,
        },
    )
    path.write_text(text, encoding="utf-8")
    # topp: fps (finns redan), clutch (must_include), bodycam, extraction, loot; låg: loot lika ofta
    tags = ["fps", "Clutch", "bodycam", "extraction", "loot"]
    settings.general = _posts(top_tags=tags, low_tags=["loot"], low_length=38.0)

    changes = larande.run_round(_profile(settings), settings)

    # 4 egna taggar + spelets tagg + #clutch i must_include = 6 av 7, så det finns plats för en till
    hashtags = _yaml(settings)["caption"]["hashtags"]
    assert hashtags == ["#skiimasktimmy", "#twitchclips", "#fps", "#gaming", "#bodycam"]
    assert [c["key"] for c in changes] == ["caption.hashtags"]


def test_larande3_up_to_three_hashtags_from_titles_and_apify(settings, setup) -> None:
    settings.general = _posts(top_tags=["bodycam", "extraction"], low_length=38.0)
    # 15 Content Rewards-klipp: deras topp är de 5 med #loot i titeln; Apifys topp är 10 klipp
    _save_cr(
        settings,
        [{**_cr(20_000 + i), "title": "insane #loot run"} for i in range(5)]
        + [{**_cr(100 + i), "title": "calm run"} for i in range(10)],
    )
    larande.run_round(_profile(settings), settings)
    hashtags = _yaml(settings)["caption"]["hashtags"]
    assert hashtags[4:] == ["#bodycam", "#extraction", "#loot"]


@pytest.mark.parametrize("by_hand", [False, True])
def test_larande3_a_tag_robin_removed_is_never_added_again(settings, setup, by_hand: bool) -> None:
    settings.general = _posts(top_tags=["bodycam"], low_length=38.0)
    [change] = larande.run_round(_profile(settings), settings)
    if by_hand:
        _set_yaml(settings, {"caption.hashtags": ["#fps"]})
    else:
        profiles_api.undo_change("skiimasktimmy", change["id"], settings)
    assert larande.run_round(_profile(settings), settings) == []
    # en annan tagg får fortfarande läggas till
    settings.general = _posts(top_tags=["bodycam", "loot"], low_length=38.0)
    [change] = larande.run_round(_profile(settings), settings)
    assert change["new_value"][-1] == "#loot" and "#bodycam" not in change["new_value"]


def test_larande3_an_apify_error_does_not_stop_the_round(
    settings, setup, monkeypatch, caplog
) -> None:
    _app_set_the_length(settings)

    def boom(s):
        raise RuntimeError("Apify is down")

    monkeypatch.setattr(samling, "refresh_general", boom, raising=False)
    settings.general = _posts()
    assert larande.run_round(_profile(settings), settings)
    assert "Apify is down" in caplog.text


# ---------- 5b. Spärren mot slump ----------


def _pattern_keys(profile, settings, clips: list[dict]) -> set[str]:
    """Nycklarna som mönstren gäller, vem som än har satt värdet i dag."""
    patterns = larande._patterns(profile, settings, clips)
    return {key for found in patterns.values() for key, _, _ in found} | {
        key for key, _, _ in larande._hashtags(clips, profile, settings)
    }


def test_larande3_random_clips_change_a_setting_in_at_most_about_5_percent(
    settings, setup, monkeypatch
) -> None:
    """Längd, cold open, hook-stil och taggar som inte hänger ihop med farten. Utan spärren ändrade rundan minst
    en inställning nästan varje gång."""
    monkeypatch.setattr(larande, "ROUNDS", 200)
    profile, rng = _profile(settings), random.Random(7)
    rounds = 150
    wrong, tagged = 0, 0
    for _ in range(rounds):
        clips = [
            {
                "source": "content_rewards",
                "views_per_day": rng.random(),
                "length_s": rng.uniform(10, 60),
                "cold_open": rng.random() < 0.5,
                "hook_style": rng.choice(["serif", "sans"]),
                "hashtags": [f"tag{i}" for i in range(12) if rng.random() < 0.3],
            }
            for _ in range(30)
        ]
        keys = _pattern_keys(profile, settings, clips)
        tagged += "caption.hashtags" in keys
        wrong += bool(keys - {"caption.hashtags"})
    assert wrong / rounds <= 0.08  # 5 % och lite marginal för slumpen i provet
    assert tagged / rounds <= 0.08


@pytest.mark.parametrize("source", ["apify", "content_rewards"])
def test_larande3_a_platform_is_only_compared_with_itself(settings, setup, source: str) -> None:
    """TikTok-klippen är kortare och snabbare än YouTube-klippen, men inom plattformarna finns inget mönster."""
    _app_set_the_length(settings)
    platforms = (("tiktok", 10_000, 15), ("youtube", 10, 45))
    rows = [
        (name, speed + i, length + i % 3) for name, speed, length in platforms for i in range(18)
    ]
    if source == "apify":
        settings.general = [
            {**_post(speed, length), "platform": name} for name, speed, length in rows
        ]
    else:
        clips = [{**_cr(speed, length_s=length), "platform": name} for name, speed, length in rows]
        _save_cr(settings, clips)
    assert larande.run_round(_profile(settings), settings) == []


@pytest.mark.parametrize("source", ["apify", "content_rewards"])
@pytest.mark.parametrize("pattern", [False, True])
def test_larande3_an_account_is_only_compared_with_itself(
    settings, setup, source: str, pattern: bool
) -> None:
    """Det ena kontot har långa och långsamma klipp, det andra korta och snabba. Bara ett mönster inom kontona
    räknas."""
    rows = []
    for account, speed, length in (("quick", 10_000, 15), ("slow", 10, 45)):
        for i in range(18):
            rows.append((account, speed + i, length + (i // 6 * 8 if pattern else i % 3)))
    if source == "apify":
        settings.general = [
            {**_post(speed, length), "account": name} for name, speed, length in rows
        ]
    else:
        clips = [{**_cr(speed, length_s=length), "creator": name} for name, speed, length in rows]
        _save_cr(settings, clips)
    profile = _profile(settings)
    keys = _pattern_keys(profile, settings, larande._clips(profile, settings))
    assert keys == ({"clip.min_seconds", "clip.max_seconds"} if pattern else set())


def test_larande3_an_account_needs_6_clips_for_a_group_of_its_own(settings, setup) -> None:
    names = ["a"] * 6 + ["b"] * 5 + ["c"] * 5 + [None] * 14
    settings.general = [{**_post(100 + i, 30.0), "account": name} for i, name in enumerate(names)]
    clips = larande._clips(_profile(settings), settings)
    assert sorted(len(g) for g in larande._groups(clips, "length_s")) == [6, 24]


def test_larande3_only_clips_that_are_compared_count(settings, setup) -> None:
    """En grupp under 3 klipp har varken topp eller låg."""
    settings.general = _posts()
    lonely = [{**_post(50 + i, 30.0), "platform": "youtube"} for i in range(2)]
    settings.general += lonely
    assert larande.suggestions(_profile(settings), settings)[0]["clips"] == 30
    settings.general = _posts()[1:] + lonely  # 31 klipp, men bara 29 jämförs
    assert larande.suggestions(_profile(settings), settings) == []
    assert larande.progress(_profile(settings), settings) == {"measured": 29, "needed": 30}


def test_larande3_unchanged_clips_are_not_counted_again(settings, setup, monkeypatch) -> None:
    settings.general = _posts()
    first = larande.suggestions(_profile(settings), settings)
    monkeypatch.setattr(larande, "_shuffled", None)  # en ny blandning skulle krascha
    assert first and larande.suggestions(_profile(settings), settings) == first


def test_larande3_the_why_text_says_how_likely_luck_is(settings, setup) -> None:
    _app_set_the_length(settings)
    settings.general = _posts(top_tags=["bodycam"])
    changes = larande.run_round(_profile(settings), settings)
    assert {c["key"] for c in changes} == {
        "clip.min_seconds",
        "clip.max_seconds",
        "caption.hashtags",
    }
    luck = {c["key"]: c["why"].split(". ")[-1] for c in changes}
    assert luck["caption.hashtags"] == "Risk that this is luck: under 1%."
    # den riktiga risken är nästan precis 1 %, så blandningarna kan hamna på båda sidor
    assert luck["clip.max_seconds"] in (
        "Risk that this is luck: 1%.",
        "Risk that this is luck: under 1%.",
    )


def test_larande3_clips_under_7_days_do_not_count(settings, setup) -> None:
    """Nya klipp har för hög fart. Åldern vid mätningen är visningarna delat med visningar per dygn."""
    _app_set_the_length(settings)
    young = [{**p, "views": int(p["views_per_day"] * 6.9)} for p in _posts()]
    settings.general = young
    _save_cr(settings, [{**_cr(100 + i, length_s=30.0), "views": 100} for i in range(9)])
    assert larande.run_round(_profile(settings), settings) == []
    assert larande.progress(_profile(settings), settings) == {"measured": 0, "needed": 30}
    # precis 7 dygn räknas, och ett klipp utan visningar har ingen känd ålder
    settings.general = [{**p, "views": p["views_per_day"] * 7} for p in _posts()] + [_post(0, 9)]
    assert larande.progress(_profile(settings), settings) == {"measured": 30, "needed": 30}
    assert larande.run_round(_profile(settings), settings)


# ---------- 5c. Robins värden (K12) ----------


def _cold_clips(settings) -> None:
    """Toppen öppnar inte kallt, låg gör det."""
    _save_cr(
        settings,
        [_cr(10_000 + i, cold_open=False) for i in range(15)]
        + [_cr(10 + i, cold_open=True) for i in range(15)],
    )


def _set_yaml(settings, values: dict) -> None:
    path = settings.profiles_dir / "skiimasktimmy.yaml"
    path.write_text(edit.update_profile(path.read_text(encoding="utf-8"), values), encoding="utf-8")


def test_larande3_a_round_never_changes_what_robin_set_and_suggests_it(settings, setup) -> None:
    _set_yaml(settings, {"edit.cold_open": True})  # samma som standard, men Robin har skrivit det
    _cold_clips(settings)
    settings.general = _posts()

    assert larande.run_round(_profile(settings), settings) == []

    assert _config_clip(settings) == (15, 45) and _yaml(settings)["edit"]["cold_open"] is True
    assert _changes(settings) == [] and setup == []
    length, cold = larande.suggestions(_profile(settings), settings)
    assert length["field"] == "length" and length["clips"] == 30
    assert length["changes"] == [
        {"key": "clip.min_seconds", "old_value": 15, "new_value": 30},
        {"key": "clip.max_seconds", "old_value": 45, "new_value": 50},
    ]
    assert length["why"].startswith("Top clips are 40 s long") and "luck" in length["why"]
    assert cold["field"] == "cold_open"
    assert cold["changes"] == [{"key": "edit.cold_open", "old_value": True, "new_value": False}]


def test_larande3_a_value_robin_changed_after_the_app_is_robins(settings, setup) -> None:
    _app_set_the_length(settings)
    config = settings.root / "config.timmy.yaml"
    config.write_text(
        edit.set_keys(config.read_text(encoding="utf-8"), "clip", {"max_seconds": "44"})
    )
    settings.general = _posts()
    # bara den längsta är Robins, men längden är ett val: den ändras aldrig halv
    assert larande.run_round(_profile(settings), settings) == []
    assert _config_clip(settings) == (15, 44)
    assert [s["field"] for s in larande.suggestions(_profile(settings), settings)] == ["length"]


def test_larande3_the_apps_own_values_give_no_suggestion(settings, setup) -> None:
    _app_set_the_length(settings)
    settings.general = _posts()
    assert larande.suggestions(_profile(settings), settings) == []  # nästa runda ändrar själv


def test_larande3_a_suggestion_only_has_the_keys_that_differ(settings, setup) -> None:
    settings.general = _posts(top_length=25.0, low_length=40.0)  # 15 till 35 s
    [suggestion] = larande.suggestions(_profile(settings), settings)
    assert suggestion["changes"] == [{"key": "clip.max_seconds", "old_value": 45, "new_value": 35}]


def test_larande3_no_suggestion_when_the_config_file_is_gone(settings, setup) -> None:
    """Learning ska gå att öppna ändå."""
    settings.general = _posts()
    (settings.root / "config.timmy.yaml").unlink()
    assert larande.suggestions(_profile(settings), settings) == []


# ---------- 6. Notisen ----------


def test_larande3_one_notice_per_round_with_changes(settings, setup) -> None:
    _app_set_the_length(settings)
    settings.general = _posts()
    larande.run_round(_profile(settings), settings)
    [(message, url)] = setup
    assert "2" in message
    assert url == "http://localhost:3000/campaigns/skiimasktimmy?tab=smak"
    larande.run_round(_profile(settings), settings)  # inget nytt
    assert len(setup) == 1


# ---------- 7. Ångra ----------


def test_larande3_undo_puts_back_only_that_key(settings, setup) -> None:
    _app_set_the_length(settings)
    _save_cr(
        settings,
        [_cr(10_000 + i, cold_open=False) for i in range(15)]
        + [_cr(10 + i, cold_open=True) for i in range(15)],
    )
    settings.general = _posts()
    larande.run_round(_profile(settings), settings)
    cold = next(c for c in _changes(settings) if c["key"] == "edit.cold_open")

    answer = profiles_api.undo_change("skiimasktimmy", cold["id"], settings)

    assert answer["status"] == "undone"
    assert _yaml(settings)["edit"]["cold_open"] is True
    assert _config_clip(settings) == (30, 50)  # längden står kvar
    rows = {c["key"]: c for c in reversed(_changes(settings))}  # den nyaste raden per nyckel
    assert rows["edit.cold_open"]["status"] == "undone" and rows["edit.cold_open"]["undone_at"]
    assert rows["clip.min_seconds"]["status"] == "active"
    # det ångrade värdet är Robins: nästa runda rör det inte, men föreslår det
    assert larande.run_round(_profile(settings), settings) == []
    [suggestion] = larande.suggestions(_profile(settings), settings)
    assert suggestion["changes"] == [
        {"key": "edit.cold_open", "old_value": True, "new_value": False}
    ]


def test_larande3_undo_touches_nothing_when_robin_changed_the_value(settings, setup) -> None:
    change_id = profiles_api.save_change(
        "skiimasktimmy", "on_screen_text.hook_style", "serif", "why", settings
    )
    path = settings.profiles_dir / "skiimasktimmy.yaml"
    robin = edit.update_profile(
        path.read_text(encoding="utf-8"),
        {"on_screen_text.hook_style": "sans", "campaign": "Robin's own"},
    )
    path.write_text(robin, encoding="utf-8")

    answer = profiles_api.undo_change("skiimasktimmy", change_id, settings)

    assert answer["status"] == "changed_by_you"
    assert path.read_text(encoding="utf-8") == robin
    assert _changes(settings)[0]["status"] == "changed_by_you"


# ---------- Routes ----------


@pytest.fixture
def client(settings, setup, monkeypatch) -> TestClient:
    monkeypatch.delenv("CLIPSMITH_API_KEY", raising=False)
    app = FastAPI()
    app.include_router(profiles_api.router)
    app.dependency_overrides[api.get_settings] = lambda: settings
    return TestClient(app)


def test_larande3_the_routes_list_and_undo_changes(settings, client) -> None:
    _save_cr(
        settings,
        [_cr(100 + i, length_s=30.0) for i in range(5)]
        + [{**_cr(9), "taste": None}, {**_cr(8, length_s=20.0), "views_per_day": None}],
    )
    settings.general = _posts(n=4) + [
        {**_post(5, 0), "length_s": None, "hashtags": None}
    ]  # 12 + 0 mätta

    empty = client.get("/campaign/profiles/skiimasktimmy/changes").json()
    assert empty == {"progress": {"measured": 17, "needed": 30}, "changes": [], "base": None}

    change_id = profiles_api.save_change("skiimasktimmy", "edit.cold_open", False, "why", settings)
    listed = client.get("/campaign/profiles/skiimasktimmy/changes").json()["changes"]
    assert [c["id"] for c in listed] == [change_id]

    answer = client.post(f"/campaign/profiles/skiimasktimmy/changes/{change_id}/undo")
    assert answer.status_code == 200 and answer.json()["status"] == "undone"
    assert client.post("/campaign/profiles/skiimasktimmy/changes/999/undo").status_code == 404


SUGGESTIONS = "/campaign/profiles/skiimasktimmy/learning/suggestions"
LEARNING = "/campaign/profiles/skiimasktimmy/learning"


def _use_first(client):
    """Ett klick på det första förslaget, med värdena som visades."""
    shown = client.get(LEARNING).json()["suggestions"][0]
    return client.post(SUGGESTIONS, json={"field": shown["field"], "changes": shown["changes"]})


def test_larande3_use_this_never_saves_other_values_than_the_ones_shown(settings, client) -> None:
    settings.general = _posts()
    shown = client.get(LEARNING).json()["suggestions"][0]
    settings.general = _posts(top_length=50.0)  # en ny hämtning medan sidan är öppen
    answer = client.post(SUGGESTIONS, json={"field": "length", "changes": shown["changes"]})
    assert answer.status_code == 409 and "Reload" in answer.json()["detail"]
    assert _config_clip(settings) == (15, 45) and _changes(settings) == []
    assert client.post(SUGGESTIONS, json={"field": "length"}).status_code == 422


def test_larande3_use_this_says_when_the_app_can_change_it_by_itself(settings, client) -> None:
    # 15 till 35 s: bara den längsta ändras
    settings.general = _posts(top_length=25.0, low_length=40.0)
    assert _use_first(client).json()["message"] == "Saved. You can undo it below."  # 15 s är Robins
    settings.general = _posts(top_length=50.0)  # 40 till 60 s: båda ändras
    message = _use_first(client).json()["message"]
    assert message == "Saved. From now on the app can change this by itself. You can undo it below."


def test_larande3_use_this_saves_both_lengths_and_can_be_undone(settings, client) -> None:
    settings.general = _posts(top_length=50.0)  # 40 till 60 s
    learning = client.get("/campaign/profiles/skiimasktimmy/learning").json()
    assert [s["field"] for s in learning["suggestions"]] == ["length"]

    answer = _use_first(client)

    assert answer.status_code == 200 and answer.json()["changed"] == 2 and answer.json()["message"]
    assert _config_clip(settings) == (40, 60)
    assert client.get("/campaign/profiles/skiimasktimmy/learning").json()["suggestions"] == []
    for change in _changes(settings):
        assert (
            profiles_api.undo_change("skiimasktimmy", change["id"], settings)["status"] == "undone"
        )
    assert _config_clip(settings) == (15, 45)


def test_larande3_use_this_saves_the_longest_first_when_the_new_shortest_is_above_it(
    settings, client
) -> None:
    config = settings.root / "config.timmy.yaml"
    lengths = {"min_seconds": "8", "max_seconds": "15"}
    config.write_text(edit.set_keys(config.read_text(encoding="utf-8"), "clip", lengths))
    settings.general = _posts()
    assert _use_first(client).json()["changed"] == 2
    assert _config_clip(settings) == (30, 50)


@pytest.mark.parametrize("error", [ValueError("broken"), OSError("disk full")])
def test_larande3_a_half_saved_length_is_put_back(settings, client, monkeypatch, error) -> None:
    real = profiles_api.save_change

    def save(profile_id, key, value, why, s):
        if key == "clip.max_seconds":
            raise error
        return real(profile_id, key, value, why, s)

    monkeypatch.setattr(profiles_api, "save_change", save)
    settings.general = _posts()
    if isinstance(error, ValueError):
        answer = _use_first(client)
        assert answer.status_code == 400 and answer.json()["detail"] == "broken"
    else:
        with pytest.raises(OSError):
            _use_first(client)
    assert _config_clip(settings) == (15, 45)
    assert [c["status"] for c in _changes(settings)] == ["undone"]


def test_larande3_use_this_answers_409_when_the_suggestion_is_gone(settings, client) -> None:
    answer = client.post(SUGGESTIONS, json={"field": "length", "changes": []})
    assert answer.status_code == 409 and "suggestion" in answer.json()["detail"]
    assert client.post(SUGGESTIONS, json={"field": "caption", "changes": []}).status_code == 422


def test_larande3_use_this_needs_the_api_key(settings, client, monkeypatch) -> None:
    monkeypatch.setenv("CLIPSMITH_API_KEY", "hemlig")
    assert client.post(SUGGESTIONS, json={"field": "length"}).status_code == 401


def test_larande3_undo_needs_the_api_key(settings, client, monkeypatch) -> None:
    monkeypatch.setenv("CLIPSMITH_API_KEY", "hemlig")
    assert client.post("/campaign/profiles/skiimasktimmy/changes/1/undo").status_code == 401


def test_larande3_undo_that_breaks_the_lengths_answers_400(settings, client) -> None:
    profiles_api.save_change("skiimasktimmy", "clip.max_seconds", 20, "why", settings)
    profiles_api.save_change("skiimasktimmy", "clip.min_seconds", 7, "why", settings)
    profiles_api.save_change("skiimasktimmy", "clip.max_seconds", 10, "why", settings)
    first_min = next(c for c in _changes(settings) if c["key"] == "clip.min_seconds")
    # tillbaka till 15 s går inte när max är 10 s
    answer = client.post(f"/campaign/profiles/skiimasktimmy/changes/{first_min['id']}/undo")
    assert answer.status_code == 400 and answer.json()["detail"]


# ---------- 9. Pipeline ----------


@pytest.fixture
def round_calls(monkeypatch):
    calls: list[str] = []
    monkeypatch.setattr(larande, "run_round", lambda profile, s: calls.append(profile.name) or [])
    return calls


def test_larande3_the_round_runs_after_a_successful_taste_refresh(
    settings, monkeypatch, round_calls
) -> None:
    monkeypatch.setattr(taste, "refresh", lambda profile, brain: {})
    thread = START_REFRESH(_profile(settings), settings)
    thread.join(5)
    assert round_calls == ["skiimasktimmy"]


def test_larande3_no_round_when_the_taste_refresh_fails(settings, monkeypatch, round_calls) -> None:
    def boom(profile, brain):
        raise RuntimeError("Content Rewards is down")

    monkeypatch.setattr(taste, "refresh", boom)
    START_REFRESH(_profile(settings), settings).join(5)
    assert round_calls == []


def test_larande3_an_error_in_the_round_is_logged_and_never_raised(
    settings, monkeypatch, caplog
) -> None:
    def boom(profile, s):
        raise RuntimeError("the round broke")

    monkeypatch.setattr(taste, "refresh", lambda profile, brain: {})
    monkeypatch.setattr(larande, "run_round", boom)
    START_REFRESH(_profile(settings), settings).join(5)
    assert "the round broke" in caplog.text
    assert taste.claim("skiimasktimmy")  # låset släpptes
    taste.release("skiimasktimmy")


# ---------- 10. Klart när ----------


def test_larande3_done_when_a_trial_round_gives_a_change_a_notice_and_an_undo(
    settings, setup
) -> None:
    _app_set_the_length(settings)
    _save_cr(
        settings,
        [_cr(10_000 + i, hook_style="serif") for i in range(15)]
        + [_cr(10 + i, hook_style="sans") for i in range(15)],
    )
    settings.general = _posts()

    changes = larande.run_round(_profile(settings), settings)

    assert {c["key"] for c in changes} == {
        "clip.min_seconds",
        "clip.max_seconds",
        "on_screen_text.hook_style",
    }
    assert len(setup) == 1
    hook = next(c for c in changes if c["key"] == "on_screen_text.hook_style")
    assert profiles_api.undo_change("skiimasktimmy", hook["id"], settings)["status"] == "undone"
    assert _profile(settings).hook_style == "sans"
    assert _config_clip(settings) == (30, 50)


def test_larande3_rounds_do_not_overlap_the_write_lock(settings, setup) -> None:
    """Sparvägen tar samma lås som formulären."""
    _app_set_the_length(settings)
    settings.general = _posts()
    with profiles_api._write_lock:
        thread = threading.Thread(target=larande.run_round, args=(_profile(settings), settings))
        thread.start()
        thread.join(0.3)
        assert thread.is_alive()  # väntar på låset
    thread.join(5)
    assert _config_clip(settings) == (30, 50)


# ---------- Fixrunda 1 ----------


def test_larande3_a_profile_over_the_cap_gets_no_new_tags(settings, setup) -> None:
    path = settings.profiles_dir / "skiimasktimmy.yaml"
    text = edit.update_profile(
        path.read_text(encoding="utf-8"),
        {"caption.must_include": ["#clutch", "#ad"], "caption.max_extra_hashtags": 6},
    )
    path.write_text(text, encoding="utf-8")  # 4 egna + spelets + 2 i must_include = 7 av 6
    settings.general = _posts(top_tags=["bodycam", "extraction"], low_length=38.0)
    assert larande.run_round(_profile(settings), settings) == []
    assert "#bodycam" not in _yaml(settings)["caption"]["hashtags"]


def test_larande3_swear_odd_and_common_tags_are_never_added(settings, setup) -> None:
    tags = ["fyp", "bullshit", "two words", "viral", "bodycam"]
    settings.general = _posts(top_tags=tags, low_length=38.0)
    larande.run_round(_profile(settings), settings)
    assert _yaml(settings)["caption"]["hashtags"][4:] == ["#bodycam"]


def test_larande3_top_and_low_are_counted_per_source(settings, setup) -> None:
    # Apify-klippen har mycket fler visningar; i en gemensam lista hamnar alla Content Rewards-klipp i låg
    settings.general = [_post(10_000 + i, 30.0) for i in range(30)]
    _save_cr(
        settings,
        [{**_cr(100 + i), "title": "insane #loot run"} for i in range(10)]
        + [{**_cr(50 + i), "title": "calm run"} for i in range(10)]
        + [{**_cr(10 + i), "title": "calm run"} for i in range(10)],
    )
    larande.run_round(_profile(settings), settings)
    assert "#loot" in _yaml(settings)["caption"]["hashtags"]


def test_larande3_the_round_reads_the_profile_again_after_the_apify_fetch(
    settings, setup, monkeypatch
) -> None:
    path = settings.profiles_dir / "skiimasktimmy.yaml"

    def robin_edits(s):
        data = _yaml(settings)
        mine = [*data["caption"]["hashtags"], "#mine"]
        path.write_text(
            edit.update_profile(path.read_text(encoding="utf-8"), {"caption.hashtags": mine}),
            encoding="utf-8",
        )
        return "0 clips"

    monkeypatch.setattr(samling, "refresh_general", robin_edits)
    settings.general = _posts(top_tags=["bodycam"], low_length=38.0)
    larande.run_round(_profile(settings), settings)
    hashtags = _yaml(settings)["caption"]["hashtags"]
    assert "#mine" in hashtags and "#bodycam" in hashtags


def test_larande3_a_value_robin_saves_while_hashtags_are_counted_is_kept(
    settings, setup, monkeypatch
) -> None:
    _app_set_the_length(settings)
    settings.general = _posts(top_length=40.0, low_length=20.0)
    low, high = _config_clip(settings)

    def robin_saves(*_):
        profiles_api._write_lengths(settings.root / "config.timmy.yaml", {"max_seconds": high - 1})
        return []

    monkeypatch.setattr(larande, "_hashtags", robin_saves)
    assert larande.run_round(_profile(settings), settings) == []
    assert _config_clip(settings) == (low, high - 1)


def test_larande3_an_http_error_skips_that_key_and_the_notice_still_comes(
    settings, setup, monkeypatch
) -> None:
    _app_set_the_length(settings)
    from fastapi import HTTPException

    real = profiles_api.save_change

    def save(profile_id, key, value, why, s):
        if key == "clip.max_seconds":
            raise HTTPException(400, "broken")
        return real(profile_id, key, value, why, s)

    monkeypatch.setattr(profiles_api, "save_change", save)
    settings.general = _posts()
    changes = larande.run_round(_profile(settings), settings)
    assert [c["key"] for c in changes] == ["clip.min_seconds"]
    assert len(setup) == 1


def test_larande3_the_notice_comes_for_saved_changes_when_a_later_one_breaks(
    settings, setup, monkeypatch
) -> None:
    _app_set_the_length(settings)
    real = profiles_api.save_change

    def save(profile_id, key, value, why, s):
        if key == "clip.max_seconds":
            raise RuntimeError("disk full")
        return real(profile_id, key, value, why, s)

    monkeypatch.setattr(profiles_api, "save_change", save)
    settings.general = _posts()
    with pytest.raises(RuntimeError):
        larande.run_round(_profile(settings), settings)
    [(message, _)] = setup
    assert "1" in message


def test_larande3_progress_is_the_most_clips_for_one_measure_up_to_30(settings, setup) -> None:
    only_length = [{**_post(100 + i, 30.0), "hashtags": None} for i in range(10)]
    only_tags = [{**_post(10 + i, 0), "length_s": None, "hashtags": ["a"]} for i in range(12)]
    settings.general = only_length + only_tags
    assert larande.progress(_profile(settings), settings)["measured"] == 12
    settings.general = _posts(n=20)
    assert larande.progress(_profile(settings), settings) == {"measured": 30, "needed": 30}


def test_larande3_a_newer_change_replaces_the_older_one_which_cannot_be_undone(
    settings, client
) -> None:
    first = profiles_api.save_change("skiimasktimmy", "edit.cold_open", False, "why", settings)
    second = profiles_api.save_change("skiimasktimmy", "edit.cold_open", True, "why", settings)
    other = profiles_api.save_change(
        "skiimasktimmy", "on_screen_text.hook_style", "serif", "why", settings
    )
    rows = {c["id"]: c["status"] for c in _changes(settings)}
    assert rows == {first: "replaced", second: "active", other: "active"}
    answer = client.post(f"/campaign/profiles/skiimasktimmy/changes/{first}/undo")
    assert answer.status_code == 400 and "newer" in answer.json()["detail"]
    assert _yaml(settings)["edit"]["cold_open"] is True


def test_larande3_undo_of_a_key_the_app_may_not_change_answers_400(settings, client) -> None:
    change_id = ProfileChanges(settings.data_dir / "klipp.db").add(
        "skiimasktimmy", "payment.cpm_usd", 1, 2, "planted"
    )
    answer = client.post(f"/campaign/profiles/skiimasktimmy/changes/{change_id}/undo")
    assert answer.status_code == 400 and "payment.cpm_usd" in answer.json()["detail"]


# ---------- CLI ----------


def test_larande3_check_setup_shows_apify_without_the_value(settings, capsys) -> None:
    from types import SimpleNamespace

    from campaign import cli

    args = SimpleNamespace(profile="skiimasktimmy")
    settings.apify_token = "hemligt-varde-123"
    cli.cmd_check_setup(args, settings)
    out = capsys.readouterr().out
    assert "APIFY_TOKEN" in out and "hemligt-varde-123" not in out
    settings.apify_token = ""
    cli.cmd_check_setup(args, settings)
    assert "APIFY_TOKEN" in capsys.readouterr().out


def test_larande3_samla_mat_counts_apify_in_the_budget(settings, monkeypatch) -> None:
    from types import SimpleNamespace

    from campaign import cli
    from campaign.budget import Budget

    seen: dict = {}
    monkeypatch.setattr(samling, "load_config", lambda root: {})
    monkeypatch.setattr(
        samling, "measure", lambda con, cfg, token, now, **kw: seen.update(kw) or ["ok"]
    )
    cli.cmd_samla(SimpleNamespace(samla="mat"), settings)
    assert isinstance(seen.get("budget"), Budget)
