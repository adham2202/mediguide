"""
================================================================================
MediGuide - Phase 1: Configuration Module (config.py)
================================================================================
Purpose:
    Centralizes all system parameters, measurable design thresholds, hardware
    settings, and safety constraints so every module in MediGuide reads from
    a single source of truth.

Measurable Design Requirements Enforced Here:
    1. OCR_MATCH_THRESHOLD = 80.0%  (Target recognition accuracy >= 80%)
    2. MAX_AUDIO_RESPONSE_SECONDS = 5.0s (Audio response <= 5 seconds)
    3. REMINDER_TOLERANCE_MINUTES = 1.0 min (Reminder accuracy within +-1 min)
================================================================================
"""

import os
import tempfile
from pathlib import Path
from dotenv import load_dotenv

# Base directory of the MediGuide project
BASE_DIR: Path = Path(__file__).resolve().parent

# Load environment variables from .env file
load_dotenv(BASE_DIR / ".env")

# ------------------------------------------------------------------------------
# 1. Cloud Database Settings (Supabase REST API + Local Cloud-Mirror Fallback)
# ------------------------------------------------------------------------------
SUPABASE_URL: str = os.getenv("SUPABASE_URL", "").strip()
SUPABASE_KEY: str = os.getenv("SUPABASE_KEY", "").strip()

# Local SQLite database path that mirrors the Supabase schema for instant local
# testing and offline fault-tolerance.
LOCAL_DB_PATH: Path = BASE_DIR / "mediguide_cloud.db"

# SQL schema file for Supabase setup
SUPABASE_SCHEMA_PATH: Path = BASE_DIR / "supabase_schema.sql"

# ------------------------------------------------------------------------------
# 2. Raspberry Pi Pico W & Push Button Serial Settings
# ------------------------------------------------------------------------------
PICO_SERIAL_PORT: str = os.getenv("PICO_SERIAL_PORT", "AUTO").strip()
PICO_BAUD_RATE: int = int(os.getenv("PICO_BAUD_RATE", "115200"))
BUTTON_TRIGGER_TOKEN: str = "BUTTON_PRESSED"

# ------------------------------------------------------------------------------
# 3. Camera & OCR Settings
# ------------------------------------------------------------------------------
CAMERA_INDEX: int = int(os.getenv("CAMERA_INDEX", "0"))


def _writable_dir(preferred: Path, fallback_name: str) -> Path:
    try:
        preferred.mkdir(exist_ok=True)
        return preferred
    except OSError:
        fb = Path(tempfile.gettempdir()) / fallback_name
        fb.mkdir(exist_ok=True)
        return fb


CAPTURES_DIR: Path = _writable_dir(BASE_DIR / "captures", "mediguide_captures")

# Measurable Requirement: Minimum 80% similarity score required to verify a match
OCR_MATCH_THRESHOLD: float = float(os.getenv("OCR_MATCH_THRESHOLD", "80.0"))

# ------------------------------------------------------------------------------
# 4. Scheduling & AI Response Classification Settings
# ------------------------------------------------------------------------------
# Measurable Requirement: Reminder triggers within +-1 minute of scheduled time
REMINDER_TOLERANCE_MINUTES: float = float(
    os.getenv("REMINDER_TOLERANCE_MINUTES", "1.0")
)

# Window (in minutes) after a scheduled time during which a button press is
# classified as "On-time response"
ON_TIME_WINDOW_MINUTES: float = float(
    os.getenv("ON_TIME_WINDOW_MINUTES", "15.0")
)

# Window (in minutes) after a scheduled time during which a delayed interaction
# is classified as "Late response" (after this window -> "No response recorded")
LATE_WINDOW_MINUTES: float = float(
    os.getenv("LATE_WINDOW_MINUTES", "120.0")
)

# Exact classification labels required by project specification
CLASS_ON_TIME: str = "On-time response"
CLASS_LATE: str = "Late response"
CLASS_NO_RESPONSE: str = "No response recorded"

# ------------------------------------------------------------------------------
# 5. Arabic Voice Output Settings (Speech Engine & I2S / Speaker Output)
# ------------------------------------------------------------------------------
AUDIO_CACHE_DIR: Path = _writable_dir(BASE_DIR / "audio_cache", "mediguide_audio_cache")

ARABIC_TTS_VOICE: str = os.getenv("ARABIC_TTS_VOICE", "ar-EG-SalmaNeural")
MAX_AUDIO_RESPONSE_SECONDS: float = 5.0

# Speaker Output Routing:
# When True, voice announcements and scheduled medication reminders stream to the
# Raspberry Pi Pico W MAX98357A I2S speaker (with automatic Laptop Speaker fallback if unplugged).
PLAY_VOICE_ON_PICO_SPEAKER_ONLY: bool = True

# Stores which voice languages the caregiver selected (and in which order).
# Shared by web_server.py and main.py so both speak the same languages.
VOICE_SETTINGS_PATH: Path = BASE_DIR / "voice_settings.json"

# ------------------------------------------------------------------------------
# 6. Strict Safety Rules (Hardcoded Guardrails)
# ------------------------------------------------------------------------------
SAFETY_RULES = {
    "NEVER_PROVIDE_MEDICAL_ADVICE": True,
    "NEVER_RECOMMEND_DOSAGE_CHANGES": True,
    "ONLY_REPORT_CAREGIVER_REGISTERED_INFO": True,
    "NEVER_ASSUME_MEDICATION_INGESTION": True,
    "REQUIRE_RETRY_ON_UNCERTAIN_OCR": True,
}
