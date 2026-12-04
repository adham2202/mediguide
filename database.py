"""
================================================================================
MediGuide - Phase 1: Cloud Database Module (database.py)
================================================================================
Purpose:
    Manages all communication between the Python application, the Caregiver Web
    Application, and the Cloud Database (Supabase PostgreSQL REST API).

    Includes an automatic Cloud-Mirror SQLite Engine (`mediguide_cloud.db`) so:
    1. When SUPABASE_URL and SUPABASE_KEY are set in `.env`, all operations sync
       directly with Supabase Cloud over HTTPS REST API AND cache locally.
    2. When offline or during local prototype evaluation without internet, the
       system seamlessly uses the local cloud-mirror database with the exact
       same tables (`medications` and `response_logs`).

Safety Compliance:
    - Only stores and retrieves caregiver-registered medication names & times.
    - `response_logs` only records interaction timing classifications:
        * "On-time response"
        * "Late response"
        * "No response recorded"
    - Never logs or assumes medication ingestion.
================================================================================
"""

import contextlib
import sqlite3
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional
import requests

import config


class CloudDatabaseManager:
    """
    Handles CRUD operations for `medications` and `response_logs` across
    Supabase Cloud REST API and the local SQLite mirror.
    """

    def __init__(
        self,
        supabase_url: Optional[str] = None,
        supabase_key: Optional[str] = None,
        local_db_path: Optional[Path] = None,
    ) -> None:
        self.supabase_url = (
            supabase_url if supabase_url is not None else config.SUPABASE_URL
        ).rstrip("/")
        self.supabase_key = (
            supabase_key if supabase_key is not None else config.SUPABASE_KEY
        )
        self.local_db_path = local_db_path or config.LOCAL_DB_PATH

        # Determine whether live Supabase Cloud credentials are configured
        self.cloud_enabled: bool = bool(
            self.supabase_url.startswith("https://")
            and len(self.supabase_key) > 20
        )
        self._cloud_backoff_until: float = 0.0

        # Initialize the local mirror database and seed initial medications
        self._init_local_mirror()

    def _cloud_ready(self) -> bool:
        """Returns True if Supabase is configured and not in offline backoff."""
        return self.cloud_enabled and (time.monotonic() >= self._cloud_backoff_until)

    # --------------------------------------------------------------------------
    # Internal Initialization & Helpers
    # --------------------------------------------------------------------------
    def _get_sqlite_conn(self) -> sqlite3.Connection:
        """Returns a SQLite connection configured to return dict-like rows."""
        conn = sqlite3.connect(str(self.local_db_path))
        conn.row_factory = sqlite3.Row
        return conn

    def _supabase_headers(self) -> Dict[str, str]:
        """Builds HTTP headers required by Supabase PostgREST API."""
        return {
            "apikey": self.supabase_key,
            "Authorization": f"Bearer {self.supabase_key}",
            "Content-Type": "application/json",
            "Prefer": "return=representation",
        }

    def _init_local_mirror(self) -> None:
        """Creates `medications` and `response_logs` tables if they don't exist."""
        with contextlib.closing(self._get_sqlite_conn()) as conn:
            cursor = conn.cursor()
            cursor.execute(
                """
                CREATE TABLE IF NOT EXISTS medications (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    name TEXT NOT NULL,
                    arabic_name TEXT NOT NULL,
                    scheduled_time TEXT NOT NULL,
                    notes TEXT DEFAULT '',
                    active INTEGER DEFAULT 1,
                    created_at TEXT NOT NULL
                )
                """
            )
            cursor.execute(
                """
                CREATE TABLE IF NOT EXISTS response_logs (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    medication_id INTEGER,
                    medication_name TEXT NOT NULL,
                    scheduled_time TEXT NOT NULL,
                    responded_at TEXT,
                    delay_minutes REAL,
                    classification TEXT NOT NULL,
                    ocr_confidence REAL DEFAULT 0.0,
                    created_at TEXT NOT NULL,
                    FOREIGN KEY (medication_id) REFERENCES medications(id) ON DELETE CASCADE
                )
                """
            )
            cursor.execute(
                """
                CREATE TABLE IF NOT EXISTS scan_telemetry (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    trigger_source TEXT NOT NULL,
                    start_time TEXT,
                    end_time TEXT,
                    capture_seconds REAL NOT NULL,
                    ocr_seconds REAL NOT NULL,
                    speech_seconds REAL NOT NULL,
                    button_to_voice_seconds REAL NOT NULL,
                    ocr_confidence REAL NOT NULL,
                    matched INTEGER NOT NULL,
                    matched_medication TEXT,
                    created_at TEXT NOT NULL
                )
                """
            )
            for col_def in ("start_time TEXT", "end_time TEXT"):
                try:
                    cursor.execute(f"ALTER TABLE scan_telemetry ADD COLUMN {col_def}")
                except sqlite3.OperationalError:
                    pass

            cursor.execute(
                """
                CREATE TABLE IF NOT EXISTS reminder_telemetry (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    medication_name TEXT NOT NULL,
                    scheduled_time TEXT NOT NULL,
                    scheduled_wall_time TEXT NOT NULL,
                    triggered_wall_time TEXT NOT NULL,
                    drift_seconds REAL NOT NULL,
                    drift_minutes REAL NOT NULL,
                    created_at TEXT NOT NULL
                )
                """
            )
            conn.commit()
            # No pre-seeded dummy data: database starts empty until caregiver/user sends data.

    # --------------------------------------------------------------------------
    # Caregiver & Python Operations: Medications
    # --------------------------------------------------------------------------
    def get_medications(self, active_only: bool = True) -> List[Dict[str, Any]]:
        """
        Fetches all registered medications from Supabase Cloud (if configured)
        or from the local cloud-mirror database.
        """
        if self._cloud_ready():
            try:
                url = f"{self.supabase_url}/rest/v1/medications?select=*&order=scheduled_time.asc"
                if active_only:
                    url += "&active=eq.true"
                resp = requests.get(url, headers=self._supabase_headers(), timeout=1.2)
                if resp.status_code == 200:
                    return resp.json()
            except requests.RequestException:
                # Back off for 60s if internet/Supabase is unreachable so scans stay <= 5s
                self._cloud_backoff_until = time.monotonic() + 60.0

        with contextlib.closing(self._get_sqlite_conn()) as conn:
            cursor = conn.cursor()
            if active_only:
                cursor.execute(
                    "SELECT * FROM medications WHERE active = 1 ORDER BY scheduled_time ASC"
                )
            else:
                cursor.execute(
                    "SELECT * FROM medications ORDER BY scheduled_time ASC"
                )
            rows = [dict(row) for row in cursor.fetchall()]
            for r in rows:
                r["active"] = bool(r["active"])
            return rows

    def add_medication(
        self,
        name: str,
        scheduled_time: str,
        arabic_name: Optional[str] = None,
        notes: str = "",
    ) -> Dict[str, Any]:
        """
        Registers a new medication entered by the caregiver.
        Validates time format (HH:MM) and saves to Cloud + Local Mirror.
        """
        clean_name = name.strip()
        if not clean_name:
            raise ValueError("Medication name cannot be empty.")

        clean_time = scheduled_time.strip()
        # Validate 24-hour HH:MM format
        try:
            datetime.strptime(clean_time, "%H:%M")
        except ValueError as exc:
            raise ValueError(
                f"Invalid scheduled_time '{clean_time}'. Expected HH:MM (24-hour format)."
            ) from exc

        clean_arabic = (arabic_name or "").strip() or clean_name
        now_iso = datetime.now(timezone.utc).isoformat()

        payload = {
            "name": clean_name,
            "arabic_name": clean_arabic,
            "scheduled_time": clean_time,
            "notes": notes.strip(),
            "active": True,
            "created_at": now_iso,
        }

        if self.cloud_enabled:
            try:
                url = f"{self.supabase_url}/rest/v1/medications"
                resp = requests.post(
                    url,
                    headers=self._supabase_headers(),
                    json=payload,
                    timeout=4.0,
                )
                if resp.status_code in (200, 201):
                    data = resp.json()
                    if isinstance(data, list) and data:
                        payload["id"] = data[0].get("id")
            except requests.RequestException:
                pass

        with contextlib.closing(self._get_sqlite_conn()) as conn:
            cursor = conn.cursor()
            cursor.execute(
                """
                INSERT INTO medications
                    (name, arabic_name, scheduled_time, notes, active, created_at)
                VALUES (?, ?, ?, ?, 1, ?)
                """,
                (
                    payload["name"],
                    payload["arabic_name"],
                    payload["scheduled_time"],
                    payload["notes"],
                    payload["created_at"],
                ),
            )
            conn.commit()
            payload["id"] = payload.get("id") or cursor.lastrowid

        return payload

    def update_medication(
        self,
        medication_id: int,
        name: str,
        scheduled_time: str,
        arabic_name: Optional[str] = None,
        notes: str = "",
    ) -> Optional[Dict[str, Any]]:
        """
        Updates an existing registered medication's name, Arabic name, scheduled time,
        and notes in Cloud + Local Mirror.
        """
        clean_name = name.strip()
        if not clean_name:
            raise ValueError("Medication name cannot be empty.")

        clean_time = scheduled_time.strip()
        try:
            datetime.strptime(clean_time, "%H:%M")
        except ValueError as exc:
            raise ValueError(
                f"Invalid scheduled_time '{clean_time}'. Expected HH:MM (24-hour format)."
            ) from exc

        clean_arabic = (arabic_name or "").strip() or clean_name
        clean_notes = (notes or "").strip()

        if self._cloud_ready():
            try:
                url = f"{self.supabase_url}/rest/v1/medications?id=eq.{medication_id}"
                requests.patch(
                    url,
                    headers=self._supabase_headers(),
                    json={
                        "name": clean_name,
                        "arabic_name": clean_arabic,
                        "scheduled_time": clean_time,
                        "notes": clean_notes,
                    },
                    timeout=1.2,
                )
            except requests.RequestException:
                self._cloud_backoff_until = time.monotonic() + 60.0

        with contextlib.closing(self._get_sqlite_conn()) as conn:
            cursor = conn.cursor()
            cursor.execute(
                """
                UPDATE medications
                SET name = ?, arabic_name = ?, scheduled_time = ?, notes = ?
                WHERE id = ?
                """,
                (clean_name, clean_arabic, clean_time, clean_notes, medication_id),
            )
            conn.commit()
            if cursor.rowcount == 0:
                return None
            cursor.execute("SELECT * FROM medications WHERE id = ?", (medication_id,))
            row = cursor.fetchone()
            if not row:
                return None
            result = dict(row)
            result["active"] = bool(result["active"])
            return result

    def delete_medication(self, medication_id: int) -> bool:
        """Deletes a medication by ID from Cloud and Local Mirror."""
        if self.cloud_enabled:
            try:
                url = f"{self.supabase_url}/rest/v1/medications?id=eq.{medication_id}"
                requests.delete(url, headers=self._supabase_headers(), timeout=4.0)
            except requests.RequestException:
                pass

        with contextlib.closing(self._get_sqlite_conn()) as conn:
            cursor = conn.cursor()
            cursor.execute("DELETE FROM medications WHERE id = ?", (medication_id,))
            conn.commit()
            return cursor.rowcount > 0

    # --------------------------------------------------------------------------
    # Response Classification Logging
    # --------------------------------------------------------------------------
    def log_response(
        self,
        medication_id: Optional[int],
        medication_name: str,
        scheduled_time: str,
        classification: str,
        delay_minutes: Optional[float] = None,
        responded_at: Optional[str] = None,
        ocr_confidence: float = 0.0,
    ) -> Dict[str, Any]:
        """
        Records a user interaction classification into `response_logs`.

        Allowed classifications (enforced by Safety Requirements):
            - "On-time response"
            - "Late response"
            - "No response recorded"
        """
        allowed = {
            config.CLASS_ON_TIME,
            config.CLASS_LATE,
            config.CLASS_NO_RESPONSE,
        }
        if classification not in allowed:
            raise ValueError(
                f"Invalid classification '{classification}'. Must be one of {allowed}."
            )

        now_iso = datetime.now(timezone.utc).isoformat()
        if classification != config.CLASS_NO_RESPONSE and responded_at is None:
            responded_at = now_iso

        record = {
            "medication_id": medication_id,
            "medication_name": medication_name,
            "scheduled_time": scheduled_time,
            "responded_at": responded_at,
            "delay_minutes": round(delay_minutes, 2) if delay_minutes is not None else None,
            "classification": classification,
            "ocr_confidence": round(ocr_confidence, 2),
            "created_at": now_iso,
        }

        if self._cloud_ready():
            try:
                url = f"{self.supabase_url}/rest/v1/response_logs"
                resp = requests.post(
                    url,
                    headers=self._supabase_headers(),
                    json=record,
                    timeout=1.2,
                )
                if resp.status_code in (200, 201):
                    data = resp.json()
                    if isinstance(data, list) and data:
                        record["id"] = data[0].get("id")
            except requests.RequestException:
                self._cloud_backoff_until = time.monotonic() + 60.0

        with contextlib.closing(self._get_sqlite_conn()) as conn:
            cursor = conn.cursor()
            cursor.execute(
                """
                INSERT INTO response_logs
                    (medication_id, medication_name, scheduled_time, responded_at,
                     delay_minutes, classification, ocr_confidence, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    record["medication_id"],
                    record["medication_name"],
                    record["scheduled_time"],
                    record["responded_at"],
                    record["delay_minutes"],
                    record["classification"],
                    record["ocr_confidence"],
                    record["created_at"],
                ),
            )
            conn.commit()
            record["id"] = record.get("id") or cursor.lastrowid

        return record

    def get_response_logs(self, limit: int = 50) -> List[Dict[str, Any]]:
        """Retrieves recent response classification logs for caregiver review."""
        if self._cloud_ready():
            try:
                url = (
                    f"{self.supabase_url}/rest/v1/response_logs"
                    f"?select=*&order=created_at.desc&limit={limit}"
                )
                resp = requests.get(url, headers=self._supabase_headers(), timeout=1.2)
                if resp.status_code == 200:
                    return resp.json()
            except requests.RequestException:
                self._cloud_backoff_until = time.monotonic() + 60.0

        with contextlib.closing(self._get_sqlite_conn()) as conn:
            cursor = conn.cursor()
            cursor.execute(
                "SELECT * FROM response_logs ORDER BY id DESC LIMIT ?", (limit,)
            )
            return [dict(row) for row in cursor.fetchall()]

    # --------------------------------------------------------------------------
    # Scan Latency & Telemetry Logging (Push Button -> Voice Released)
    # --------------------------------------------------------------------------
    def log_scan_telemetry(
        self,
        trigger_source: str,
        capture_seconds: float,
        ocr_seconds: float,
        speech_seconds: float,
        button_to_voice_seconds: float,
        ocr_confidence: float,
        matched: bool,
        matched_medication: Optional[str] = None,
        start_time: Optional[str] = None,
        end_time: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Records exact button-press-to-voice-released wall-clock times and latency."""
        now_local = datetime.now()
        now_iso = datetime.now(timezone.utc).isoformat()
        dur = round(float(button_to_voice_seconds), 3)
        end_str = end_time or now_local.strftime("%H:%M:%S")
        start_str = start_time or (now_local - timedelta(seconds=dur)).strftime("%H:%M:%S")

        record = {
            "trigger_source": trigger_source,
            "start_time": start_str,
            "end_time": end_str,
            "capture_seconds": round(float(capture_seconds), 3),
            "ocr_seconds": round(float(ocr_seconds), 3),
            "speech_seconds": round(float(speech_seconds), 3),
            "button_to_voice_seconds": dur,
            "ocr_confidence": round(float(ocr_confidence), 2),
            "matched": bool(matched),
            "matched_medication": matched_medication,
            "created_at": now_iso,
        }
        with contextlib.closing(self._get_sqlite_conn()) as conn:
            cursor = conn.cursor()
            cursor.execute(
                """
                INSERT INTO scan_telemetry
                    (trigger_source, start_time, end_time, capture_seconds, ocr_seconds,
                     speech_seconds, button_to_voice_seconds, ocr_confidence, matched,
                     matched_medication, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    record["trigger_source"],
                    record["start_time"],
                    record["end_time"],
                    record["capture_seconds"],
                    record["ocr_seconds"],
                    record["speech_seconds"],
                    record["button_to_voice_seconds"],
                    record["ocr_confidence"],
                    1 if record["matched"] else 0,
                    record["matched_medication"],
                    record["created_at"],
                ),
            )
            conn.commit()
            record["id"] = cursor.lastrowid
        return record

    def get_scan_telemetry(self, limit: int = 100) -> List[Dict[str, Any]]:
        """Retrieves recent pushbutton-to-voice telemetry records with Start/End HH:MM:SS."""
        with contextlib.closing(self._get_sqlite_conn()) as conn:
            cursor = conn.cursor()
            cursor.execute(
                "SELECT * FROM scan_telemetry ORDER BY id DESC LIMIT ?", (limit,)
            )
            rows = [dict(row) for row in cursor.fetchall()]
            for r in rows:
                r["matched"] = bool(r["matched"])
                if not r.get("start_time") or not r.get("end_time"):
                    try:
                        end_dt = datetime.fromisoformat(r["created_at"]).astimezone()
                        start_dt = end_dt - timedelta(seconds=float(r["button_to_voice_seconds"]))
                        r["start_time"] = start_dt.strftime("%H:%M:%S")
                        r["end_time"] = end_dt.strftime("%H:%M:%S")
                    except Exception:
                        r["start_time"] = "--:--:--"
                        r["end_time"] = "--:--:--"
                r["time_window"] = f"Start: {r['start_time']} to {r['end_time']}"
            return rows

    def clear_scan_telemetry(self) -> int:
        """Clears stored scan telemetry rows so a fresh timing trial can begin cleanly."""
        with contextlib.closing(self._get_sqlite_conn()) as conn:
            cursor = conn.cursor()
            cursor.execute("DELETE FROM scan_telemetry")
            conn.commit()
            return cursor.rowcount

    def log_reminder_telemetry(
        self,
        medication_name: str,
        scheduled_time: str,
        scheduled_wall_time: str,
        triggered_wall_time: str,
        drift_seconds: float,
        drift_minutes: float,
    ) -> Dict[str, Any]:
        """Records exact scheduled vs triggered wall-clock times for Reminder Drift."""
        now_iso = datetime.now(timezone.utc).isoformat()
        rec = {
            "medication_name": medication_name,
            "scheduled_time": scheduled_time,
            "scheduled_wall_time": scheduled_wall_time,
            "triggered_wall_time": triggered_wall_time,
            "drift_seconds": round(float(drift_seconds), 2),
            "drift_minutes": round(float(drift_minutes), 3),
            "created_at": now_iso,
        }
        with contextlib.closing(self._get_sqlite_conn()) as conn:
            cursor = conn.cursor()
            cursor.execute(
                """
                INSERT INTO reminder_telemetry
                    (medication_name, scheduled_time, scheduled_wall_time,
                     triggered_wall_time, drift_seconds, drift_minutes, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    rec["medication_name"],
                    rec["scheduled_time"],
                    rec["scheduled_wall_time"],
                    rec["triggered_wall_time"],
                    rec["drift_seconds"],
                    rec["drift_minutes"],
                    rec["created_at"],
                ),
            )
            conn.commit()
            rec["id"] = cursor.lastrowid
        return rec

    def get_reminder_telemetry(self, limit: int = 50) -> List[Dict[str, Any]]:
        """Retrieves measured scheduled reminder drift records."""
        with contextlib.closing(self._get_sqlite_conn()) as conn:
            cursor = conn.cursor()
            cursor.execute(
                "SELECT * FROM reminder_telemetry ORDER BY id DESC LIMIT ?", (limit,)
            )
            return [dict(row) for row in cursor.fetchall()]


if __name__ == "__main__":
    db = CloudDatabaseManager()
    mode = "Supabase Cloud REST API" if db.cloud_enabled else "Local Cloud-Mirror SQLite"
    print(f"[MediGuide DB] Initialized in mode: {mode}")
    meds = db.get_medications()
    print(f"[MediGuide DB] Loaded {len(meds)} registered medications:")
    for m in meds:
        print(f"  - ID {m['id']}: {m['name']} ({m['arabic_name']}) @ {m['scheduled_time']}")
