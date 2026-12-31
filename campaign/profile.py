"""Kampanjprofil: en YAML-fil per kampanj med alla regler på ett ställe."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

import yaml

from .smak import check_style

PLATFORMS = ("tiktok", "youtube_shorts", "instagram_reels")
MUSIC_MODES = ("off", "auto", "forbidden")
EFFECTS_LEVELS = {"off": None, "moments": "moments", "auto": "full"}  # kampanjens val: nivån i effekter.add
FRAMES_MAX = 8
HOOK_STYLES = ("sans", "serif")
GENRES = ("fps", "gta", "prat", "irl")  # viral-grundens genrer (campaign/grund.py)


@dataclass
class Profile:
    name: str
    streamer: str
    language: str = "en"
    min_seconds: float = 7.0
    max_seconds: float = 60.0
    formats: list[dict] = field(default_factory=list)
    text: str = ""
    text_required: bool = False
    text_position: str = "top"  # top | bottom
    text_font_size: int = 46
    text_font_file: str | None = None
    # titeln överst hela klippet; None = på när text inte krävs
    hook_text: bool | None = None
    hook_style: str = "sans"  # rubrikens stil: sans | serif (versaler)
    overlay_file: str | None = None
    overlay_required: bool = False
    overlay_mode: str = "full"  # full | top | bottom
    facecam_required: bool = False
    safe_top: float = 0.07
    safe_bottom: float = 0.20
    caption_tag_line: str = ""  # egen rad efter texten, t.ex. "#ad #blizzardpartner"; hashtags följer på raden
    caption_max_extra_hashtags: int | None = None  # högst så många hashtags utöver taggraden
    caption_title_hashtags: int | None = None  # så många hashtags i YouTube-titeln; None = titeln som förut
    caption_must_include: list[str] = field(default_factory=list)
    hashtags: list[str] = field(default_factory=list)
    game_hashtag: bool = True
    caption_template: str = "{title}"
    forbidden_words: list[str] = field(default_factory=list)  # hela ord som inte får stå i captionen
    lufs: float = -14.0
    engagement: list[dict] = field(default_factory=list)
    payment: dict = field(default_factory=dict)
    audience_countries: str | None = None  # länderna vars visningar betalas, som de visas i Statistik
    clipsmith_config: str | None = None  # clipsmiths inställningar för kampanjen, t.ex. config.timmy.yaml
    preferred_games: list[str] = field(default_factory=list)  # spel som ger poäng i Senaste streams
    active: bool = True  # false = kampanjen syns bara under Kampanjer i appen
    archived: bool = False  # true = i Arkiv; räknas alltid som avstängd
    # Kontona kampanjen postar från, per plattform (tiktok, youtube_shorts): id, användarnamn eller handle.
    # Saknas plattformen får alla kopplade konton användas.
    accounts: dict[str, list[str]] = field(default_factory=dict)
    max_posts_per_day: int = 3  # per konto och svensk dag
    channel_max_per_day: int = 1  # klipp per kanalpaket (en YouTube-kanal) och dag i postningsplanen
    min_gap_minutes: int = 120  # schemat varnar när två inlägg på samma konto ligger närmare
    # finish: ta bort tystnad och utfyllnadsord, och visa hooken först (bara klipp med ordfil)
    cut_silence: bool = True
    cut_fillers: bool = True
    cold_open: bool = True
    mask_swears: bool = False  # svordomar i den inbrända undertexten blir f***; bara om kampanjen vill det
    # Kontots fasta stil för en ny version: konto (id eller namn som i accounts) -> font, overlay, sticker,
    # start_cut_s. Saknas kontot: standardvärden.
    accounts_style: dict[str, dict] = field(default_factory=dict)
    search_default_scope: str = "latest"  # chatten letar i: latest = senaste materialet, all = allt
    style: str = ""  # smakfilen smak/<style>.md som går in i Claudes val; tom = ingen
    max_candidates: int = 20  # så många kandidater som Claude får se (clip.max_candidates, 10-60; under 10 får replikerna inga platser)
    genre: str | None = None  # fps | gta | prat | irl: viral-grunden i urvalet; None = bara det gemensamma lagret
    window_before_s: float = 60  # sekunder transkript före kandidatens mitt till Claude (clip.window_before_s, 30-120)
    frames: int = 0  # bildrutor per kandidat i urvalet (0-8); 0 = av
    music: str = "off"  # off | auto (editorn lägger en låt ur biblioteket) | forbidden
    music_mood: str = "hype"  # vilken stämning music auto väljer i biblioteket
    effects: str = "off"  # off | moments: klippets starkaste ögonblick | auto: hela klippet (campaign/effekter.py)
    raw: dict = field(default_factory=dict)

    def __post_init__(self) -> None:
        if self.hook_text is None:
            self.hook_text = not self.text_required
        self.hook_style = self.hook_style or "sans"  # hook_style: null i YAML

    @property
    def effects_level(self) -> str | None:
        """Nivån som effekter.add tar, eller None när kampanjen inte vill ha effekter."""
        return EFFECTS_LEVELS[self.effects]

    @property
    def format_ids(self) -> list[str]:
        return [f["id"] for f in self.formats]

    @property
    def platforms(self) -> list[str]:
        """Där kampanjen postas. Saknas listan eller är den tom: alla plattformar."""
        value = self.raw.get("platforms")
        return [str(p) for p in value] if isinstance(value, list) and value else list(PLATFORMS)

    def multi(self, platform: str) -> bool:
        """Kampanjen postar från flera konton på plattformen (tiktok, youtube_shorts). Annars gäller ett inlägg
        per klipp och plattform."""
        return len(self.accounts.get(platform) or []) >= 2

    @property
    def content_rewards_url(self) -> str | None:
        """Kampanjen i Content Rewards, bara en https-adress."""
        links = self.raw.get("links")
        url = links.get("content_rewards") if isinstance(links, dict) else None
        return url if isinstance(url, str) and url.startswith("https://") else None

    @property
    def min_views(self) -> int:
        return int(self.payment.get("min_views", 0))

    def overlay_path(self, root: Path) -> Path | None:
        return (Path(root) / self.overlay_file) if self.overlay_file else None

    def engagement_min(self, views: int) -> float | None:
        """Lägsta engagemang i procent som kampanjen kräver vid ett visst antal visningar."""
        for step in self.engagement:
            limit = step.get("views_up_to")
            if limit is None or views < limit:
                return float(step["min"])
        return None

    def problems(self, root: Path) -> list[str]:
        """Det som saknas innan profilen går att använda fullt ut."""
        found: list[str] = []
        if self.text_required and not self.text:
            found.append("on_screen_text.text is empty, but the campaign requires on-screen text.")
        overlay = self.overlay_path(root)
        if self.overlay_required and (overlay is None or not overlay.exists()):
            found.append(
                f"The overlay image is missing: {self.overlay_file}. "
                "Download it from the campaign. Upload it under Overlay."
            )
        choices = ((self.text_position, ("top", "bottom"), "on_screen_text.position must be top or bottom."),
                   (self.hook_style, HOOK_STYLES, "on_screen_text.hook_style must be sans or serif."),
                   (self.overlay_mode, ("full", "top", "bottom"), "overlay.mode must be full, top or bottom."))
        found += [message for value, allowed, message in choices if value not in allowed]
        if self.min_seconds >= self.max_seconds:
            found.append("clip.min_seconds must be less than clip.max_seconds.")
        if self.max_posts_per_day < 1 or self.min_gap_minutes < 0:
            found.append("posting.max_per_day must be at least 1, and posting.min_gap_minutes cannot be negative.")
        if self.channel_max_per_day < 1:
            found.append("posting.channel_max_per_day must be at least 1.")
        if self.style and not (Path(root) / "smak" / f"{self.style}.md").is_file():
            found.append(f"The taste file is missing: smak/{self.style}.md. Create the file or change style in the campaign.")
        if self.genre is not None and self.genre not in GENRES:
            found.append(f"genre must be fps, gta, prat or irl, not {self.genre!r}.")
        return found


def _number(section: dict, key: str, default: float, label: str, kind: type = float):
    """Fältet som tal. Fel värde ger ett fel som nämner fältet, till exempel clip.min_seconds."""
    value = section.get(key, default)
    try:
        return kind(value)
    except (TypeError, ValueError):
        what = "a whole number" if kind is int else "a number"
        raise SystemExit(f"{label} must be {what}, not {value!r}.") from None


def _title_hashtags(caption: dict) -> int | None:
    if caption.get("title_hashtags") is None:
        return None
    value = _number(caption, "title_hashtags", 0, "caption.title_hashtags", int)
    if not 1 <= value <= 10:
        raise SystemExit(f"caption.title_hashtags must be between 1 and 10, not {value}.")
    return value


def _max_candidates(clip: dict) -> int:
    value = _number(clip, "max_candidates", 20, "clip.max_candidates", int)
    if not 10 <= value <= 60:
        raise SystemExit(f"clip.max_candidates must be between 10 and 60, not {value}.")
    return value


def _window_before_s(clip: dict) -> float:
    value = _number(clip, "window_before_s", 60, "clip.window_before_s")
    if not 30 <= value <= 120:
        raise SystemExit(f"clip.window_before_s must be between 30 and 120, not {value:g}.")
    return value


def _accounts(data: dict) -> dict[str, list[str]]:
    value = data.get("accounts") or {}
    if not (isinstance(value, dict) and all(isinstance(v, list) for v in value.values())):
        raise SystemExit("accounts must be a map with a list per platform, for example tiktok: [account].")
    return {str(key): [str(a).strip().lstrip("@") for a in names if str(a).strip()] for key, names in value.items()}


def _edit(data: dict) -> dict[str, bool]:
    value = data.get("edit") or {}
    if not isinstance(value, dict):
        raise SystemExit("edit must be a map, for example edit: {cut_silence: true}.")
    flags = {key: value.get(key, True) for key in ("cut_silence", "cut_fillers", "cold_open")}
    for key, flag in flags.items():
        if not isinstance(flag, bool):
            raise SystemExit(f"edit.{key} must be true or false, not {flag!r}.")
    return flags


def _mask_swears(data: dict) -> bool:
    section = data.get("subtitles") or {}
    if not isinstance(section, dict):
        raise SystemExit("subtitles must be a map, for example subtitles: {mask_swears: true}.")
    value = section.get("mask_swears", False)
    if not isinstance(value, bool):
        raise SystemExit(f"subtitles.mask_swears must be true or false, not {value!r}.")
    return value


def _accounts_style(data: dict) -> dict[str, dict]:
    value = data.get("accounts_style") or {}
    if not isinstance(value, dict) or not all(isinstance(style, dict) for style in value.values()):
        raise SystemExit("accounts_style must be a map with one style per account, for example "
                         "accounts_style: {account: {font: Impact}}.")
    styles = {}
    for account, style in value.items():
        where = f"accounts_style.{account}"
        for key, kinds in (("font", (str,)), ("overlay", (str,)), ("sticker", (dict,))):
            if style.get(key) is not None and not isinstance(style[key], kinds):
                raise SystemExit(f"{where}.{key} has the wrong type: {style[key]!r}.")
        styles[str(account)] = {**style, "start_cut_s": _number(style, "start_cut_s", 0, f"{where}.start_cut_s")}
    return styles


def _search_scope(data: dict) -> str:
    search = data.get("search") or {}
    if not isinstance(search, dict):
        raise SystemExit("search must be a map, for example search: {default_scope: all}.")
    scope = search.get("default_scope", "latest")
    if scope not in ("latest", "all"):
        raise SystemExit(f"search.default_scope must be latest or all, not {scope!r}.")
    return scope


def _forbidden_words(data: dict) -> list[str]:
    value = data.get("forbidden_words") or []
    if not (isinstance(value, list) and all(isinstance(word, str) for word in value)):
        raise SystemExit("forbidden_words must be a list of words, for example forbidden_words: [casino].")
    return [word.strip() for word in value if word.strip()]


def _frames(data: dict) -> int:
    value = data.get("frames", 0)
    if isinstance(value, bool) or not isinstance(value, int) or not 0 <= value <= FRAMES_MAX:
        raise SystemExit(f"frames must be a whole number from 0 to {FRAMES_MAX}, not {value!r}.")
    return value


def _music(data: dict) -> tuple[str, str]:
    mode = data.get("music", "off")
    mode = "off" if mode is False or mode is None else mode  # YAML läser off som false
    if mode not in MUSIC_MODES:
        raise SystemExit(f"music must be off, auto or forbidden, not {mode!r}.")
    mood = data.get("music_mood") or "hype"
    if not isinstance(mood, str):
        raise SystemExit(f"music_mood must be a word like hype or calm, not {mood!r}.")
    return mode, mood.strip() or "hype"


def _effects(data: dict) -> str:
    mode = data.get("effects") or "off"  # YAML läser off som false
    if mode not in list(EFFECTS_LEVELS):  # en lista i YAML går inte att slå upp i en dict
        raise SystemExit(f"effects must be one of {', '.join(EFFECTS_LEVELS)}, not {mode!r}.")
    return mode


def _style(data: dict) -> str:
    try:
        return check_style(str(data.get("style") or "").strip().lower())
    except ValueError as error:
        raise SystemExit(str(error)) from None


def load_profile(name_or_path: str | Path, profiles_dir: Path) -> Profile:
    """Läs en profil. Ange namnet (skiimasktimmy) eller en sökväg till YAML-filen."""
    path = Path(name_or_path)
    if not path.suffix:
        path = Path(profiles_dir) / f"{name_or_path}.yaml"
    if not path.exists():
        raise SystemExit(f"No campaign found: {path}")
    data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    for key in ("name", "streamer"):
        if not data.get(key):
            raise SystemExit(f"The campaign file {path.name} lacks the field {key!r}.")
    clip = data.get("clip") or {}
    text = data.get("on_screen_text") or {}
    overlay = data.get("overlay") or {}
    safe = data.get("safe_zone") or {}
    caption = data.get("caption") or {}
    music, music_mood = _music(data)
    return Profile(
        name=path.stem,  # filnamnet är kampanjens id; data["name"] är bara en etikett
        streamer=data["streamer"],
        language=data.get("language", "en"),
        min_seconds=_number(clip, "min_seconds", 7, "clip.min_seconds"),
        max_seconds=_number(clip, "max_seconds", 60, "clip.max_seconds"),
        max_candidates=_max_candidates(clip),
        window_before_s=_window_before_s(clip),
        formats=list(data.get("formats") or []),
        text=str(text.get("text") or ""),
        text_required=bool(text.get("required", False)),
        text_position=text.get("position", "top"),
        text_font_size=_number(text, "font_size", 46, "on_screen_text.font_size", int),
        text_font_file=text.get("font_file"),
        hook_text=None if text.get("hook_text") is None else bool(text["hook_text"]),
        hook_style=text.get("hook_style", "sans"),
        overlay_file=overlay.get("file"),
        overlay_required=bool(overlay.get("required", False)),
        overlay_mode=overlay.get("mode", "full"),
        facecam_required=bool((data.get("facecam") or {}).get("required", False)),
        safe_top=_number(safe, "top", 0.07, "safe_zone.top"),
        safe_bottom=_number(safe, "bottom", 0.20, "safe_zone.bottom"),
        caption_tag_line=str(caption.get("tag_line") or ""),
        caption_max_extra_hashtags=None if caption.get("max_extra_hashtags") is None else _number(
            caption, "max_extra_hashtags", 0, "caption.max_extra_hashtags", int),
        caption_title_hashtags=_title_hashtags(caption),
        caption_must_include=list(caption.get("must_include") or []),
        hashtags=list(caption.get("hashtags") or []),
        game_hashtag=bool(caption.get("game_hashtag", True)),
        caption_template=caption.get("template", "{title}"),
        forbidden_words=_forbidden_words(data),
        lufs=_number(data.get("audio") or {}, "lufs", -14, "audio.lufs"),
        engagement=list(data.get("engagement_min_percent") or []),
        payment=dict(data.get("payment") or {}),
        audience_countries=str(data["audience_countries"]) if data.get("audience_countries") else None,
        clipsmith_config=data.get("clipsmith_config"),
        preferred_games=[str(g) for g in data.get("preferred_games") or []],
        active=data.get("active") is not False and data.get("archived") is not True,
        archived=data.get("archived") is True,
        accounts=_accounts(data),
        max_posts_per_day=_number(data.get("posting") or {}, "max_per_day", 3, "posting.max_per_day", int),
        min_gap_minutes=_number(data.get("posting") or {}, "min_gap_minutes", 120, "posting.min_gap_minutes", int),
        channel_max_per_day=_number(data.get("posting") or {}, "channel_max_per_day", 1,
                                    "posting.channel_max_per_day", int),
        **_edit(data),
        mask_swears=_mask_swears(data),
        accounts_style=_accounts_style(data),
        search_default_scope=_search_scope(data),
        style=_style(data),
        frames=_frames(data),
        music=music,
        music_mood=music_mood,
        effects=_effects(data),
        genre=None if data.get("genre") in (None, "") else str(data["genre"]),
        raw=data,
    )
