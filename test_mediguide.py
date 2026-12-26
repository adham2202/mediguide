"""
================================================================================
MediGuide - Phase 7: Automated Verification & Measurable Requirements Test Suite
(test_mediguide.py)
================================================================================
Verifies all Engineering, AI, Safety, and Measurable Design Requirements:
    1. Cloud Database CRUD & Response Classification Constraints
    2. Zero-Retraining New Medication Registration & OCR Accuracy >= 80%
    3. Audio Response Time <= 5.0 seconds
    4. Reminder Trigger Accuracy within +-1.0 minute of scheduled time
    5. Strict Safety Guardrails (No unverified announcements, no medical advice,
       never assuming medication ingestion)
================================================================================
"""

from datetime import datetime
from pathlib import Path

import config
from database import CloudDatabaseManager
from main import MediGuideController
from ocr_engine import MedicationOCREngine
from scheduler import MedicationScheduler
from serial_handler import PicoSerialHandler
from speech_engine import ArabicSpeechEngine


def test_database_and_safety_constraints(tmp_path: Path) -> None:
    """Verifies Phase 1 Cloud Database CRUD and response classification safety rules."""
    test_db_file = tmp_path / "test_cloud.db"
    db = CloudDatabaseManager(supabase_url="", supabase_key="", local_db_path=test_db_file)

    meds = db.get_medications()
    assert len(meds) == 0, "Database must start empty with no pre-created data"

    # Caregiver adds a brand-new medication
    added = db.add_medication(
        name="Panadol Extra",
        arabic_name="بانادول إكسترا",
        scheduled_time="10:30",
    )
    assert added["id"] is not None
    assert added["scheduled_time"] == "10:30"

    # Log all 3 valid response classifications
    for label in [config.CLASS_ON_TIME, config.CLASS_LATE, config.CLASS_NO_RESPONSE]:
        rec = db.log_response(
            medication_id=added["id"],
            medication_name=added["name"],
            scheduled_time="10:30",
            classification=label,
            delay_minutes=2.5 if label != config.CLASS_NO_RESPONSE else None,
            ocr_confidence=94.0,
        )
        assert rec["classification"] == label

    logs = db.get_response_logs()
    assert len(logs) == 3


def test_arabic_speech_response_under_5_seconds(tmp_path: Path) -> None:
    """
    Verifies Measurable Requirement:
        - Clear Arabic speech output generated in <= 5.0 seconds.
    """
    speech = ArabicSpeechEngine(cache_dir=tmp_path / "tts_cache", enable_audio_playback=False)
    msg = speech.build_recognized_message("بانادول أدفانس", "14:30")
    assert "بانادول أدفانس" in msg
    assert "الثانية والنصف مساءً" in msg

    result = speech.speak_arabic(msg)
    assert result["generation_seconds"] <= config.MAX_AUDIO_RESPONSE_SECONDS
    assert Path(str(result["audio_path"])).exists()


def test_ocr_accuracy_above_80_percent_and_zero_retraining() -> None:
    """
    Verifies Measurable & AI Requirements:
        - Medication recognition accuracy >= 80% across registered boxes.
        - New medications work without retraining the OCR model.
        - Uncertain/unregistered boxes (< 80%) are safely rejected.
    """
    ocr = MedicationOCREngine()
    registered = [
        {"id": 1, "name": "Panadol Advance", "arabic_name": "بانادول أدفانس", "scheduled_time": "09:00"},
        {"id": 2, "name": "Augmentin 1g", "arabic_name": "أوجمنتين ١ جرام", "scheduled_time": "14:30"},
        {"id": 3, "name": "Concor 5mg", "arabic_name": "كونكور ٥ مجم", "scheduled_time": "20:00"},
        {"id": 4, "name": "Glucophage 500mg", "arabic_name": "جلوكوفاج ٥٠٠ مجم", "scheduled_time": "21:30"},
        # Brand new medication added dynamically without retraining
        {"id": 5, "name": "Nexium 40mg", "arabic_name": "نيكسيوم ٤٠ مجم", "scheduled_time": "08:00"},
    ]

    correct_matches = 0
    for idx, med in enumerate(registered):
        img_path = ocr.generate_synthetic_box_image(
            box_title=med["name"],
            subtitle="28 Film-Coated Tablets",
            filename=f"test_box_{idx}.png",
        )
        res = ocr.recognize_from_image(img_path, registered)
        if res["matched"] and res["medication"]["id"] == med["id"] and res["confidence"] >= 80.0:
            correct_matches += 1

    accuracy = (correct_matches / len(registered)) * 100.0
    assert accuracy >= 80.0, f"Expected OCR accuracy >= 80%, got {accuracy}%"

    # Safety Check: Unregistered medication box MUST be rejected (< 80%)
    unknown_img = ocr.generate_synthetic_box_image(
        box_title="RandomVitamin Z",
        subtitle="Herbal Supplement",
        filename="test_unknown.png",
    )
    unknown_res = ocr.recognize_from_image(unknown_img, registered)
    assert unknown_res["matched"] is False, "Safety rule violated: Unregistered medication must not match!"


def test_scheduler_within_1_minute_and_ml_classifier() -> None:
    """
    Verifies Measurable & AI Requirements:
        - Reminder accuracy within +-1.0 minute of scheduled time.
        - ML Response Classifier accurately classifies On-time, Late, and No response.
    """
    sched = MedicationScheduler(tolerance_minutes=1.0)
    meds = [{"id": 10, "name": "Panadol", "arabic_name": "بانادول", "scheduled_time": "14:30", "active": True}]

    # 14:30:45 is +0.75 min (within +-1.0 min) -> MUST trigger
    t_inside = datetime(2026, 11, 23, 14, 30, 45)
    due = sched.check_due_medications(meds, current_dt=t_inside)
    assert len(due) == 1

    # 14:33:00 is +3.0 min (outside +-1.0 min) -> MUST NOT trigger
    sched_2 = MedicationScheduler(tolerance_minutes=1.0)
    t_outside = datetime(2026, 11, 23, 14, 33, 0)
    due_outside = sched_2.check_due_medications(meds, current_dt=t_outside)
    assert len(due_outside) == 0

    # ML Response Classifications
    c_ontime = sched.classifier.classify_interaction(delay_minutes=4.0, user_responded=True)
    assert c_ontime["classification"] == config.CLASS_ON_TIME

    c_late = sched.classifier.classify_interaction(delay_minutes=45.0, user_responded=True)
    assert c_late["classification"] == config.CLASS_LATE

    c_none = sched.classifier.classify_interaction(delay_minutes=None, user_responded=False)
    assert c_none["classification"] == config.CLASS_NO_RESPONSE


def test_pico_serial_button_signal() -> None:
    """Verifies Phase 5 Pico W USB Serial trigger queue."""
    handler = PicoSerialHandler()
    triggered = []
    handler.on_button_pressed = lambda: triggered.append(True)
    handler.simulate_button_press()
    assert handler.poll_button_event() is True
    assert len(triggered) == 1


def test_bilingual_paper_schedule_parser() -> None:
    """Verifies scanning English, Arabic, and mixed-language paper schedules."""
    from prescription_parser import parse_schedule_lines

    entries = parse_schedule_lines(
        [
            "Panadol Advance 5OOmg - بانادول أدفانس - 08:30 PM",
            "أوجمنتين ١ جم الساعة ٠٩:١٥ مساءً بعد الأكل",
            "Concor 5mg 07:45 AM",
        ]
    )
    assert len(entries) == 3
    assert entries[0]["name"] == "Panadol Advance 500mg"
    assert entries[0]["arabic_name"] == "بانادول أدفانس"
    assert entries[0]["scheduled_time"] == "20:30"
    assert entries[0]["time_en"] == "8:30 PM"
    assert "مساءً" in entries[0]["time_ar"]

    assert entries[1]["name"] == "Augmentin 1g"
    assert entries[1]["scheduled_time"] == "21:15"
    assert "بعد الأكل" in entries[1]["notes"]

    assert entries[2]["name"] == "Concor 5mg"
    assert entries[2]["arabic_name"] == "كونكور 5 مجم"
    assert entries[2]["scheduled_time"] == "07:45"


def test_real_doctor_prescription_paper_filtering_and_frequencies() -> None:
    """Verifies clinic headers/metadata are ignored, typos snap-corrected, and frequencies mapped to schedules."""
    from prescription_parser import parse_schedule_lines

    rx_lines = [
        "Dr. Ahmed Hassan Clinic - Internal Medicine",
        "Patient Name: Omar Ali",
        "Date: 19/12/2026",
        "Tel: 01012345678",
        "Rx/ 1. Augmcntin 1g every 12 hours after food",
        "2) Cataf1am 50mg before sleep",
    ]
    entries = parse_schedule_lines(rx_lines)
    # Augmentin 1g every 12h -> 09:00 and 21:00; Cataflam 50mg before sleep -> 21:00 (total 3 schedule rows, 0 clinic metadata)
    assert len(entries) == 3
    assert entries[0]["name"] == "Augmentin 1g"
    assert entries[0]["scheduled_time"] == "09:00"
    assert entries[1]["name"] == "Augmentin 1g"
    assert entries[1]["scheduled_time"] == "21:00"
    assert entries[2]["name"] == "Cataflam 50mg"
    assert entries[2]["scheduled_time"] == "21:00"


def test_wrong_medication_detected_when_another_med_is_due() -> None:
    """
    When Med A is currently due and user scans Med B (registered for another time),
    MediGuide must flag a wrong-medication conflict instead of announcing Med B's time.
    """
    import languages as lang_mod

    meds = [
        {"id": 1, "name": "Panadol Advance", "arabic_name": "بانادول", "scheduled_time": "22:00", "active": True},
        {"id": 2, "name": "Brufen 400mg", "arabic_name": "بروفين", "scheduled_time": "10:00", "active": True},
    ]
    at_panadol_time = datetime(2026, 12, 26, 22, 0, 15)

    # Scanning Brufen at 22:00 -> conflict with Panadol!
    conflict = lang_mod.find_due_medication_conflict(meds[1], meds, reference_dt=at_panadol_time)
    assert conflict is not None
    assert conflict["id"] == 1

    ar_msg = lang_mod.build_message("ar", "wrong_medication", meds[1], expected_medication=conflict)
    en_msg = lang_mod.build_message("en", "wrong_medication", meds[1], expected_medication=conflict)
    assert "خطأ" in ar_msg or "خاطئ" in ar_msg
    assert "بانادول" in ar_msg
    assert "wrong medication" in en_msg.lower() and "Panadol Advance" in en_msg

    # Scanning Panadol at 22:00 -> NO conflict (it's the right medicine!)
    no_conflict = lang_mod.find_due_medication_conflict(meds[0], meds, reference_dt=at_panadol_time)
    assert no_conflict is None

    # Scanning Brufen at 15:00 (neither is due) -> NO conflict (normal info scan)
    at_idle_time = datetime(2026, 12, 26, 15, 0, 0)
    assert lang_mod.find_due_medication_conflict(meds[1], meds, reference_dt=at_idle_time) is None


def test_paper_scan_auto_saves_to_database(tmp_path: Path) -> None:
    """Verifies scanned prescription lines normalize HH:MM and persist into SQLite."""
    from prescription_parser import parse_schedule_lines

    db = CloudDatabaseManager(supabase_url="", supabase_key="", local_db_path=tmp_path / "paper.db")
    entries = parse_schedule_lines(["Panadol Advance 500mg - 08:30 PM", "Concor 5mg 9:05 AM"])
    assert len(entries) == 2

    for item in entries:
        created = db.add_medication(
            name=item["name"],
            scheduled_time=item["scheduled_time"],
            arabic_name=item["arabic_name"],
            notes="Scanned from paper",
        )
        assert created["id"] is not None

    saved = db.get_medications(active_only=True)
    assert len(saved) == 2
    assert {m["name"] for m in saved} == {"Panadol Advance 500mg", "Concor 5mg"}


def test_unregistered_medication_vs_non_medicine_detection() -> None:
    """
    Verifies OCR distinguishes a real unregistered medication box from a human/wall/random object.
    """
    import languages as lang_mod
    from prescription_parser import detect_unregistered_medication

    # Real medicine box not in DB -> detected!
    det = detect_unregistered_medication("Voltaren 50mg Film-Coated Tablets")
    assert det is not None
    assert "Voltaren" in det["name"]
    ar_msg = lang_mod.build_message("ar", "unregistered_medication", det)
    en_msg = lang_mod.build_message("en", "unregistered_medication", det)
    assert "غير مسجل" in ar_msg
    assert "not registered in the database" in en_msg.lower()

    # Unknown drug brand WITH dosage cue -> detected!
    det_custom = detect_unregistered_medication("Zolamex 250mg Tablets")
    assert det_custom is not None
    assert "Zolamex" in det_custom["name"]

    # Non-medicine (human / wall / random text) -> None (triggers standard retry)
    assert detect_unregistered_medication("") is None
    assert detect_unregistered_medication("hello world shirt wall") is None
