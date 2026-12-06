"""Text-to-speech for kiosk sounds (Piper, runs offline inside the backend container).

Voices are loaded only while generating (≈0.5 s, ≈150 MB peak) and released afterwards, so the
backend's resident memory does not grow. Output is a mono 22.05 kHz WAV.
"""
from __future__ import annotations

import io
import json
import logging
import os
import threading
import time
import wave

from fastapi import HTTPException, status

logger = logging.getLogger(__name__)

VOICE_DIR = os.environ.get("PIPER_VOICE_DIR", "/opt/piper-voices")
MAX_TEXT = 300

# key -> (label for the admin, Piper model name)
VOICES: dict[str, tuple[str, str]] = {
    "female": ("Female (Lessac)", "en_US-lessac-medium"),
    "male": ("Male (Ryan)", "en_US-ryan-medium"),
}
# key -> (label, Piper length_scale: >1 slower, <1 faster)
SPEEDS: dict[str, tuple[str, float]] = {
    "slower": ("Slower", 1.2),
    "normal": ("Normal", 1.0),
    "faster": ("Faster", 0.85),
}

_lock = threading.Lock()  # one generation at a time keeps the memory peak bounded


def options() -> dict:
    return {
        "voices": [{"key": k, "label": v[0], "available": _model_path(k) is not None} for k, v in VOICES.items()],
        "speeds": [{"key": k, "label": v[0]} for k, v in SPEEDS.items()],
        "max_text": MAX_TEXT,
        "available": available(),
    }


def _model_path(voice: str) -> str | None:
    name = VOICES.get(voice, (None, None))[1]
    if not name:
        return None
    path = os.path.join(VOICE_DIR, f"{name}.onnx")
    return path if os.path.isfile(path) and os.path.isfile(path + ".json") else None


def available() -> bool:
    try:
        import piper_tts  # noqa: F401
    except Exception:
        return False
    return any(_model_path(k) for k in VOICES)


def clean_text(text: str | None) -> str:
    t = " ".join((text or "").split())
    if not t:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Please type what the kiosk should say")
    if len(t) > MAX_TEXT:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=f"Text must be {MAX_TEXT} characters or less")
    return t


def _load_voice(model_path: str):
    from piper_tts import PiperVoice

    try:  # explicit thread counts: avoids onnxruntime CPU-affinity errors inside LXC containers
        import onnxruntime
        from piper_tts.config import PiperConfig

        opts = onnxruntime.SessionOptions()
        opts.intra_op_num_threads = 2
        opts.inter_op_num_threads = 1
        opts.log_severity_level = 3
        with open(model_path + ".json", encoding="utf-8") as fh:
            cfg = json.load(fh)
        default_espeak = PiperVoice.load.__defaults__  # (config_path, use_cuda, espeak_data_dir, ...)
        espeak_dir = next((d for d in default_espeak if hasattr(d, "joinpath")), None)
        return PiperVoice(
            config=PiperConfig.from_dict(cfg),
            session=onnxruntime.InferenceSession(model_path, sess_options=opts, providers=["CPUExecutionProvider"]),
            espeak_data_dir=espeak_dir,
            download_dir=os.path.dirname(model_path),
        )
    except Exception:
        logger.warning("[TTS] custom voice load failed, falling back to PiperVoice.load", exc_info=True)
        return PiperVoice.load(model_path)


def synthesize(text: str, voice: str = "female", speed: str = "normal") -> bytes:
    """Speak ``text`` and return WAV bytes. Raises HTTP 400/503 with a readable message."""
    text = clean_text(text)
    if voice not in VOICES:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Unknown voice")
    if speed not in SPEEDS:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Unknown speed")
    model = _model_path(voice)
    if model is None or not available():
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                            detail="Text-to-speech isn't installed on the server")
    from piper_tts import SynthesisConfig

    with _lock:
        t0 = time.perf_counter()
        try:
            v = _load_voice(model)
            buf = io.BytesIO()
            with wave.open(buf, "wb") as wf:
                v.synthesize_wav(text, wf, syn_config=SynthesisConfig(length_scale=SPEEDS[speed][1]))
            del v
        except HTTPException:
            raise
        except Exception:
            logger.exception("[TTS] generation failed voice=%s speed=%s", voice, speed)
            raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail="Could not generate speech")
    data = buf.getvalue()
    logger.info("[TTS] voice=%s speed=%s chars=%d bytes=%d ms=%.0f", voice, speed, len(text), len(data),
                (time.perf_counter() - t0) * 1000)
    return data
