"""Kiosk sounds: per-action uploaded recordings, admin controls, kiosk config, backups."""
import os

import pytest

from app.models.card import Card
from app.services import backup_service, kiosk_sound_service, tts_service

MP3 = b"ID3\x04\x00\x00\x00\x00\x00\x00" + b"\x00" * 200
WAV = b"RIFF\x24\x00\x00\x00WAVEfmt " + b"\x00" * 200
M4A = b"\x00\x00\x00\x18ftypM4A " + b"\x00" * 200
OGG = b"OggS\x00\x02" + b"\x00" * 200


@pytest.fixture()
def uploads(tmp_path, monkeypatch):
    monkeypatch.setattr(kiosk_sound_service, "UPLOAD_DIR", str(tmp_path))
    monkeypatch.setattr(backup_service, "UPLOADS_DIR", str(tmp_path))
    return tmp_path


def _up(client, headers, event, name, data):
    return client.post(f"/api/settings/kiosk-sounds/{event}", headers=headers, files={"file": (name, data, "application/octet-stream")})


def test_requires_admin(client, uploads):
    assert client.get("/api/settings/kiosk-sounds").status_code in (401, 403)
    assert client.post("/api/settings/kiosk-sounds/checkin_success", files={"file": ("a.mp3", MP3)}).status_code in (401, 403)


def test_lists_every_action(client, admin_headers, seed_settings, uploads):
    body = client.get("/api/settings/kiosk-sounds", headers=admin_headers).json()
    keys = [e["event"] for e in body["events"]]
    assert keys == [k for k, _, _ in kiosk_sound_service.EVENTS] and len(keys) == 13
    assert all(e["url"] == "" and e["enabled"] and e["source"] == "recording" for e in body["events"])
    assert {v["key"] for v in body["tts"]["voices"]} == {"female", "male"}
    assert body["enabled"] is True and body["volume"] == "80" and body["max_bytes"] == 5 * 1024 * 1024


@pytest.mark.parametrize("name,data", [("a.mp3", MP3), ("b.wav", WAV), ("c.m4a", M4A), ("d.ogg", OGG)])
def test_upload_each_format(client, admin_headers, seed_settings, uploads, name, data):
    r = _up(client, admin_headers, "checkin_success", name, data)
    assert r.status_code == 200, r.text
    url = r.json()["url"]
    assert url.startswith("/api/uploads/sounds/checkin_success_")
    assert os.path.isfile(uploads / "sounds" / os.path.basename(url))


def test_rejects_bad_files(client, admin_headers, seed_settings, uploads):
    assert _up(client, admin_headers, "checkin_success", "x.exe", MP3).status_code == 400
    assert _up(client, admin_headers, "checkin_success", "fake.mp3", b"<html>not audio</html>").status_code == 400
    assert _up(client, admin_headers, "checkin_success", "empty.wav", b"").status_code == 400
    big = b"ID3" + b"\x00" * (5 * 1024 * 1024)
    r = _up(client, admin_headers, "checkin_success", "big.mp3", big)
    assert r.status_code == 400 and "5 MB" in r.json()["detail"]
    assert _up(client, admin_headers, "not_an_event", "a.mp3", MP3).status_code == 404
    assert not (uploads / "sounds").exists() or os.listdir(uploads / "sounds") == []


def test_replace_deletes_old_file_and_remove_works(client, admin_headers, seed_settings, uploads):
    first = _up(client, admin_headers, "unknown_card", "a.mp3", MP3).json()["url"]
    second = _up(client, admin_headers, "unknown_card", "b.wav", WAV).json()["url"]
    files = os.listdir(uploads / "sounds")
    assert files == [os.path.basename(second)]
    assert client.delete("/api/settings/kiosk-sounds/unknown_card", headers=admin_headers).status_code == 200
    assert os.listdir(uploads / "sounds") == []
    ev = {e["event"]: e for e in client.get("/api/settings/kiosk-sounds", headers=admin_headers).json()["events"]}
    assert ev["unknown_card"]["url"] == "" and first != second


def test_kiosk_config_respects_switches(client, admin_headers, seed_settings, uploads):
    url = _up(client, admin_headers, "payment_success", "a.mp3", MP3).json()["url"]
    cfg = client.get("/api/kiosk/settings").json()["kiosk_sounds"]
    assert cfg["enabled"] is True and cfg["events"]["payment_success"] == url and cfg["events"]["no_plan"] == ""
    client.put("/api/settings", headers=admin_headers, json={"settings": {"kiosk_sound_payment_success_enabled": "false"}})
    cfg = client.get("/api/kiosk/settings").json()["kiosk_sounds"]
    assert cfg["events"]["payment_success"] == ""


def test_test_on_kiosk(client, admin_headers, seed_settings, uploads):
    assert client.post("/api/settings/kiosk-sounds/frozen/test", headers=admin_headers).status_code == 400  # nothing uploaded
    _up(client, admin_headers, "frozen", "a.mp3", MP3)
    assert client.get("/api/kiosk/sound-test").json() == {"event": None, "nonce": None, "url": None}
    r = client.post("/api/settings/kiosk-sounds/frozen/test", headers=admin_headers)
    assert r.status_code == 200
    t = client.get("/api/kiosk/sound-test").json()
    assert t["event"] == "frozen" and t["nonce"] == r.json()["nonce"] and t["url"].startswith("/api/uploads/sounds/frozen_")


def test_scan_reports_swipe_outcome(client, db, seed_settings, member_with_pin):
    db.add(Card(member_id=member_with_pin.id, rfid_uid="CARD-123", is_active=True)); db.commit()
    body = client.post("/api/kiosk/scan", json={"rfid_uid": "CARD-123"}).json()
    assert body["swipe_outcome"] == "no_plan"


def test_backup_roundtrips_uploaded_files(client, admin_headers, db, seed_settings, uploads):
    url = _up(client, admin_headers, "cash_payment", "a.mp3", MP3).json()["url"]
    data = backup_service.create_backup_data(db)
    rel = "sounds/" + os.path.basename(url)
    assert rel in data["files"]
    os.remove(uploads / rel)
    assert backup_service._restore_upload_files(data["files"]) == 1
    assert (uploads / rel).read_bytes() == MP3
    # a crafted path can never escape the uploads folder
    assert backup_service._restore_upload_files({"../../evil.txt": "aGk="}) == 0


# ---------------------------------------------------------------- text-to-speech

FAKE_WAV = b"RIFF\x24\x00\x00\x00WAVEfmt " + b"\x00" * 100


@pytest.fixture()
def fake_tts(monkeypatch):
    calls = []

    def synth(text, voice="female", speed="normal"):
        if voice not in tts_service.VOICES or speed not in tts_service.SPEEDS:
            from fastapi import HTTPException
            raise HTTPException(status_code=400, detail="bad voice/speed")
        calls.append((text, voice, speed))
        return FAKE_WAV + text.encode()

    monkeypatch.setattr(tts_service, "synthesize", synth)
    return calls


def _events(client, headers):
    return {e["event"]: e for e in client.get("/api/settings/kiosk-sounds", headers=headers).json()["events"]}


def test_tts_preview_returns_audio_and_saves_nothing(client, admin_headers, seed_settings, uploads, fake_tts):
    r = client.post("/api/settings/kiosk-sounds/tts-preview", headers=admin_headers,
                    json={"text": "Welcome!", "voice": "male", "speed": "faster"})
    assert r.status_code == 200 and r.headers["content-type"] == "audio/wav" and r.content.startswith(b"RIFF")
    assert fake_tts == [("Welcome!", "male", "faster")]
    assert not (uploads / "sounds").exists() or os.listdir(uploads / "sounds") == []
    assert client.post("/api/settings/kiosk-sounds/tts-preview", json={"text": "x"}).status_code in (401, 403)


def test_tts_text_validation(client, admin_headers, seed_settings, uploads):
    assert client.post("/api/settings/kiosk-sounds/tts-preview", headers=admin_headers, json={"text": "   "}).status_code == 400
    r = client.post("/api/settings/kiosk-sounds/tts-preview", headers=admin_headers, json={"text": "a" * 301})
    assert r.status_code == 400 and "300" in r.json()["detail"]


def test_apply_tts_then_switch_back_to_recording(client, admin_headers, seed_settings, uploads, fake_tts):
    rec = _up(client, admin_headers, "checkin_success", "a.mp3", MP3).json()["url"]
    r = client.post("/api/settings/kiosk-sounds/checkin_success/tts", headers=admin_headers,
                    json={"text": "Welcome! Enjoy your swim.", "voice": "female", "speed": "normal"})
    assert r.status_code == 200, r.text
    tts_url = r.json()["url"]
    assert "checkin_success_tts_" in tts_url and tts_url.endswith(".wav")
    ev = _events(client, admin_headers)["checkin_success"]
    assert ev["source"] == "tts" and ev["url"] == tts_url
    assert ev["tts"]["text"] == "Welcome! Enjoy your swim." and ev["recording"]["url"] == rec  # recording kept
    assert client.get("/api/kiosk/settings").json()["kiosk_sounds"]["events"]["checkin_success"] == tts_url

    assert client.put("/api/settings/kiosk-sounds/checkin_success/source", headers=admin_headers, json={"source": "recording"}).status_code == 200
    assert client.get("/api/kiosk/settings").json()["kiosk_sounds"]["events"]["checkin_success"] == rec
    ev = _events(client, admin_headers)["checkin_success"]
    assert ev["source"] == "recording" and ev["tts"]["url"] == tts_url  # speech kept too


def test_reapply_tts_replaces_old_file(client, admin_headers, seed_settings, uploads, fake_tts):
    first = client.post("/api/settings/kiosk-sounds/no_plan/tts", headers=admin_headers, json={"text": "One"}).json()["url"]
    second = client.post("/api/settings/kiosk-sounds/no_plan/tts", headers=admin_headers, json={"text": "Two", "voice": "male"}).json()["url"]
    assert first != second and os.listdir(uploads / "sounds") == [os.path.basename(second)]
    ev = _events(client, admin_headers)["no_plan"]
    assert ev["tts"]["text"] == "Two" and ev["tts"]["voice"] == "male"


def test_switch_to_empty_source_is_silent(client, admin_headers, seed_settings, uploads, fake_tts):
    client.post("/api/settings/kiosk-sounds/frozen/tts", headers=admin_headers, json={"text": "On hold"})
    client.put("/api/settings/kiosk-sounds/frozen/source", headers=admin_headers, json={"source": "recording"})
    assert client.get("/api/kiosk/settings").json()["kiosk_sounds"]["events"]["frozen"] == ""
    assert client.put("/api/settings/kiosk-sounds/frozen/source", headers=admin_headers, json={"source": "bogus"}).status_code == 400


def test_remove_each_kind(client, admin_headers, seed_settings, uploads, fake_tts):
    rec = _up(client, admin_headers, "expired", "a.mp3", MP3).json()["url"]
    tts = client.post("/api/settings/kiosk-sounds/expired/tts", headers=admin_headers, json={"text": "Expired"}).json()["url"]
    assert client.delete("/api/settings/kiosk-sounds/expired?kind=recording", headers=admin_headers).status_code == 200
    ev = _events(client, admin_headers)["expired"]
    assert ev["recording"]["url"] == "" and ev["url"] == tts  # speech still active
    assert client.delete("/api/settings/kiosk-sounds/expired", headers=admin_headers).status_code == 200  # active = tts
    ev = _events(client, admin_headers)["expired"]
    assert ev["url"] == "" and ev["tts"]["url"] == "" and os.listdir(uploads / "sounds") == []
    assert rec != tts


def test_upload_after_tts_makes_recording_active(client, admin_headers, seed_settings, uploads, fake_tts):
    client.post("/api/settings/kiosk-sounds/pin_wrong/tts", headers=admin_headers, json={"text": "Wrong PIN"})
    rec = _up(client, admin_headers, "pin_wrong", "a.wav", WAV).json()["url"]
    ev = _events(client, admin_headers)["pin_wrong"]
    assert ev["source"] == "recording" and ev["url"] == rec and ev["tts"]["url"]


def test_legacy_recording_layout_still_works(client, admin_headers, db, seed_settings, uploads):
    from app.services.settings_service import update_settings
    (uploads / "sounds").mkdir(parents=True, exist_ok=True)
    (uploads / "sounds" / "cash_payment_abc12345.mp3").write_bytes(MP3)
    update_settings(db, {"kiosk_sound_cash_payment": "/api/uploads/sounds/cash_payment_abc12345.mp3"})
    ev = _events(client, admin_headers)["cash_payment"]
    assert ev["source"] == "recording" and ev["url"].endswith("cash_payment_abc12345.mp3")


@pytest.mark.skipif(not tts_service.available(), reason="Piper voices not installed here")
def test_real_piper_generates_wav():
    audio = tts_service.synthesize("Welcome! Enjoy your swim.", "female", "normal")
    assert audio[:4] == b"RIFF" and audio[8:12] == b"WAVE" and len(audio) > 20000
