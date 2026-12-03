"""Kiosk sounds: one admin-uploaded recording (tone or spoken message) per kiosk action.

Settings keys
    kiosk_sound_enabled               "true"/"false"   master switch
    kiosk_sound_volume                "0".."100"
    kiosk_sound_quiet_start / _end    "HH:MM" or ""    no sound between these (pool local time)
    kiosk_sound_<event>               "/api/uploads/sounds/<file>" or ""  (empty = silent)
    kiosk_sound_<event>_enabled       "true"/"false"   per-action switch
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


def list_sounds(db: Session) -> dict:
    rows = []
    for key, label, when in EVENTS:
        url = get_setting(db, f"kiosk_sound_{key}", "") or ""
        path = _file_for(url)
        exists = bool(path and os.path.isfile(path))
        rows.append({
            "event": key,
            "label": label,
            "description": when,
            "url": url if exists else "",
            "enabled": (get_setting(db, f"kiosk_sound_{key}_enabled", "true") or "true") == "true",
            "size": os.path.getsize(path) if exists else None,
            "missing_file": bool(url) and not exists,
        })
    return {
        "events": rows,
        "enabled": (get_setting(db, "kiosk_sound_enabled", "true") or "true") == "true",
        "volume": get_setting(db, "kiosk_sound_volume", "80"),
        "quiet_start": get_setting(db, "kiosk_sound_quiet_start", ""),
        "quiet_end": get_setting(db, "kiosk_sound_quiet_end", ""),
        "max_bytes": MAX_BYTES,
        "formats": sorted(_FORMATS),
    }


def save_sound(db: Session, event: str, filename: str | None, content: bytes, user: str) -> str:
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
    name = f"{event}_{uuid.uuid4().hex[:8]}.{ext}"
    with open(os.path.join(_sound_dir(), name), "wb") as fh:
        fh.write(content)
    old = get_setting(db, f"kiosk_sound_{event}", "")
    url = URL_PREFIX + name
    update_settings(db, {f"kiosk_sound_{event}": url})
    if old and old != url:
        _remove_file(old)
    logger.info("[SOUND] uploaded event=%s file=%s bytes=%d by=%s", event, name, len(content), user)
    return url


def delete_sound(db: Session, event: str, user: str) -> None:
    _check_event(event)
    old = get_setting(db, f"kiosk_sound_{event}", "")
    update_settings(db, {f"kiosk_sound_{event}": ""})
    _remove_file(old)
    logger.info("[SOUND] removed event=%s by=%s", event, user)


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
