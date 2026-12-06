"""Taket per YouTube-kanal och dag: posting.channel_max_per_day i kampanjens profil."""

from __future__ import annotations

import pytest

from campaign.profile import load_profile

from .conftest import set_profile


def test_the_channel_cap_is_1_by_default(settings):
    assert load_profile("skiimasktimmy", settings.profiles_dir).channel_max_per_day == 1


def test_the_channel_cap_is_read_from_posting(settings):
    set_profile(settings, posting={"channel_max_per_day": 3})
    profile = load_profile("skiimasktimmy", settings.profiles_dir)
    assert profile.channel_max_per_day == 3
    assert not [p for p in profile.problems(settings.root) if "posting" in p]


def test_a_channel_cap_of_0_is_a_problem(settings):
    set_profile(settings, posting={"channel_max_per_day": 0})
    problems = load_profile("skiimasktimmy", settings.profiles_dir).problems(settings.root)
    assert any("posting.channel_max_per_day must be at least 1" in p for p in problems)


def test_a_channel_cap_that_is_not_a_number_stops_the_profile(settings):
    set_profile(settings, posting={"channel_max_per_day": "many"})
    with pytest.raises(SystemExit, match="channel_max_per_day"):
        load_profile("skiimasktimmy", settings.profiles_dir)
