"""Where an install keeps its data, and its settings."""
import json
import os
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]  # the plugin checkout
HOME = Path(os.environ.get("MIDWAY_HOME", Path.home() / ".midway"))
ORG = Path(os.environ.get("MIDWAY_ORG", HOME / "org"))  # the install's checkout of the organisation's repository (org.py)

DEFAULTS = {
    "voice": {"provider": "elevenlabs", "voice_id": "21m00Tcm4TlvDq8ikWAM",
              "stt_model": "scribe_v1", "tts_model": "eleven_flash_v2_5", "speak_questions": True},
    "jobs": {"run": "local"},  # local (this machine), cloud, or off
    "setup_port": 4747,
}


def settings() -> dict:
    path = HOME / "settings.json"
    saved = json.loads(path.read_text()) if path.exists() else {}
    return {**DEFAULTS, **saved}


def save_settings(changes: dict) -> dict:
    HOME.mkdir(parents=True, exist_ok=True)
    current = settings()
    for key, value in changes.items():
        current[key] = {**current[key], **value} if isinstance(current.get(key), dict) else value
    (HOME / "settings.json").write_text(json.dumps(current, indent=2) + "\n")
    return current
