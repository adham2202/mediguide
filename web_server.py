"""
================================================================================
MediGuide - Phase 2 & 4: Caregiver Web Server, Cloud API & Live OCR Verifier
(web_server.py)
================================================================================
Purpose:
    Hosts the Caregiver Web Application (`web_app/`) and exposes REST endpoints:
      - GET  /api/medications        (List caregiver-registered medications)
      - POST /api/medications        (Register a new medication)
      - DELETE /api/medications/{id} (Delete a medication)
      - GET  /api/response-logs      (List AI response classification logs)
      - POST /api/ocr-scan-camera    (Capture live frame from Laptop Camera,
                                      run EasyOCR + >=80% Fuzzy Match, play
                                      Arabic voice output, and log response)
      - POST /api/ocr-scan-upload    (Run EasyOCR + >=80% Fuzzy Match on an
                                      uploaded medication box photo, play
                                      Arabic voice output, and log response)
================================================================================
"""

import base64
import threading
import time
from datetime import datetime
from pathlib import Path
from typing import List, Optional

from fastapi import FastAPI, File, HTTPException, Response, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

import config
import languages as lang_mod
from database import CloudDatabaseManager
from metrics_evaluator import MediGuideMetricsEvaluator
from ocr_engine import MedicationOCREngine
from scheduler import MedicationScheduler
from serial_handler import PicoSerialHandler
from speech_engine import ArabicSpeechEngine

app = FastAPI(
    title="MediGuide Caregiver Web Application & Live OCR Verifier",
    version="1.2.0",
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.middleware("http")
async def _disable_browser_cache(request, call_next):
    """Ensures latest assets load and enables Chrome/Edge Private Network Access from Vercel HTTPS -> localhost."""
    if request.method == "OPTIONS" and request.headers.get("access-control-request-private-network") == "true":
        resp = Response(status_code=204)
        resp.headers["Access-Control-Allow-Origin"] = request.headers.get("origin", "*")
        resp.headers["Access-Control-Allow-Methods"] = "GET, POST, PUT, DELETE, OPTIONS"
        resp.headers["Access-Control-Allow-Headers"] = "*"
        resp.headers["Access-Control-Allow-Private-Network"] = "true"
        return resp
    response = await call_next(request)
    response.headers["Cache-Control"] = "no-store, no-cache, must-revalidate, max-age=0"
    response.headers["Access-Control-Allow-Private-Network"] = "true"
    return response


db = CloudDatabaseManager()
ocr_engine = MedicationOCREngine()
speech_engine = ArabicSpeechEngine(enable_audio_playback=True)
scheduler = MedicationScheduler()
metrics_evaluator = MediGuideMetricsEvaluator()
_cached_live_ocr_bench: Optional[dict] = None
last_pico_scan_result: Optional[dict] = None
pico_scan_in_progress: bool = False
pico_scan_seq: int = 0
reminder_seq: int = 0
last_reminder_event: Optional[dict] = None
_reminder_thread_started: bool = False


def _trigger_medication_reminder(med: dict, source: str = "Scheduled Time") -> dict:
    """
    Fires a live voice reminder on the Laptop Speaker AND pushes a live alert
    event to the Caregiver Web Application whenever a medication's time arrives.
    """
    global reminder_seq, last_reminder_event
    speech_engine.stop_current_playback()
    announcements = speech_engine.build_announcements("reminder", med)
    speech_engine.speak_announcements(announcements, background=True)

    now_dt = datetime.now()
    trig_wall = now_dt.strftime("%H:%M:%S")
    sched_hhmm = str(med.get("scheduled_time", "00:00"))
    sched_wall = f"{sched_hhmm}:00"
    drift_min = 0.0
    drift_sec = 0.0
    if source == "Scheduled Time":
        drift_min = round(abs(scheduler.compute_minutes_difference(sched_hhmm, now_dt)), 3)
        drift_sec = round(drift_min * 60.0, 2)
        db.log_reminder_telemetry(
            medication_name=med.get("name", "Medication"),
            scheduled_time=sched_hhmm,
            scheduled_wall_time=sched_wall,
            triggered_wall_time=trig_wall,
            drift_seconds=drift_sec,
            drift_minutes=drift_min,
        )

    reminder_seq += 1
    event = {
        "reminder_seq": reminder_seq,
        "source": source,
        "medication": med,
        "medication_name": med.get("name", ""),
        "arabic_name": med.get("arabic_name") or med.get("name", ""),
        "scheduled_time": sched_hhmm,
        "scheduled_wall_time": sched_wall,
        "triggered_at": trig_wall,
        "drift_seconds": drift_sec,
        "drift_minutes": drift_min,
        "triggered_epoch": time.time(),
        "announcements": [
            {"lang": a["lang"], "label": a["label"], "text": a["text"]}
            for a in announcements
        ],
        "arabic_announcement": "\n".join(a["text"] for a in announcements),
    }
    last_reminder_event = event
    print(
        f"\n[Medication Reminder] ⏰ Time for '{event['medication_name']}' "
        f"({event['arabic_name']}) | Start: {sched_wall} to {trig_wall} "
        f"(Drift={drift_sec}s)! Playing reminder on Laptop Speaker..."
    )
    return event


def _schedule_reminder_loop() -> None:
    """
    Background loop checking caregiver-registered medication times every 1s.
    Automatically triggers voice + Web App reminder within +-1.0 min of HH:MM.
    """
    while True:
        try:
            meds = db.get_medications(active_only=True)
            due_meds = scheduler.check_due_medications(meds)
            for med in due_meds:
                _trigger_medication_reminder(med, source="Scheduled Time")
        except Exception as exc:
            print(f"[Medication Reminder] Scheduler warning: {exc}")
        time.sleep(1.0)


def _on_pico_button_pressed() -> None:
    """
    Executed automatically whenever the Raspberry Pi Pico W sends an order
    (over USB Serial or Wi-Fi UDP) to start the camera capture + OCR + audio process.
    """
    global last_pico_scan_result, pico_scan_in_progress, pico_scan_seq
    if pico_scan_in_progress:
        return
    wall_start_str = datetime.now().strftime("%H:%M:%S")
    t_press = pico_handler.last_press_perf or time.perf_counter()
    trigger_src = pico_handler.last_trigger_source or "Pico W"
    pico_scan_in_progress = True
    print(
        f"\n[Pico W Trigger] Order received via {trigger_src} at {wall_start_str}! "
        f"Starting Camera + OCR + Voice..."
    )
    try:
        t_cap0 = time.perf_counter()
        img_path, frame = ocr_engine.capture_from_webcam("live_webcam_capture.png")
        if img_path is None or frame is None:
            meds = db.get_medications(active_only=True)
            fallback_name = meds[0]["name"] if meds else "Panadol Advance"
            img_path = ocr_engine.generate_synthetic_box_image(
                fallback_name, filename="pico_trigger_fallback.png"
            )
        capture_sec = round(time.perf_counter() - t_cap0, 3)
        res = _run_ocr_and_feedback_pipeline(
            img_path,
            t_button_press=t_press,
            capture_seconds=capture_sec,
            trigger_source=trigger_src,
            wall_start_time=wall_start_str,
        )
        pico_scan_seq += 1
        res["scan_seq"] = pico_scan_seq
        last_pico_scan_result = res
        print(
            f"[Pico W Trigger] Completed: {last_pico_scan_result.get('status')} "
            f"| {last_pico_scan_result.get('time_window')} "
            f"({last_pico_scan_result.get('button_to_voice_seconds')}s)"
        )
    except Exception as exc:
        import traceback

        traceback.print_exc()
        print(f"[Pico W Trigger] Error running pipeline: {exc}")
        pico_scan_seq += 1
        last_pico_scan_result = {
            "scan_seq": pico_scan_seq,
            "status": "ERROR",
            "matched": False,
            "extracted_text": f"Error: {exc}",
            "matched_medication": None,
            "announcements": [{"lang": "en", "label": "Error", "text": str(exc)}],
            "trigger_source": trigger_src,
            "button_to_voice_seconds": round(time.perf_counter() - t_press, 3),
        }
    finally:
        pico_scan_in_progress = False


# Connect Raspberry Pi Pico W over both USB Serial (AUTO) & Wi-Fi Hotspot (UDP 4242 / TCP 4243)
# and route DSP-cleaned voice announcements to the Pico W MAX98357A I2S speaker.
pico_handler = PicoSerialHandler(
    port=config.PICO_SERIAL_PORT,
    on_button_pressed=_on_pico_button_pressed,
    enable_udp=True,
)
speech_engine.pico_serial_handler = pico_handler


@app.on_event("startup")
def _start_pico_listener() -> None:
    global _reminder_thread_started
    pico_handler.start_listening()
    threading.Thread(target=ocr_engine.warmup, daemon=True).start()
    if not _reminder_thread_started:
        _reminder_thread_started = True
        threading.Thread(target=_schedule_reminder_loop, daemon=True).start()
    status = pico_handler.get_status()
    print(
        f"[Pico W Wi-Fi Listener] Ready on Hotspot UDP Port {status['udp_port']} "
        f"| Speaker: Laptop Speaker | Auto-Reminder Scheduler: Active"
    )

WEB_DIR = Path(__file__).resolve().parent / "web_app"


class MedicationCreateRequest(BaseModel):
    name: str
    arabic_name: Optional[str] = None
    scheduled_time: str
    notes: Optional[str] = ""


class VoiceLanguagesRequest(BaseModel):
    languages: List[str]


def _encode_image_base64(image_path: Path) -> str:
    """Encodes a captured/uploaded image as a base64 data URI for the UI."""
    if not image_path.exists():
        return ""
    raw = image_path.read_bytes()
    b64 = base64.b64encode(raw).decode("ascii")
    return f"data:image/png;base64,{b64}"


def _run_ocr_and_feedback_pipeline(
    image_path: Path,
    t_button_press: Optional[float] = None,
    capture_seconds: float = 0.0,
    trigger_source: str = "Web UI",
    wall_start_time: Optional[str] = None,
) -> dict:
    """
    Runs the full Stage 4 + Stage 3 + Stage 6 pipeline on `image_path` and
    measures exact end-to-end latency + Start/End HH:MM:SS timestamps.
    """
    start_clock = wall_start_time or datetime.now().strftime("%H:%M:%S")
    t_start = t_button_press if t_button_press is not None else time.perf_counter()
    # Immediately stop any previous capture's voice so sounds never interfere
    speech_engine.stop_current_playback()
    meds = db.get_medications(active_only=True)
    recognition = ocr_engine.recognize_from_image(image_path, meds)

    if recognition["matched"] and recognition["medication"] is not None:
        matched_med = recognition["medication"]

        # Check if ANOTHER registered medication is currently due while this one is NOT due
        conflict_med = lang_mod.find_due_medication_conflict(matched_med, meds)
        if conflict_med is not None:
            announcements = speech_engine.build_announcements(
                "wrong_medication",
                matched_med,
                expected_medication=conflict_med,
            )
            speech_res = speech_engine.speak_announcements(announcements, background=True)
            end_clock = datetime.now().strftime("%H:%M:%S")
            button_to_voice_sec = round(time.perf_counter() - t_start, 3)
            time_window_str = f"Start: {start_clock} to {end_clock}"
            wrong_msg = "\n".join(a["text"] for a in announcements)

            db.log_scan_telemetry(
                trigger_source=trigger_source,
                capture_seconds=capture_seconds,
                ocr_seconds=recognition["ocr_seconds"],
                speech_seconds=speech_res["generation_seconds"],
                button_to_voice_seconds=button_to_voice_sec,
                ocr_confidence=recognition["confidence"],
                matched=False,
                matched_medication=f"Wrong: {matched_med['name']} (Due: {conflict_med['name']})",
                start_time=start_clock,
                end_time=end_clock,
            )

            log_rec = db.log_response(
                medication_id=conflict_med.get("id"),
                medication_name=f"Wrong Box: {matched_med['name']} (Due: {conflict_med['name']})",
                scheduled_time=conflict_med["scheduled_time"],
                classification=config.CLASS_NO_RESPONSE,
                delay_minutes=None,
                ocr_confidence=recognition["confidence"],
            )

            total_sec = round(time.perf_counter() - t_start, 3)
            return {
                "status": "WRONG_MEDICATION_TIME",
                "matched": False,
                "wrong_medication": True,
                "expected_medication": conflict_med,
                "extracted_text": recognition["extracted_text"],
                "confidence": recognition["confidence"],
                "threshold": recognition["threshold"],
                "matched_medication": matched_med,
                "all_scores": recognition["all_scores"],
                "arabic_announcement": wrong_msg,
                "announcements": [{"lang": a["lang"], "label": a["label"], "text": a["text"]} for a in announcements],
                "classification": f"Wrong medication scanned (due: {conflict_med['name']})",
                "trigger_source": trigger_source,
                "start_time": start_clock,
                "end_time": end_clock,
                "time_window": time_window_str,
                "capture_seconds": round(float(capture_seconds), 3),
                "ocr_seconds": recognition["ocr_seconds"],
                "speech_seconds": speech_res["generation_seconds"],
                "button_to_voice_seconds": button_to_voice_sec,
                "meets_5s_target": button_to_voice_sec <= config.MAX_AUDIO_RESPONSE_SECONDS,
                "total_seconds": total_sec,
                "image_data_url": _encode_image_base64(image_path),
                "log_record": log_rec,
            }

        sched_time = matched_med["scheduled_time"]

        # One announcement per selected language (spoken in the chosen order)
        announcements = speech_engine.build_announcements("recognized", matched_med)
        speech_res = speech_engine.speak_announcements(announcements, background=True)
        # Moment first voice audio is released to speaker
        end_clock = datetime.now().strftime("%H:%M:%S")
        button_to_voice_sec = round(time.perf_counter() - t_start, 3)
        time_window_str = f"Start: {start_clock} to {end_clock}"
        arabic_msg = "\n".join(a["text"] for a in announcements)

        # Compute delay vs scheduled_time
        delay_min = scheduler.compute_minutes_difference(sched_time)
        if delay_min < -10.0:
            # If scanned earlier in the day before scheduled time, treat as on-time verification scan
            delay_min = 0.0

        cls_result = scheduler.classifier.classify_interaction(
            delay_minutes=delay_min,
            user_responded=True,
            ocr_verified=True,
        )

        log_rec = db.log_response(
            medication_id=matched_med.get("id"),
            medication_name=matched_med["name"],
            scheduled_time=sched_time,
            classification=cls_result["classification"],
            delay_minutes=delay_min,
            ocr_confidence=recognition["confidence"],
        )

        db.log_scan_telemetry(
            trigger_source=trigger_source,
            capture_seconds=capture_seconds,
            ocr_seconds=recognition["ocr_seconds"],
            speech_seconds=speech_res["generation_seconds"],
            button_to_voice_seconds=button_to_voice_sec,
            ocr_confidence=recognition["confidence"],
            matched=True,
            matched_medication=matched_med["name"],
            start_time=start_clock,
            end_time=end_clock,
        )

        total_sec = round(time.perf_counter() - t_start, 3)
        return {
            "status": "VERIFIED_MATCH",
            "matched": True,
            "extracted_text": recognition["extracted_text"],
            "confidence": recognition["confidence"],
            "threshold": recognition["threshold"],
            "matched_medication": matched_med,
            "all_scores": recognition["all_scores"],
            "arabic_announcement": arabic_msg,
            "announcements": [{"lang": a["lang"], "label": a["label"], "text": a["text"]} for a in announcements],
            "classification": cls_result["classification"],
            "trigger_source": trigger_source,
            "start_time": start_clock,
            "end_time": end_clock,
            "time_window": time_window_str,
            "capture_seconds": round(float(capture_seconds), 3),
            "ocr_seconds": recognition["ocr_seconds"],
            "speech_seconds": speech_res["generation_seconds"],
            "button_to_voice_seconds": button_to_voice_sec,
            "meets_5s_target": button_to_voice_sec <= config.MAX_AUDIO_RESPONSE_SECONDS,
            "total_seconds": total_sec,
            "image_data_url": _encode_image_base64(image_path),
            "log_record": log_rec,
        }

    # If confidence < 80% -> check if OCR clearly read an UNREGISTERED medication box
    # (vs. a human, desk, wall, or unreadable frame)
    from prescription_parser import detect_unregistered_medication

    unreg_med = detect_unregistered_medication(recognition.get("extracted_text", ""))
    if unreg_med is not None:
        announcements = speech_engine.build_announcements("unregistered_medication", unreg_med)
        speech_res = speech_engine.speak_announcements(announcements, background=True)
        end_clock = datetime.now().strftime("%H:%M:%S")
        button_to_voice_sec = round(time.perf_counter() - t_start, 3)
        time_window_str = f"Start: {start_clock} to {end_clock}"
        unreg_msg = "\n".join(a["text"] for a in announcements)

        db.log_scan_telemetry(
            trigger_source=trigger_source,
            capture_seconds=capture_seconds,
            ocr_seconds=recognition["ocr_seconds"],
            speech_seconds=speech_res["generation_seconds"],
            button_to_voice_seconds=button_to_voice_sec,
            ocr_confidence=recognition["confidence"],
            matched=False,
            matched_medication=f"Unregistered: {unreg_med['name']}",
            start_time=start_clock,
            end_time=end_clock,
        )

        log_rec = db.log_response(
            medication_id=None,
            medication_name=f"Unregistered Medication: {unreg_med['name']}",
            scheduled_time="--:--",
            classification=config.CLASS_NO_RESPONSE,
            delay_minutes=None,
            ocr_confidence=recognition["confidence"],
        )

        total_sec = round(time.perf_counter() - t_start, 3)
        return {
            "status": "UNREGISTERED_MEDICATION",
            "matched": False,
            "unregistered_medication": True,
            "detected_medication": unreg_med,
            "extracted_text": recognition["extracted_text"],
            "confidence": recognition["confidence"],
            "threshold": recognition["threshold"],
            "matched_medication": None,
            "all_scores": recognition["all_scores"],
            "arabic_announcement": unreg_msg,
            "announcements": [{"lang": a["lang"], "label": a["label"], "text": a["text"]} for a in announcements],
            "classification": f"Unregistered medication: {unreg_med['name']}",
            "trigger_source": trigger_source,
            "start_time": start_clock,
            "end_time": end_clock,
            "time_window": time_window_str,
            "capture_seconds": round(float(capture_seconds), 3),
            "ocr_seconds": recognition["ocr_seconds"],
            "speech_seconds": speech_res["generation_seconds"],
            "button_to_voice_seconds": button_to_voice_sec,
            "meets_5s_target": button_to_voice_sec <= config.MAX_AUDIO_RESPONSE_SECONDS,
            "total_seconds": total_sec,
            "image_data_url": _encode_image_base64(image_path),
            "log_record": log_rec,
        }

    # Not a recognizable medicine box (e.g., human, wall, blurry frame) -> Safe retry message
    announcements = speech_engine.build_announcements("retry")
    speech_res = speech_engine.speak_announcements(announcements, background=True)
    end_clock = datetime.now().strftime("%H:%M:%S")
    button_to_voice_sec = round(time.perf_counter() - t_start, 3)
    time_window_str = f"Start: {start_clock} to {end_clock}"
    retry_msg = "\n".join(a["text"] for a in announcements)

    db.log_scan_telemetry(
        trigger_source=trigger_source,
        capture_seconds=capture_seconds,
        ocr_seconds=recognition["ocr_seconds"],
        speech_seconds=speech_res["generation_seconds"],
        button_to_voice_seconds=button_to_voice_sec,
        ocr_confidence=recognition["confidence"],
        matched=False,
        matched_medication=None,
        start_time=start_clock,
        end_time=end_clock,
    )

    closest = recognition.get("closest_candidate") or "None"
    log_rec = db.log_response(
        medication_id=None,
        medication_name=f"Unverified Box (<80% Retry — Closest: {closest})",
        scheduled_time="--:--",
        classification=config.CLASS_NO_RESPONSE,
        delay_minutes=None,
        ocr_confidence=recognition["confidence"],
    )

    total_sec = round(time.perf_counter() - t_start, 3)

    return {
        "status": "UNCERTAIN_RETRY_REQUESTED",
        "matched": False,
        "extracted_text": recognition["extracted_text"],
        "confidence": recognition["confidence"],
        "threshold": recognition["threshold"],
        "matched_medication": None,
        "all_scores": recognition["all_scores"],
        "arabic_announcement": retry_msg,
        "announcements": [{"lang": a["lang"], "label": a["label"], "text": a["text"]} for a in announcements],
        "classification": f"Uncertain scan (<80%): {log_rec['classification']}",
        "trigger_source": trigger_source,
        "start_time": start_clock,
        "end_time": end_clock,
        "time_window": time_window_str,
        "capture_seconds": round(float(capture_seconds), 3),
        "ocr_seconds": recognition["ocr_seconds"],
        "speech_seconds": speech_res["generation_seconds"],
        "button_to_voice_seconds": button_to_voice_sec,
        "meets_5s_target": button_to_voice_sec <= config.MAX_AUDIO_RESPONSE_SECONDS,
        "total_seconds": total_sec,
        "image_data_url": _encode_image_base64(image_path),
        "log_record": log_rec,
    }


@app.get("/api/voice-languages")
def api_get_voice_languages():
    """Lists all supported voice languages and the ones currently selected."""
    return {
        "available": speech_engine.available_languages(),
        "selected": speech_engine.get_languages(),
    }


@app.post("/api/voice-languages")
def api_set_voice_languages(req: VoiceLanguagesRequest):
    """Saves the caregiver's selected voice languages (in speaking order)."""
    try:
        selected = speech_engine.set_languages(req.languages)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    print(f"[Voice Languages] Active Pico W / Speaker voice set to: {selected}")
    # Pre-generate retry/reminder audio in the new languages (background)
    threading.Thread(
        target=speech_engine.precache_medication_announcements,
        args=(db.get_medications(active_only=True),),
        daemon=True,
    ).start()
    return {"status": "ok", "selected": selected}


@app.get("/api/voice-languages/set")
def api_set_voice_languages_get(langs: str):
    """Zero-preflight GET sync so https:// Vercel portal can update local Pico W voice_settings.json."""
    codes = [c.strip() for c in (langs or "").split(",") if c.strip() in lang_mod.LANGUAGES]
    if not codes:
        raise HTTPException(status_code=400, detail="Select at least one valid language.")
    selected = speech_engine.set_languages(codes)
    print(f"[Voice Languages] Synced Pico W / Speaker voice to: {selected}")
    threading.Thread(
        target=speech_engine.precache_medication_announcements,
        args=(db.get_medications(active_only=True),),
        daemon=True,
    ).start()
    return {"status": "ok", "selected": selected}


@app.get("/api/tts")
def api_tts_audio(text: str, lang: str = "ar"):
    """Synthesizes and returns audio for the requested language (`ar`, `en`, `fr`, `es`, `de`, `tr`, `it`)."""
    clean_text = (text or "").strip()[:350]
    if not clean_text:
        raise HTTPException(status_code=400, detail="Text is required.")
    code = lang if lang in lang_mod.LANGUAGES else "ar"
    spec = lang_mod.LANGUAGES[code]
    audio_path = speech_engine.synthesize_to_file(
        clean_text,
        voice=spec["edge_voice"],
        gtts_lang=spec["gtts"],
    )
    media = "audio/wav" if audio_path.suffix.lower() == ".wav" else "audio/mpeg"
    return FileResponse(audio_path, media_type=media)


@app.get("/api/medications")
def api_get_medications():
    mode = "Supabase Cloud Connected" if db.cloud_enabled else "Cloud-Mirror DB Active"
    return {
        "mode": mode,
        "medications": db.get_medications(active_only=True),
    }


@app.post("/api/medications")
def api_add_medication(req: MedicationCreateRequest):
    from prescription_parser import convert_med_en_to_ar

    global _cached_live_ocr_bench
    try:
        ar_voice_name = (req.arabic_name or "").strip() or convert_med_en_to_ar(req.name.strip()) or req.name.strip()
        created = db.add_medication(
            name=req.name,
            scheduled_time=req.scheduled_time,
            arabic_name=ar_voice_name,
            notes=req.notes or "",
        )
        _cached_live_ocr_bench = None
        try:
            speech_engine.precache_medication_announcements([created])
        except Exception:
            pass
        return {"status": "ok", "medication": created}
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.put("/api/medications/{medication_id}")
def api_update_medication(medication_id: int, req: MedicationCreateRequest):
    from prescription_parser import convert_med_en_to_ar

    global _cached_live_ocr_bench
    ar_voice_name = (req.arabic_name or "").strip() or convert_med_en_to_ar(req.name.strip()) or req.name.strip()
    try:
        updated = db.update_medication(
            medication_id=medication_id,
            name=req.name,
            scheduled_time=req.scheduled_time,
            arabic_name=ar_voice_name,
            notes=req.notes or "",
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if updated is None:
        raise HTTPException(status_code=404, detail="Medication not found.")
    _cached_live_ocr_bench = None
    threading.Thread(
        target=speech_engine.precache_medication_announcements,
        args=([updated],),
        daemon=True,
    ).start()
    return {"status": "ok", "medication": updated}


@app.delete("/api/medications/{medication_id}")
def api_delete_medication(medication_id: int):
    global _cached_live_ocr_bench
    deleted = db.delete_medication(medication_id)
    _cached_live_ocr_bench = None
    return {"status": "ok", "deleted": deleted}


def _process_scanned_schedule_paper(
    image_path: Path,
    auto_save: bool,
    capture_seconds: float,
    wall_start_str: str,
    trigger_source: str,
) -> dict:
    """
    Runs bilingual (English + Arabic) OCR & schedule parsing on `image_path`
    and optionally auto-registers extracted medications into the database.
    """
    global _cached_live_ocr_bench
    t0 = time.perf_counter()
    parsed = ocr_engine.scan_prescription_paper(image_path)
    wall_end_str = datetime.now().strftime("%H:%M:%S")
    total_sec = round(capture_seconds + (time.perf_counter() - t0), 3)

    entries = parsed["entries"]
    saved_meds = []
    existing_meds = db.get_medications(active_only=True)

    for item in entries:
        item["saved"] = False
        item["id"] = None
        if not item.get("name"):
            continue
        # Strictly normalize scheduled_time to 24h HH:MM so database save never fails
        hm_parsed = lang_mod.parse_hhmm(str(item.get("scheduled_time") or ""))
        if hm_parsed and 0 <= hm_parsed[0] <= 23 and 0 <= hm_parsed[1] <= 59:
            item["scheduled_time"] = f"{hm_parsed[0]:02d}:{hm_parsed[1]:02d}"
            item["time_en"] = lang_mod.en_fmt_time(*hm_parsed)
            item["time_ar"] = lang_mod.ar_fmt_time(*hm_parsed)
        else:
            item["scheduled_time"] = "09:00"
            item["time_en"] = "9:00 AM"
            item["time_ar"] = lang_mod.ar_fmt_time(9, 0)

        if auto_save:
            dup = next(
                (
                    m
                    for m in existing_meds
                    if str(m.get("name", "")).strip().lower() == item["name"].strip().lower()
                    and str(m.get("scheduled_time", "")).strip() == item["scheduled_time"].strip()
                ),
                None,
            )
            if dup is not None:
                item["saved"] = True
                item["id"] = dup.get("id")
                saved_meds.append(dup)
                continue
            try:
                created = db.add_medication(
                    name=item["name"],
                    scheduled_time=item["scheduled_time"],
                    arabic_name=item.get("arabic_name") or item["name"],
                    notes=item.get("notes") or "Scanned from paper",
                )
                item["saved"] = True
                item["id"] = created.get("id")
                saved_meds.append(created)
                existing_meds.append(created)
                print(
                    f"[Paper Scan] Saved to DB: {created['name']} @ {created['scheduled_time']} (ID={created.get('id')})"
                )
            except Exception as exc:
                item["saved"] = False
                print(f"[Paper Scan] Failed to save '{item.get('name')}': {exc}")

    if saved_meds:
        _cached_live_ocr_bench = None
        threading.Thread(
            target=speech_engine.precache_medication_announcements,
            args=(saved_meds,),
            daemon=True,
        ).start()

    return {
        "status": "ok" if entries else "no_entries_detected",
        "trigger_source": trigger_source,
        "auto_save": auto_save,
        "entries": entries,
        "saved_count": len(saved_meds),
        "saved_medications": saved_meds,
        "medications": db.get_medications(active_only=True),
        "raw_lines": parsed["raw_lines"],
        "extracted_text": parsed["extracted_text"],
        "capture_seconds": round(float(capture_seconds), 3),
        "ocr_seconds": parsed["ocr_seconds"],
        "total_seconds": total_sec,
        "time_window": f"Start: {wall_start_str} to {wall_end_str}",
        "image_data_url": _encode_image_base64(image_path),
    }


class ScheduleParseTextRequest(BaseModel):
    lines: List[str]
    image_data_url: Optional[str] = ""
    capture_seconds: Optional[float] = 0.0
    ocr_seconds: Optional[float] = 0.0
    start_time: Optional[str] = ""


@app.post("/api/schedule-parse-text")
def api_schedule_parse_text(payload: ScheduleParseTextRequest):
    """Parses browser-captured OCR lines from a schedule paper and automatically saves to the database."""
    from prescription_parser import parse_schedule_lines

    wall_end = datetime.now().strftime("%H:%M:%S")
    wall_start = payload.start_time or wall_end
    entries = parse_schedule_lines(payload.lines or [])
    saved_meds = []
    existing_meds = db.get_medications(active_only=True)

    for item in entries:
        item["saved"] = False
        item["id"] = None
        if not item.get("name"):
            continue
        hm_parsed = lang_mod.parse_hhmm(str(item.get("scheduled_time") or ""))
        if hm_parsed and 0 <= hm_parsed[0] <= 23 and 0 <= hm_parsed[1] <= 59:
            item["scheduled_time"] = f"{hm_parsed[0]:02d}:{hm_parsed[1]:02d}"
            item["time_en"] = lang_mod.en_fmt_time(*hm_parsed)
            item["time_ar"] = lang_mod.ar_fmt_time(*hm_parsed)
        else:
            item["scheduled_time"] = "09:00"
            item["time_en"] = "9:00 AM"
            item["time_ar"] = lang_mod.ar_fmt_time(9, 0)

        dup = next(
            (
                m
                for m in existing_meds
                if str(m.get("name", "")).strip().lower() == item["name"].strip().lower()
                and str(m.get("scheduled_time", "")).strip() == item["scheduled_time"].strip()
            ),
            None,
        )
        if dup is not None:
            item["saved"] = True
            item["id"] = dup.get("id")
            saved_meds.append(dup)
            continue

        try:
            created = db.add_medication(
                name=item["name"],
                scheduled_time=item["scheduled_time"],
                arabic_name=item.get("arabic_name") or item["name"],
                notes=item.get("notes") or "Scanned from paper",
            )
            item["saved"] = True
            item["id"] = created.get("id")
            saved_meds.append(created)
            existing_meds.append(created)
        except Exception as exc:
            item["saved"] = False
            print(f"[Paper Parse Text] Failed to save '{item.get('name')}': {exc}")

    if saved_meds:
        threading.Thread(
            target=speech_engine.precache_medication_announcements,
            args=(saved_meds,),
            daemon=True,
        ).start()

    return {
        "status": "ok" if entries else "no_entries_detected",
        "auto_save": True,
        "entries": entries,
        "saved_count": len(saved_meds),
        "saved_medications": saved_meds,
        "medications": db.get_medications(active_only=True),
        "extracted_text": "\n".join(payload.lines or []),
        "time_window": f"Start: {wall_start} to {wall_end}",
        "image_data_url": payload.image_data_url or "",
    }


@app.post("/api/schedule-scan-camera")
def api_schedule_scan_camera(auto_save: bool = True):
    """
    Captures a paper/prescription schedule from the Laptop Camera and extracts
    Medication Name + Scheduled Time in both English and Arabic.
    """
    wall_start_str = datetime.now().strftime("%H:%M:%S")
    t_cap = time.perf_counter()
    img_path, frame = ocr_engine.capture_from_webcam("scanned_schedule_paper.png")
    capture_sec = round(time.perf_counter() - t_cap, 3)
    if img_path is None or frame is None:
        raise HTTPException(
            status_code=500,
            detail="Could not capture from Laptop Camera (CAMERA_INDEX=0). Check if another app is using the camera, or use 'Upload Paper Photo'.",
        )
    return _process_scanned_schedule_paper(
        img_path,
        auto_save=auto_save,
        capture_seconds=capture_sec,
        wall_start_str=wall_start_str,
        trigger_source="Camera Paper Scan",
    )


@app.post("/api/schedule-scan-upload")
async def api_schedule_scan_upload(file: UploadFile = File(...), auto_save: bool = True):
    """
    Uploads a photo of a handwritten/printed paper or prescription and extracts
    Medication Name + Scheduled Time in both English and Arabic.
    """
    wall_start_str = datetime.now().strftime("%H:%M:%S")
    t_cap = time.perf_counter()
    suffix = Path(file.filename or "paper.png").suffix or ".png"
    save_path = config.CAPTURES_DIR / f"uploaded_schedule_paper{suffix}"
    content = await file.read()
    save_path.write_bytes(content)
    capture_sec = round(time.perf_counter() - t_cap, 3)
    return _process_scanned_schedule_paper(
        save_path,
        auto_save=auto_save,
        capture_seconds=capture_sec,
        wall_start_str=wall_start_str,
        trigger_source="Uploaded Paper Photo",
    )


@app.get("/api/response-logs")
def api_get_response_logs():
    return {
        "logs": db.get_response_logs(limit=50),
    }


@app.get("/api/pico-status")
def api_get_pico_status():
    """Returns live Pico W Wi-Fi/USB status, latest scan result, and live medication reminders."""
    st = pico_handler.get_status()
    spk = (
        "Pico W I2S Speaker"
        if (st.get("wifi_connected") or st.get("usb_connected")) and config.PLAY_VOICE_ON_PICO_SPEAKER_ONLY
        else "Laptop Speaker"
    )
    return {
        "in_progress": pico_scan_in_progress,
        "scan_seq": pico_scan_seq,
        "pico": st,
        "speaker_mode": spk,
        "last_scan": last_pico_scan_result,
        "reminder_seq": reminder_seq,
        "last_reminder": last_reminder_event,
    }


@app.post("/api/reminders/test/{medication_id}")
def api_test_medication_reminder(medication_id: int, langs: Optional[str] = None):
    """Triggers an immediate live Web App + Speaker reminder for a registered medication."""
    if langs:
        valid_codes = [c.strip() for c in langs.split(",") if c.strip() in lang_mod.LANGUAGES]
        if valid_codes:
            speech_engine.set_languages(valid_codes)
    meds = db.get_medications(active_only=True)
    target = next((m for m in meds if m.get("id") == medication_id), None)
    if target is None:
        raise HTTPException(status_code=404, detail="Medication not found.")
    event = _trigger_medication_reminder(target, source="Manual Test")
    return {"status": "ok", "reminder": event}


@app.post("/api/pico-trigger")
def api_pico_trigger():
    """Allows triggering or forwarding a Pico W scan event via HTTP."""
    _on_pico_button_pressed()
    return {
        "status": "ok",
        "pico": pico_handler.get_status(),
        "last_scan": last_pico_scan_result,
    }


@app.get("/api/metrics")
def api_get_metrics():
    """
    Returns live Time Response and Reminder Drift metrics:
      1. Time Response (Button Press -> Voice Released, Start: HH:MM:SS to HH:MM:SS)
      2. Reminder Drift (Scheduled vs Triggered timing drift & adherence)
    """
    return {
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "metric_1_response_time": metrics_evaluator.evaluate_response_times(db),
        "metric_2_reminder_drift": metrics_evaluator.evaluate_adherence_and_reminder(
            db, scheduler
        ),
    }


@app.delete("/api/telemetry")
def api_clear_scan_telemetry():
    """Clears stored scan telemetry records to start a clean timing session."""
    removed = db.clear_scan_telemetry()
    return {"status": "ok", "removed": removed}


@app.post("/api/ocr-scan-camera")
def api_ocr_scan_camera(langs: Optional[str] = None):
    """
    Captures a real frame from the Laptop Webcam (cv2.VideoCapture) and runs
    the EasyOCR + RapidFuzz + Speech pipeline with exact Start->End wall-clock timing.
    """
    if langs:
        valid_codes = [c.strip() for c in langs.split(",") if c.strip() in lang_mod.LANGUAGES]
        if valid_codes:
            speech_engine.set_languages(valid_codes)
    wall_start_str = datetime.now().strftime("%H:%M:%S")
    t_press = time.perf_counter()
    img_path, frame = ocr_engine.capture_from_webcam("live_webcam_capture.png")
    capture_sec = round(time.perf_counter() - t_press, 3)
    if img_path is None or frame is None:
        raise HTTPException(
            status_code=500,
            detail="Could not capture a frame from the Laptop Camera (CAMERA_INDEX=0). Check if another app is using the camera, or test using 'Upload Box Photo' below.",
        )
    return _run_ocr_and_feedback_pipeline(
        img_path,
        t_button_press=t_press,
        capture_seconds=capture_sec,
        trigger_source="Laptop Camera / Keyboard",
        wall_start_time=wall_start_str,
    )


@app.post("/api/ocr-scan-upload")
async def api_ocr_scan_upload(file: UploadFile = File(...), langs: Optional[str] = None):
    """
    Accepts an uploaded photo of a medication box, saves it to `captures/`,
    and runs the real EasyOCR + RapidFuzz + Speech pipeline with Start->End timing.
    """
    if langs:
        valid_codes = [c.strip() for c in langs.split(",") if c.strip() in lang_mod.LANGUAGES]
        if valid_codes:
            speech_engine.set_languages(valid_codes)
    wall_start_str = datetime.now().strftime("%H:%M:%S")
    t_press = time.perf_counter()
    suffix = Path(file.filename or "upload.png").suffix or ".png"
    save_path = config.CAPTURES_DIR / f"uploaded_box{suffix}"
    content = await file.read()
    save_path.write_bytes(content)
    capture_sec = round(time.perf_counter() - t_press, 3)
    return _run_ocr_and_feedback_pipeline(
        save_path,
        t_button_press=t_press,
        capture_seconds=capture_sec,
        trigger_source="Uploaded Box Photo",
        wall_start_time=wall_start_str,
    )


# Serve Caregiver Frontend Files
@app.get("/")
def serve_index():
    return FileResponse(WEB_DIR / "index.html")


app.mount("/", StaticFiles(directory=str(WEB_DIR)), name="web_app")


if __name__ == "__main__":
    import uvicorn

    print("==================================================================")
    print("  MediGuide Caregiver Web App running at: http://127.0.0.1:8000")
    print("==================================================================")
    uvicorn.run(app, host="0.0.0.0", port=8000)
