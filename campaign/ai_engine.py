"""Kör Claude Code CLI (claude -p) med Robins abonnemang, i stället för API:t.

Brain och AnthropicProvider provar det här först när KLIPP_AI_ENGINE är abonnemang.
Ett CliFailed betyder att anropet går till API:t i stället.
"""

from __future__ import annotations

import base64
import json
import logging
import os
import shutil
import subprocess  # nosec B404
import tempfile
import threading
import time
from dataclasses import dataclass
from pathlib import Path

TIMEOUT_S = 300
# Kretsbrytare: efter BREAK_AFTER misslyckade körningar i rad hoppas claude -p över i BREAK_S sekunder.
BREAK_AFTER = 3
BREAK_S = 15 * 60
# Underprocessen får bara de här variablerna. Ärver den ANTHROPIC_API_KEY (load_dotenv lägger den i miljön)
# betalar API:t, och ärver den CLAUDE* från en Claude Code-session misslyckas inloggningen.
KEEP_ENV = ("HOME", "USER", "LANG", "TMPDIR")
SYSTEM_PATH = ("/opt/homebrew/bin", "/usr/bin", "/bin")
# Budget.record-namnet och nyckeln i claude -p:s usage
USAGE_KEYS = {
    "input_tokens": "input_tokens",
    "output_tokens": "output_tokens",
    "cache_read": "cache_read_input_tokens",
    "cache_write": "cache_creation_input_tokens",
}
EXTENSIONS = {"image/jpeg": "jpg", "image/png": "png", "image/webp": "webp", "image/gif": "gif"}


log = logging.getLogger(__name__)


class CliFailed(RuntimeError):
    """claude -p gav inget användbart svar: fel, tidsgräns, nådd gräns eller trasig JSON."""


_clock = time.monotonic  # testerna byter den mot en fejkad klocka
_lock = threading.Lock()
_failures = 0
_open_until = 0.0


def _note(ok: bool) -> None:
    """Räkna misslyckanden i rad. Det tredje öppnar brytaren; en lyckad körning nollställer."""
    global _failures, _open_until
    with _lock:
        _failures = 0 if ok else _failures + 1
        if _failures >= BREAK_AFTER:
            if _clock() >= _open_until:  # varna en gång per öppning, inte för samtidiga fel
                log.warning(
                    "claude -p skipped for %d min after %d failures in a row",
                    BREAK_S // 60,
                    BREAK_AFTER,
                )
            _open_until = _clock() + BREAK_S


def _check_breaker() -> None:
    """CliFailed direkt när brytaren är öppen: claude körs inte alls."""
    with _lock:
        if _clock() < _open_until:
            raise CliFailed("claude -p is skipped for a while after failures in a row")


def claude_bin() -> str | None:
    """Sökvägen till claude. Launchd-tjänstens PATH saknar ~/.local/bin, där installationen lägger den."""
    found = shutil.which("claude")
    if found:
        return found
    local = Path.home() / ".local" / "bin" / "claude"
    return str(local) if local.exists() else None


def _text(system: str | list[dict]) -> str:
    """Systemprompten som text. Den kan vara en lista med textblock, som till API:t."""
    if isinstance(system, str):
        return system
    return "\n\n".join(block["text"] for block in system)


def _prompt(content: str | list[dict], folder: Path) -> tuple[str, bool]:
    """Prompten som text. Bildblock sparas som filer i `folder`, och prompten säger var de ligger."""
    if isinstance(content, str):
        return content, False
    parts, images = [], 0
    for block in content:
        kind = block.get("type")
        if kind == "text":
            parts.append(block["text"])
        elif kind == "image" and block.get("source", {}).get("type") == "base64":
            images += 1
            parts.append(_save_image(block["source"], folder, images))
        else:
            raise CliFailed(f"block of type {kind!r} cannot be sent to claude -p")
    return "\n\n".join(parts), images > 0


@dataclass(frozen=True)
class _Call:
    """Det run_claude fick: vad som ska frågas och hur länge det får ta."""

    model: str
    system: str | list[dict]
    content: str | list[dict]
    schema: dict | None
    timeout: float


def _save_image(source: dict, folder: Path, number: int) -> str:
    """Sparar en base64-bild i `folder`. Returnerar raden som säger var den ligger."""
    path = folder / f"bild-{number}.{EXTENSIONS.get(source.get('media_type', ''), 'jpg')}"
    path.write_bytes(base64.b64decode(source["data"]))
    return f"[Image {number}: open {path} with the Read tool and look at it before you answer.]"


def run_claude(
    *,
    model: str,
    system: str | list[dict],
    content: str | list[dict],
    schema: dict | None = None,
    timeout: float = TIMEOUT_S,
) -> dict:
    """Ett anrop till claude -p. Returnerar svaret från --output-format json: result (text),
    structured_output (när schema gavs) och usage. Allt som inte ger ett svar blir CliFailed.
    Är brytaren öppen körs claude inte alls, och anropet blir CliFailed direkt."""
    _check_breaker()
    try:
        data = _run(_Call(model, system, content, schema, timeout))
    except CliFailed:
        _note(False)
        raise
    except (KeyError, TypeError, ValueError, OSError) as exc:  # trasigt block, base64 eller fil
        _note(False)
        raise CliFailed(f"claude -p could not be called: {exc!r}") from exc
    _note(True)
    return data


def _run(call: _Call) -> dict:
    binary = claude_bin()
    if binary is None:
        raise CliFailed("claude was not found (PATH or ~/.local/bin)")
    with tempfile.TemporaryDirectory(prefix="klipp-claude-") as tmp:
        # /var är en länk till /private/var på macOS; Read-regeln behöver den riktiga vägen
        folder = Path(tmp).resolve()
        args, prompt = _command(binary, call, folder)
        done = _execute(args, prompt, folder, call.timeout)
    return _answer(done, call.schema)


def _command(binary: str, call: _Call, folder: Path) -> tuple[list[str], str]:
    """Kommandoraden och prompten. Systemprompten och bilderna sparas som filer i `folder`."""
    system_file = folder / "system.txt"
    system_file.write_text(_text(call.system), encoding="utf-8")
    prompt, has_images = _prompt(call.content, folder)
    args = [
        binary, "-p",
        "--output-format", "json",
        "--model", call.model,
        "--system-prompt-file", str(system_file),
        "--strict-mcp-config",
        "--setting-sources", "",
        "--disable-slash-commands",
        "--no-session-persistence",
        # Prompten har otrodd text (chatten): filverktygen stannar i mappen, och inget väntar på ett ja
        "--restricted",
        "--permission-prompts", "none",
    ]  # fmt: skip
    if has_images:
        args += [
            "--tools",
            "Read",
            "--allowedTools",
            f"Read(/{folder}/**)",
            "--add-dir",
            str(folder),
        ]
    else:
        args += ["--tools", ""]
    if call.schema is not None:
        args += ["--json-schema", json.dumps(call.schema)]
    return args, prompt


def _execute(
    args: list[str], prompt: str, folder: Path, timeout: float
) -> subprocess.CompletedProcess[str]:
    """Kör claude med en ren miljö. cwd i mappen: ingen CLAUDE.md från repot följer med."""
    env = {key: os.environ[key] for key in KEEP_ENV if key in os.environ}
    env["PATH"] = os.pathsep.join((str(Path(args[0]).parent), *SYSTEM_PATH))
    try:
        return subprocess.run(  # nosec B603 — fast kommando, ingen skal
            args,
            input=prompt,
            capture_output=True,
            text=True,
            env=env,
            cwd=folder,
            timeout=timeout,
            check=False,
        )
    except (subprocess.TimeoutExpired, OSError) as exc:
        raise CliFailed(f"claude -p did not finish: {exc}") from exc


def _answer(done: subprocess.CompletedProcess[str], schema: dict | None) -> dict:
    """Svaret ur stdout. Fel, trasig JSON och tomma svar blir CliFailed."""
    data = _parse(done)
    if schema is not None:
        if not isinstance(data.get("structured_output"), dict):
            raise CliFailed("claude -p answered without structured_output")
    elif not data.get("result"):
        raise CliFailed("claude -p gave an empty answer")
    return data


def _check_exit(done: subprocess.CompletedProcess[str]) -> None:
    if done.returncode != 0:
        tail = (done.stderr or done.stdout)[-300:]
        raise CliFailed(f"claude -p exit {done.returncode}: {tail}")


def _parse(done: subprocess.CompletedProcess[str]) -> dict:
    """stdout som ett JSON-objekt. Felkod, trasig JSON och is_error blir CliFailed."""
    _check_exit(done)
    try:
        data = json.loads(done.stdout)
    except ValueError as exc:
        raise CliFailed(f"claude -p gave no JSON: {done.stdout[:200]!r}") from exc
    if not isinstance(data, dict):
        raise CliFailed(f"claude -p failed: {str(data)[:300]}")
    if data.get("is_error"):
        raise CliFailed(f"claude -p failed: {str(data.get('result'))[:300]}")
    return data


def usage_tokens(data: dict) -> dict:
    """Tokens ur claude -p:s svar, med samma namn som Budget.record."""
    usage = data.get("usage") or {}
    return {name: int(usage.get(key) or 0) for name, key in USAGE_KEYS.items()}
