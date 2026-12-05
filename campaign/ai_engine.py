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
from pathlib import Path

TIMEOUT_S = 300
# Kretsbrytare: efter BREAK_AFTER misslyckade körningar i rad hoppas claude -p över i BREAK_S sekunder.
BREAK_AFTER = 3
BREAK_S = 15 * 60
# Underprocessen får bara de här variablerna. Ärver den ANTHROPIC_API_KEY (load_dotenv lägger den i miljön)
# betalar API:t, och ärver den CLAUDE* från en Claude Code-session misslyckas inloggningen.
KEEP_ENV = ("HOME", "USER", "LANG", "TMPDIR")
SYSTEM_PATH = ("/opt/homebrew/bin", "/usr/bin", "/bin")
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
            source = block["source"]
            path = folder / f"bild-{images}.{EXTENSIONS.get(source.get('media_type'), 'jpg')}"
            path.write_bytes(base64.b64decode(source["data"]))
            parts.append(
                f"[Image {images}: open {path} with the Read tool and look at it before you answer.]"
            )
        else:
            raise CliFailed(f"block of type {kind!r} cannot be sent to claude -p")
    return "\n\n".join(parts), images > 0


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
    with _lock:
        if _clock() < _open_until:
            raise CliFailed("claude -p is skipped for a while after failures in a row")
    try:
        data = _run(model=model, system=system, content=content, schema=schema, timeout=timeout)
    except CliFailed:
        _note(False)
        raise
    except (KeyError, TypeError, ValueError, OSError) as exc:  # trasigt block, base64 eller fil
        _note(False)
        raise CliFailed(f"claude -p could not be called: {exc!r}") from exc
    _note(True)
    return data


def _run(
    *,
    model: str,
    system: str | list[dict],
    content: str | list[dict],
    schema: dict | None,
    timeout: float,
) -> dict:
    binary = claude_bin()
    if binary is None:
        raise CliFailed("claude was not found (PATH or ~/.local/bin)")
    env = {key: os.environ[key] for key in KEEP_ENV if key in os.environ}
    env["PATH"] = os.pathsep.join((str(Path(binary).parent), *SYSTEM_PATH))
    with tempfile.TemporaryDirectory(prefix="klipp-claude-") as tmp:
        # /var är en länk till /private/var på macOS; Read-regeln behöver den riktiga vägen
        folder = Path(tmp).resolve()
        system_file = folder / "system.txt"
        system_file.write_text(_text(system), encoding="utf-8")
        prompt, has_images = _prompt(content, folder)
        args = [
            binary, "-p",
            "--output-format", "json",
            "--model", model,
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
        if schema is not None:
            args += ["--json-schema", json.dumps(schema)]
        try:
            # cwd i mappen: ingen CLAUDE.md från repot följer med, och Read når bara mappen
            done = subprocess.run(  # nosec B603 — fast kommando, ingen skal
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
    if done.returncode != 0:
        raise CliFailed(f"claude -p exit {done.returncode}: {(done.stderr or done.stdout)[-300:]}")
    try:
        data = json.loads(done.stdout)
    except ValueError as exc:
        raise CliFailed(f"claude -p gave no JSON: {done.stdout[:200]!r}") from exc
    if not isinstance(data, dict) or data.get("is_error"):
        raise CliFailed(
            f"claude -p failed: {str(data.get('result') if isinstance(data, dict) else data)[:300]}"
        )
    if schema is not None and not isinstance(data.get("structured_output"), dict):
        raise CliFailed("claude -p answered without structured_output")
    if schema is None and not data.get("result"):
        raise CliFailed("claude -p gave an empty answer")
    return data


def usage_tokens(data: dict) -> dict:
    """Tokens ur claude -p:s svar, med samma namn som Budget.record."""
    usage = data.get("usage") or {}
    return {
        "input_tokens": int(usage.get("input_tokens") or 0),
        "output_tokens": int(usage.get("output_tokens") or 0),
        "cache_read": int(usage.get("cache_read_input_tokens") or 0),
        "cache_write": int(usage.get("cache_creation_input_tokens") or 0),
    }
