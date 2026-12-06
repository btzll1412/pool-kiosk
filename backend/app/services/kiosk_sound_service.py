"""Kiosk sounds: one admin-uploaded recording (tone or spoken message) per kiosk action.

Settings keys
    kiosk_sound_enabled               "true"/"false"   master switch
    kiosk_sound_volume                "0".."100"
    kiosk_sound_quiet_start / _end    "HH:MM" or ""    no sound between these (pool local time)
    kiosk_sound_<event>               URL the kiosk plays ("" = silent), derived from the active source
    kiosk_sound_<event>_enabled       "true"/"false"   per-action switch
    kiosk_sound_<event>_source        "recording" | "tts"   which one is active
    kiosk_sound_<event>_recording     URL of the uploaded recording (kept while TTS is active)
    kiosk_sound_<event>_tts           URL of the generated speech (kept while the recording is active)
    kiosk_sound_<event>_tts_text / _tts_voice / _tts_speed   what was typed for the speech
    kiosk_sound_test                  "<event>|<nonce>" written by "Test on kiosk"

Files live in /app/uploads/sounds (host-mounted ./uploads, also embedded in app backups).
"""
from __future__ import annotations

import logging
import os
import secrets
import time
import uuid

from fastapi import HTTPException, status
from sqlalchemy.orm import Session

from app.services.settings_service import get_setting, update_settings

logger = logging.getLogger(__name__)

UPLOAD_DIR = os.environ.get("UPLOAD_DIR", "/app/uploads")
SOUND_SUBDIR = "sounds"
URL_PREFIX = "/api/uploads/sounds/"
MAX_BYTES = 5 * 1024 * 1024

# (key, label shown in the admin, when it plays)
EVENTS: list[tuple[str, str, str]] = [
    ("checkin_success", "Checked in", "A member is checked in (card swipe or tapping Check In)"),
    ("unknown_card", "Card not recognized", "A card is swiped that isn't assigned to anyone"),
    ("no_plan", "No plan", "A recognized member who has never had a plan"),
    ("expired", "Plan expired", "A member whose plan has expired or whose swims are used up"),
    ("frozen", "Membership frozen", "A member whose membership is on hold"),
    ("outside_hours", "Outside hours", "Check-in refused: pool closed or wrong gender hours"),
    ("inactive_member", "Member inactive", "A card belonging to a deactivated member"),
    ("payment_success", "Payment approved", "A card or account payment goes through"),
    ("payment_declined", "Card declined", "A card payment is declined or fails"),
    ("cash_payment", "Cash payment", "A cash payment is recorded (place cash in the box)"),
    ("pin_wrong", "Wrong PIN", "An incorrect PIN is entered"),
    ("pin_locked", "PIN locked", "Too many wrong PINs, the account is locked"),
    ("inactivity_warning", "Are you still there?", "The inactivity warning appears"),
]
EVENT_KEYS = {k for k, _, _ in EVENTS}

# extension -> (content-type served, magic-byte check)
_FORMATS = {
    "mp3": "audio/mpeg",
    "wav": "audio/wav",
    "m4a": "audio/mp4",
    "ogg": "audio/ogg",
}


def _sound_dir() -> str:
    path = os.path.join(UPLOAD_DIR, SOUND_SUBDIR)
    os.makedirs(path, exist_ok=True)
    return path


def _check_event(event: str) -> None:
    if event not in EVENT_KEYS:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Unknown kiosk action")


def _looks_like(ext: str, head: bytes) -> bool:
    if ext == "mp3":
        return head[:3] == b"ID3" or (len(head) > 1 and head[0] == 0xFF and (head[1] & 0xE0) == 0xE0)
    if ext == "wav":
        return head[:4] == b"RIFF" and head[8:12] == b"WAVE"
    if ext == "ogg":
        return head[:4] == b"OggS"
    if ext == "m4a":
        return head[4:8] == b"ftyp"
    return False


def _file_for(url: str | None) -> str | None:
    if not url or not url.startswith(URL_PREFIX):
        return None
    name = os.path.basename(url[len(URL_PREFIX):])
    return os.path.join(_sound_dir(), name) if name else None


def _remove_file(url: str | None) -> None:
    path = _file_for(url)
    if path and os.path.isfile(path):
        try:
            os.remove(path)
            logger.info("[SOUND] removed file %s", os.path.basename(path))
        except OSError:
            logger.exception("[SOUND] could not remove %s", path)


SOURCES = ("recording", "tts")


def _get(db: Session, event: str, suffix: str, default: str = "") -> str:
    return get_setting(db, f"kiosk_sound_{event}{suffix}", default) or default


def _source(db: Session, event: str) -> str:
    src = _get(db, event, "_source", "recording")
    return src if src in SOURCES else "recording"


def _recording_url(db: Session, event: str) -> str:
    url = _get(db, event, "_recording")
    if url:
        return url
    # Before 2026-12-06 the uploaded recording lived directly in kiosk_sound_<event>
    legacy = _get(db, event, "")
    return legacy if legacy and "_tts_" not in legacy and _get(db, event, "_source", "") in ("", "recording") else ""


def _existing(url: str) -> tuple[str, int | None]:
    path = _file_for(url)
    if path and os.path.isfile(path):
        return url, os.path.getsize(path)
    return "", None


def _sync_active(db: Session, event: str) -> str:
    """Point kiosk_sound_<event> (what the kiosk plays) at the active source's file."""
    src = _source(db, event)
    url = _recording_url(db, event) if src == "recording" else _get(db, event, "_tts")
    url, _ = _existing(url)
    update_settings(db, {f"kiosk_sound_{event}": url})
    return url


def list_sounds(db: Session) -> dict:
    from app.services import tts_service

    rows = []
    for key, label, when in EVENTS:
        src = _source(db, key)
        rec_raw = _recording_url(db, key)
        tts_raw = _get(db, key, "_tts")
        rec_url, rec_size = _existing(rec_raw)
        tts_url, tts_size = _existing(tts_raw)
        active = rec_url if src == "recording" else tts_url
        rows.append({
            "event": key,
            "label": label,
            "description": when,
            "source": src,
            "url": active,  # what the kiosk plays now ("" = silent)
            "size": rec_size if src == "recording" else tts_size,
            "enabled": _get(db, key, "_enabled", "true") == "true",
            "recording": {"url": rec_url, "size": rec_size, "missing_file": bool(rec_raw) and not rec_url},
            "tts": {
                "url": tts_url, "size": tts_size, "missing_file": bool(tts_raw) and not tts_url,
                "text": _get(db, key, "_tts_text"),
                "voice": _get(db, key, "_tts_voice", "female"),
                "speed": _get(db, key, "_tts_speed", "normal"),
            },
            "missing_file": (bool(rec_raw) and not rec_url) if src == "recording" else (bool(tts_raw) and not tts_url),
        })
    return {
        "events": rows,
        "enabled": (get_setting(db, "kiosk_sound_enabled", "true") or "true") == "true",
        "volume": get_setting(db, "kiosk_sound_volume", "80"),
        "quiet_start": get_setting(db, "kiosk_sound_quiet_start", ""),
        "quiet_end": get_setting(db, "kiosk_sound_quiet_end", ""),
        "max_bytes": MAX_BYTES,
        "formats": sorted(_FORMATS),
        "tts": tts_service.options(),
    }


def _write(event: str, tag: str, ext: str, content: bytes) -> str:
    name = f"{event}_{tag}{uuid.uuid4().hex[:8]}.{ext}"
    with open(os.path.join(_sound_dir(), name), "wb") as fh:
        fh.write(content)
    return URL_PREFIX + name


def save_sound(db: Session, event: str, filename: str | None, content: bytes, user: str) -> str:
    """Upload a recording for ``event`` and make it the active source."""
    _check_event(event)
    ext = (filename or "").rsplit(".", 1)[-1].lower() if "." in (filename or "") else ""
    if ext not in _FORMATS:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST,
                            detail="Please upload an MP3, WAV, M4A or OGG audio file")
    if not content:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="The file is empty")
    if len(content) > MAX_BYTES:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST,
                            detail=f"File is too large ({len(content) / 1048576:.1f} MB). Maximum is 5 MB.")
    if not _looks_like(ext, content[:16]):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST,
                            detail=f"This doesn't look like a real .{ext} audio file")
    old = _recording_url(db, event)
    url = _write(event, "", ext, content)
    update_settings(db, {f"kiosk_sound_{event}_recording": url, f"kiosk_sound_{event}_source": "recording"})
    _sync_active(db, event)
    if old and old != url:
        _remove_file(old)
    logger.info("[SOUND] uploaded event=%s url=%s bytes=%d by=%s", event, url, len(content), user)
    return url


def save_tts(db: Session, event: str, text: str, voice: str, speed: str, user: str) -> str:
    """Generate speech for ``event`` from ``text`` and make it the active source."""
    from app.services import tts_service

    _check_event(event)
    clean = tts_service.clean_text(text)
    audio = tts_service.synthesize(clean, voice, speed)
    old = _get(db, event, "_tts")
    url = _write(event, "tts_", "wav", audio)
    update_settings(db, {
        f"kiosk_sound_{event}_tts": url,
        f"kiosk_sound_{event}_tts_text": clean,
        f"kiosk_sound_{event}_tts_voice": voice,
        f"kiosk_sound_{event}_tts_speed": speed,
        f"kiosk_sound_{event}_source": "tts",
    })
    _sync_active(db, event)
    if old and old != url:
        _remove_file(old)
    logger.info("[SOUND] tts applied event=%s voice=%s speed=%s chars=%d url=%s by=%s",
                event, voice, speed, len(clean), url, user)
    return url


def set_source(db: Session, event: str, source: str, user: str) -> str:
    _check_event(event)
    if source not in SOURCES:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Source must be recording or tts")
    update_settings(db, {f"kiosk_sound_{event}_source": source})
    url = _sync_active(db, event)
    logger.info("[SOUND] source event=%s -> %s (playing %s) by=%s", event, source, url or "nothing", user)
    return url


def delete_sound(db: Session, event: str, user: str, kind: str | None = None) -> None:
    """Remove the recording or the speech (default: whichever is active)."""
    _check_event(event)
    kind = kind or _source(db, event)
    if kind not in SOURCES:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="kind must be recording or tts")
    if kind == "recording":
        old = _recording_url(db, event)
        update_settings(db, {f"kiosk_sound_{event}_recording": ""})
        if _get(db, event, "") == old:
            update_settings(db, {f"kiosk_sound_{event}": ""})  # legacy layout
    else:
        old = _get(db, event, "_tts")
        update_settings(db, {f"kiosk_sound_{event}_tts": ""})
    _remove_file(old)
    _sync_active(db, event)
    logger.info("[SOUND] removed %s event=%s by=%s", kind, event, user)


def request_test(db: Session, event: str, user: str) -> str:
    _check_event(event)
    if not get_setting(db, f"kiosk_sound_{event}", ""):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Upload a recording for this action first")
    nonce = f"{int(time.time())}{secrets.token_hex(3)}"
    update_settings(db, {"kiosk_sound_test": f"{event}|{nonce}"})
    logger.info("[SOUND] test requested event=%s nonce=%s by=%s", event, nonce, user)
    return nonce


def pending_test(db: Session) -> dict:
    raw = get_setting(db, "kiosk_sound_test", "") or ""
    event, _, nonce = raw.partition("|")
    if event not in EVENT_KEYS or not nonce:
        return {"event": None, "nonce": None, "url": None}
    # The URL travels with the test so it plays even if that action is switched off
    return {"event": event, "nonce": nonce, "url": get_setting(db, f"kiosk_sound_{event}", "") or None}


def kiosk_sound_config(db: Session) -> dict:
    """What the kiosk needs to play sounds: master switch, volume, quiet hours, per-event URLs."""
    events = {}
    for key, _, _ in EVENTS:
        url = get_setting(db, f"kiosk_sound_{key}", "") or ""
        on = (get_setting(db, f"kiosk_sound_{key}_enabled", "true") or "true") == "true"
        events[key] = url if (url and on) else ""
    return {
        "enabled": (get_setting(db, "kiosk_sound_enabled", "true") or "true") == "true",
        "volume": get_setting(db, "kiosk_sound_volume", "80"),
        "quiet_start": get_setting(db, "kiosk_sound_quiet_start", ""),
        "quiet_end": get_setting(db, "kiosk_sound_quiet_end", ""),
        "events": events,
    }
