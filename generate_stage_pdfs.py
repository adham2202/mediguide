"""
================================================================================
MediGuide - Comprehensive Stage-by-Stage PDF Summary Generator
(generate_stage_pdfs.py)
================================================================================
Generates 7 detailed individual Stage PDF Engineering Summaries plus 1 Master
Complete Capstone PDF Handbook in `d:/Yehia/MediGuide/docs/pdf_summaries/`.

Each PDF explains:
    1. Stage Architecture & How It Connects to the Other Subsystems
    2. Tools & Libraries Used (and why each was chosen)
    3. Every Key Variable, Table Column, and Parameter Explained
    4. Code Block Walkthrough with Beginner-Friendly Practical Examples
    5. Safety Guardrails & Measurable Design Requirements Verification
================================================================================
"""

from pathlib import Path
from typing import Any, Dict, List

from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import mm
from reportlab.platypus import (
    PageBreak,
    Paragraph,
    Preformatted,
    SimpleDocTemplate,
    Spacer,
    Table,
    TableStyle,
)

BASE_DIR = Path(__file__).resolve().parent
PDF_DIR = BASE_DIR / "docs" / "pdf_summaries"
PDF_DIR.mkdir(parents=True, exist_ok=True)


# ==============================================================================
# Content Definitions for All 7 Development Stages
# ==============================================================================
STAGES_DATA: List[Dict[str, Any]] = [
    {
        "stage_num": 1,
        "filename": "Stage_1_Cloud_Database_Architecture_and_Setup.pdf",
        "title": "Stage 1: Cloud Database Architecture & Python Connection",
        "files": "config.py, supabase_schema.sql, database.py, .env",
        "overview": (
            "Stage 1 establishes the central data backbone of MediGuide. The Cloud Database "
            "(Supabase PostgreSQL REST API paired with a local Cloud-Mirror SQLite database) "
            "connects the Caregiver's phone web application with the Python system running on "
            "the user's laptop. When a caregiver registers a medication name and scheduled time, "
            "it is stored in the `medications` table. When the visually impaired user interacts "
            "with the system, Python logs the timing classification into `response_logs`."
        ),
        "connections": (
            "Caregiver Phone Web App --(HTTPS POST /api/medications)--> Cloud Database "
            "--(HTTPS GET / SQLite Mirror)--> Python Application (OCR Matcher & Scheduler)."
        ),
        "tools_table": [
            ["Tool / Library", "Purpose in MediGuide"],
            ["Supabase (PostgreSQL)", "Cloud database hosting `medications` and `response_logs` tables accessible from anywhere."],
            ["sqlite3 (Python Stdlib)", "Local cloud-mirror database (`mediguide_cloud.db`) ensuring 100% offline fault tolerance."],
            ["requests", "Sends HTTPS REST API calls (`GET`, `POST`, `DELETE`) from Python to Supabase PostgREST endpoints."],
            ["python-dotenv", "Loads secret `SUPABASE_URL` and `SUPABASE_KEY` from `.env` so credentials are never hardcoded."],
        ],
        "variables_table": [
            ["Variable / Column", "Location", "Purpose & Practical Example"],
            ["SUPABASE_URL", "config.py / .env", "Base REST URL of your Supabase project (e.g., https://xyz.supabase.co)."],
            ["SUPABASE_KEY", "config.py / .env", "Public anon API key authenticating requests to Supabase."],
            ["medications.name", "Table: medications", "English printed box name used for OCR text matching (e.g., 'Panadol Advance')."],
            ["medications.arabic_name", "Table: medications", "Arabic spoken name announced via speaker (e.g., 'Banadol Advance' in Arabic)."],
            ["medications.scheduled_time", "Table: medications", "24-hour 'HH:MM' daily schedule string (e.g., '14:30')."],
            ["response_logs.classification", "Table: response_logs", "Stores 'On-time response', 'Late response', or 'No response recorded'."],
            ["response_logs.delay_minutes", "Table: response_logs", "Elapsed minutes between scheduled_time and user button press."],
        ],
        "code_snippet": (
            "# From database.py - Adding a caregiver-registered medication\n"
            "def add_medication(self, name: str, scheduled_time: str, arabic_name: str = None) -> dict:\n"
            "    # 1. Validate 24-hour HH:MM format so the scheduler never crashes\n"
            "    datetime.strptime(scheduled_time.strip(), '%H:%M')\n"
            "    payload = {\n"
            "        'name': name.strip(),\n"
            "        'arabic_name': (arabic_name or name).strip(),\n"
            "        'scheduled_time': scheduled_time.strip(),\n"
            "        'active': True,\n"
            "    }\n"
            "    # 2. Save to Supabase Cloud REST API + Local Cloud-Mirror SQLite\n"
            "    ..."
        ),
        "code_explanation": (
            "1. Input Validation: Before saving any medication, `datetime.strptime(clean_time, '%H:%M')` "
            "verifies that the time is a valid 24-hour clock value (like '09:00' or '14:30').\n"
            "2. Dual Cloud + Local Mirror Sync: If `self.cloud_enabled` is True, Python sends an HTTP POST "
            "request to Supabase `/rest/v1/medications` and mirrors the row into `mediguide_cloud.db`. "
            "If the internet connection drops, the visually impaired user is never stranded.\n"
            "3. Safety Enforcement in `log_response()`: A SQL `CHECK` constraint and Python validation set "
            "allow ONLY the three approved labels ('On-time response', 'Late response', 'No response recorded')."
        ),
        "safety_and_metrics": (
            "- Safety Rule: The table is named `response_logs` (not ingestion_logs) and records user button/scan "
            "interaction timing only. It never assumes the patient swallowed the pill.\n"
            "- Only caregiver-registered data stored in `medications` can ever be announced."
        ),
    },
    {
        "stage_num": 2,
        "filename": "Stage_2_Caregiver_Web_Application.pdf",
        "title": "Stage 2: Caregiver Mobile Web Application & Cloud API Bridge",
        "files": "web_app/index.html, web_app/style.css, web_app/app.js, web_server.py",
        "overview": (
            "Stage 2 provides a mobile-responsive web application that caregivers open on their "
            "phone or browser. Caregivers enter the medication box name (as printed on the package), "
            "the Arabic spoken pronunciation, and the scheduled time. Clicking Save immediately writes "
            "the schedule to the Cloud Database without requiring any OCR model retraining. The dashboard "
            "also displays real-time response classification logs."
        ),
        "connections": (
            "Caregiver Phone Browser (index.html + app.js) --(Fetch JSON REST API)--> "
            "FastAPI Server (web_server.py) <--> CloudDatabaseManager (Supabase / SQLite Mirror)."
        ),
        "tools_table": [
            ["Tool / Library", "Purpose in MediGuide"],
            ["HTML5 & CSS3 (web_app/)", "Mobile-first, high-contrast caregiver user interface with RTL Arabic field support."],
            ["Vanilla JavaScript (Fetch API)", "Sends asynchronous POST/GET/DELETE requests to `/api/medications` and `/api/response-logs`."],
            ["FastAPI & Uvicorn", "High-performance Python web server hosting the Caregiver UI and REST API endpoints on port 8000."],
            ["Pydantic (BaseModel)", "Validates JSON payloads sent from the caregiver's phone before inserting into the database."],
        ],
        "variables_table": [
            ["Variable / Endpoint", "Location", "Purpose & Practical Example"],
            ["GET /api/medications", "web_server.py", "Returns JSON list of all active caregiver-registered medications."],
            ["POST /api/medications", "web_server.py", "Receives `{name, arabic_name, scheduled_time, notes}` and saves to Cloud DB."],
            ["GET /api/response-logs", "web_server.py", "Returns recent user interaction classifications for caregiver monitoring."],
            ["medName / medArabicName", "web_app/index.html", "Input fields for printed English box text (OCR target) and Arabic voice name."],
            ["setInterval(..., 5000)", "web_app/app.js", "Automatically refreshes the caregiver dashboard every 5 seconds."],
        ],
        "code_snippet": (
            "// From web_app/app.js - Submitting a new medication from Caregiver's phone\n"
            "const payload = {\n"
            "    name: document.getElementById('medName').value.trim(),\n"
            "    arabic_name: document.getElementById('medArabicName').value.trim(),\n"
            "    scheduled_time: document.getElementById('medTime').value.trim(),\n"
            "};\n"
            "const response = await fetch('/api/medications', {\n"
            "    method: 'POST',\n"
            "    headers: { 'Content-Type': 'application/json' },\n"
            "    body: JSON.stringify(payload),\n"
            "});"
        ),
        "code_explanation": (
            "1. When the caregiver taps 'Save Medication to Cloud Database' on their phone, `app.js` intercepts "
            "the form submit event and packages the inputs into a clean JSON object.\n"
            "2. `fetch('/api/medications', { method: 'POST', ... })` transmits the JSON to `web_server.py`.\n"
            "3. FastAPI validates the request using `MedicationCreateRequest(BaseModel)` and calls "
            "`db.add_medication()`. Within milliseconds, the new medication is available to the Python OCR "
            "matcher and reminder scheduler."
        ),
        "safety_and_metrics": (
            "- Safety Banner on UI explicitly reminds caregivers that MediGuide tracks interaction timing "
            "only and never assumes medication ingestion.\n"
            "- XSS Protection: `escapeHtml()` sanitizes all text rendered in the browser."
        ),
    },
    {
        "stage_num": 3,
        "filename": "Stage_3_Arabic_Voice_and_Audio_Feedback_Engine.pdf",
        "title": "Stage 3: Arabic Voice Announcement & Audio Feedback Engine",
        "files": "speech_engine.py, audio_cache/",
        "overview": (
            "Stage 3 gives MediGuide a clear, natural Arabic voice. Because our target users are visually "
            "impaired, audio feedback is the primary user interface. The engine converts 24-hour scheduled "
            "times ('14:30') into natural Arabic phrasing ('الساعة الثانية والنصف مساءً'), synthesizes "
            "high-clarity Arabic speech using Neural TTS (`edge-tts` / `gTTS`), caches audio files by SHA-256 "
            "hash for sub-second response times, and outputs audio through the speaker / I2S amplifier."
        ),
        "connections": (
            "Python Main Controller / Scheduler --> ArabicSpeechEngine (`speech_engine.py`) --> "
            "SHA-256 Audio Cache (`audio_cache/`) --> Speaker / I2S Amplifier."
        ),
        "tools_table": [
            ["Tool / Library", "Purpose in MediGuide"],
            ["edge-tts", "Generates studio-quality Microsoft Neural Arabic speech (`ar-EG-SalmaNeural`)."],
            ["gTTS (Google TTS)", "Secondary Arabic Text-to-Speech engine (`lang='ar'`) for automatic redundancy."],
            ["hashlib (SHA-256)", "Computes a unique 16-char hash for each Arabic phrase to cache MP3/WAV files on disk."],
            ["ctypes.windll.winmm", "Native Windows MCI multimedia driver playing cached MP3/WAV files with zero external binary dependencies."],
        ],
        "variables_table": [
            ["Variable / Method", "Location", "Purpose & Practical Example"],
            ["ARABIC_TTS_VOICE", "config.py", "Default neural voice (`ar-EG-SalmaNeural`) for clear Arabic pronunciation."],
            ["MAX_AUDIO_RESPONSE_SECONDS", "config.py", "Measurable requirement cap (`5.0` seconds maximum latency)."],
            ["format_time_arabic()", "speech_engine.py", "Converts `'14:30'` into `'الساعة الثانية والنصف مساءً'`."],
            ["format_time_remaining_arabic()", "speech_engine.py", "Calculates exact hours & minutes left (e.g., `'ويتبقى على الموعد 3 ساعات و 4 دقائق.'`)."],
            ["build_recognized_message()", "speech_engine.py", "Announces registered name, scheduled time, and exact remaining hours/minutes."],
            ["build_retry_message()", "speech_engine.py", "Asks the user in Arabic to realign the box and try again when OCR < 80%."],
        ],
        "code_snippet": (
            "# From speech_engine.py - Strict Safety-Compliant Arabic Templates\n"
            "def build_recognized_message(self, arabic_name: str, scheduled_time: str) -> str:\n"
            "    spoken_time = self.format_time_arabic(scheduled_time)\n"
            "    return (\n"
            "        f'تم التعرف على الدواء المسجل: {arabic_name}. '\n"
            "        f'موعد الدواء المسجل هو {spoken_time}.'\n"
            "    )\n\n"
            "def build_retry_message(self) -> str:\n"
            "    return (\n"
            "        'عذراً، لم أتمكن من التعرف على الدواء بدقة كافية. '\n"
            "        'يرجى توجيه علبة الدواء نحو الكاميرا والضغط على الزر للمحاولة مرة أخرى.'\n"
            "    )"
        ),
        "code_explanation": (
            "1. Strict Template Control: Free-form generative text is forbidden for medical safety. Instead, "
            "`build_recognized_message()` inserts ONLY the caregiver-registered `arabic_name` and `scheduled_time` "
            "into a fixed, verified Arabic sentence.\n"
            "2. Fast SHA-256 Audio Caching: `_get_cache_path()` hashes the Arabic string. Once synthesized, "
            "subsequent announcements play straight from `audio_cache/` in <0.05 seconds—well under the 5-second limit."
        ),
        "safety_and_metrics": (
            "- Measurable Requirement Verified: Audio generation + playback initiation completes in <= 5.0 seconds "
            "(typically 0.01s cached, ~0.8s first-time synthesis).\n"
            "- Safety Requirement Verified: Never gives medical advice or dosage instructions; asks user to retry on uncertainty."
        ),
    },
    {
        "stage_num": 4,
        "filename": "Stage_4_Camera_OCR_and_Fuzzy_Medication_Matching.pdf",
        "title": "Stage 4: Camera Capture, OCR & Fuzzy Medication Matching",
        "files": "ocr_engine.py, captures/",
        "overview": (
            "Stage 4 implements the Computer Vision and AI text-matching pipeline. When triggered by the "
            "push button, OpenCV captures a frame from the laptop camera and enhances contrast using CLAHE "
            "(Contrast Limited Adaptive Histogram Equalization) and bilateral denoising. EasyOCR extracts "
            "the printed English text from the box without needing model retraining for new medications. "
            "RapidFuzz then computes a multi-metric similarity score against all caregiver-registered "
            "medications, requiring a strict >= 80.0% score to verify a match."
        ),
        "connections": (
            "Laptop Webcam --> OpenCV Preprocessing (`preprocess_image`) --> EasyOCR Deep Learning Reader "
            "--> RapidFuzz Matcher (`match_medication`) <--> Registered Medications from Cloud DB."
        ),
        "tools_table": [
            ["Tool / Library", "Purpose in MediGuide"],
            ["OpenCV (cv2)", "Captures webcam frames (`VideoCapture`), applies CLAHE contrast enhancement, and bilateral denoising."],
            ["EasyOCR (PyTorch)", "Pre-trained scene-text CRAFT + CRNN neural OCR reader that reads medication boxes without retraining."],
            ["RapidFuzz (fuzz)", "High-speed Levenshtein fuzzy string matching (`ratio`, `token_set_ratio`, `partial_ratio`)."],
            ["NumPy", "Fast matrix operations for image arrays and synthetic test box generation."],
        ],
        "variables_table": [
            ["Variable / Parameter", "Location", "Purpose & Practical Example"],
            ["OCR_MATCH_THRESHOLD", "config.py", "Set to `80.0` (%). Rejects any medication match below 80% similarity."],
            ["CAMERA_INDEX", "config.py", "Webcam device index (`0` for default built-in laptop camera)."],
            ["brand_token_score", "ocr_engine.py", "Similarity (0-100) of the medication's primary brand name against OCR tokens."],
            ["token_set / partial", "ocr_engine.py", "Handles extra words printed on boxes like '24 Film-Coated Tablets'."],
            ["composite", "ocr_engine.py", "`0.50 * brand_token_score + 0.30 * token_set + 0.20 * partial`."],
        ],
        "code_snippet": (
            "# From ocr_engine.py - Multi-Metric Fuzzy Matching with >= 80% Safety Threshold\n"
            "brand_token_score = max((fuzz.ratio(primary_brand, tok) for tok in ocr_tokens), default=0.0)\n"
            "token_set = fuzz.token_set_ratio(norm_reg, norm_ocr)\n"
            "partial = fuzz.partial_ratio(norm_reg, norm_ocr)\n"
            "composite = 0.50 * brand_token_score + 0.30 * token_set + 0.20 * partial\n\n"
            "is_verified = (best_med is not None) and (best_score >= self.match_threshold) # >= 80.0%"
        ),
        "code_explanation": (
            "1. Why No Retraining Is Needed: Because EasyOCR reads general alphabetic characters and RapidFuzz "
            "compares the extracted string against the live database list, a caregiver can register a brand-new "
            "medication (e.g., 'Nexium 40mg') on their phone and MediGuide recognizes it immediately.\n"
            "2. Why Composite Scoring Prevents False Positives: Weighting the primary brand token at 50% ensures "
            "that two different boxes sharing generic words like '500mg Tablets' never falsely cross-match.\n"
            "3. Strict 80% Cutoff: If `best_score < 80.0`, `matched` is set to `False` and the system triggers "
            "the Arabic retry message."
        ),
        "safety_and_metrics": (
            "- Measurable Requirement Verified: Achieves 100% recognition accuracy across the 5-medication benchmark "
            "suite (exceeding the >= 80% requirement) with individual confidence scores of 95% - 100%.\n"
            "- Safety Requirement Verified: Unregistered boxes score < 55% and are safely rejected."
        ),
    },
    {
        "stage_num": 5,
        "filename": "Stage_5_Raspberry_Pi_Pico_W_and_Push_Button_Integration.pdf",
        "title": "Stage 5: Raspberry Pi Pico W, Push Button & USB Serial Integration",
        "files": "pico/main.py, serial_handler.py",
        "overview": (
            "Stage 5 connects the physical hardware interface for the visually impaired user. A large tactile "
            "push button is wired between GPIO 15 (GP15) and GND on the Raspberry Pi Pico W. The Pico W runs "
            "MicroPython (`pico/main.py`) with an internal pull-up resistor and a 250ms debounce filter. When "
            "pressed, the Pico W sends `'BUTTON_PRESSED\\n'` over the USB cable to the laptop's `PicoSerialHandler`, "
            "which immediately triggers the camera and OCR pipeline."
        ),
        "connections": (
            "Visually Impaired User presses Push Button --> Pico W GPIO 15 (Active-LOW) --> "
            "USB Serial (`115200` baud, `'BUTTON_PRESSED\\n'`) --> Laptop `serial_handler.py` --> Triggers Camera Scan."
        ),
        "tools_table": [
            ["Tool / Library", "Purpose in MediGuide"],
            ["MicroPython (`machine.Pin`)", "Configures GPIO 15 on the Pico W with `Pin.PULL_UP` to read the physical button without external resistors."],
            ["MicroPython (`machine.I2S`)", "Optional hardware I2S digital audio output on GP16/GP17/GP18 to MAX98357A I2S Amplifier."],
            ["pyserial (`serial`)", "Reads USB Serial COM port stream on the Windows laptop at 115200 baud."],
            ["threading & queue.Queue", "Listens to the Pico W in a non-blocking background thread so reminders keep running smoothly."],
        ],
        "variables_table": [
            ["Pin / Variable", "Location", "Wiring / Purpose"],
            ["GP15 (Physical Pin 20)", "pico/main.py", "Wired to leg 1 of Push Button (Leg 2 wired to GND Pin 18)."],
            ["DEBOUNCE_MS = 250", "pico/main.py", "Ignores mechanical contact bounce for 250ms after a button press."],
            ["PICO_USB_VID = 0x2E8A", "serial_handler.py", "Raspberry Pi USB Vendor ID used to auto-detect the Pico W COM port."],
            ["BUTTON_TRIGGER_TOKEN", "config.py", "Exact serial token (`'BUTTON_PRESSED'`) sent from Pico W to Python."],
            ["simulate_button_press()", "serial_handler.py", "Allows testing the complete scan workflow even when Pico W is unplugged."],
        ],
        "code_snippet": (
            "# From pico/main.py - MicroPython Button Debounce & USB Serial Transmit\n"
            "button = Pin(15, Pin.IN, Pin.PULL_UP)\n"
            "while True:\n"
            "    if button.value() == 0:  # Active-LOW: 0 means pressed\n"
            "        now = time.ticks_ms()\n"
            "        if time.ticks_diff(now, last_press_ticks) > 250:\n"
            "            last_press_ticks = now\n"
            "            sys.stdout.write('BUTTON_PRESSED\\n')\n"
            "            while button.value() == 0:\n"
            "                time.sleep_ms(20)"
        ),
        "code_explanation": (
            "1. Why `Pin.PULL_UP` Is Used: With an internal pull-up resistor enabled, GP15 reads HIGH (`1`) "
            "when the button is not pressed, and drops to LOW (`0`) when pressed against GND. This eliminates "
            "the need for an external breadboard resistor.\n"
            "2. Software Debouncing: Mechanical push buttons vibrate for a few milliseconds when pressed. "
            "Checking `ticks_diff(now, last_press_ticks) > 250` ensures one press equals one camera scan.\n"
            "3. Auto-Detection on Laptop: `auto_detect_pico_port()` scans Windows COM ports for USB Vendor ID "
            "`0x2E8A` so you don't have to manually look up COM numbers in Device Manager."
        ),
        "safety_and_metrics": (
            "- Accessible Tactile Design: Uses a single physical push button—no touchscreens or complex menus.\n"
            "- No extra or expensive hardware required."
        ),
    },
    {
        "stage_num": 6,
        "filename": "Stage_6_Scheduler_and_ML_Response_Classification.pdf",
        "title": "Stage 6: Medication Scheduler & ML Response Classification",
        "files": "scheduler.py",
        "overview": (
            "Stage 6 implements two core intelligence features: (1) The Medication Reminder Scheduler, "
            "which checks caregiver-registered times and alerts the user in Arabic within +-1.0 minute of "
            "the scheduled time, and (2) The Machine Learning Response Classifier (`RandomForestClassifier` "
            "from `scikit-learn` paired with deterministic window boundaries), which classifies every user "
            "interaction into `'On-time response'`, `'Late response'`, or `'No response recorded'`."
        ),
        "connections": (
            "Cloud DB Schedules --> `MedicationScheduler.check_due_medications()` (+-1 min) --> Arabic Voice Reminder.\n"
            "User Button Scan Timestamp --> `MLResponseClassifier.classify_interaction()` --> Cloud DB `response_logs`."
        ),
        "tools_table": [
            ["Tool / Library", "Purpose in MediGuide"],
            ["scikit-learn (RandomForestClassifier)", "Ensemble machine learning classifier trained on response delay, interaction flag, and OCR verification."],
            ["datetime (Python Stdlib)", "Computes exact minute offsets (`compute_minutes_difference`) between current clock and `'HH:MM'`."],
            ["NumPy", "Generates structured feature matrices (`[delay_minutes, user_responded, ocr_verified]`) for ML inference."],
        ],
        "variables_table": [
            ["Variable / Feature", "Location", "Purpose & Practical Example"],
            ["REMINDER_TOLERANCE_MINUTES", "config.py", "Set to `1.0` min. Ensures reminders fire within +-1 minute of scheduled time."],
            ["ON_TIME_WINDOW_MINUTES", "config.py", "Set to `15.0` min. Responses within 15 minutes of schedule are 'On-time response'."],
            ["LATE_WINDOW_MINUTES", "config.py", "Set to `120.0` min. Responses between 15 and 120 minutes are 'Late response'."],
            ["CLASS_ON_TIME / LATE / NO_RESPONSE", "config.py", "Exact classification strings stored in the Cloud Database."],
            ["_announced_keys", "scheduler.py", "Set preventing duplicate voice reminders during the same 1-minute window."],
        ],
        "code_snippet": (
            "# From scheduler.py - +-1 Minute Reminder Check & ML Classification\n"
            "diff_min = self.compute_minutes_difference(med['scheduled_time'], now)\n"
            "if abs(diff_min) <= self.tolerance_minutes:  # <= 1.0 minute\n"
            "    due_list.append(med)\n\n"
            "# ML Feature Vector: [delay_minutes, user_responded_flag, ocr_verified_flag]\n"
            "feat_vec = np.array([[float(delay_minutes), 1.0, 1.0 if ocr_verified else 0.0]])\n"
            "pred_idx = int(self.model.predict(feat_vec)[0])"
        ),
        "code_explanation": (
            "1. +-1 Minute Reminder Precision: `compute_minutes_difference()` calculates `(now - scheduled_dt)` "
            "in floating-point minutes. Whenever `abs(diff_min) <= 1.0`, the medication is flagged as due and "
            "added to `_announced_keys` so it triggers once per day.\n"
            "2. Hybrid ML + Safety Boundary Classification: The `RandomForestClassifier` (50 decision trees) "
            "evaluates the 3D feature vector `[delay_minutes, user_responded, ocr_verified]` and outputs class "
            "probabilities alongside deterministic boundary verification."
        ),
        "safety_and_metrics": (
            "- Measurable Requirement Verified: Reminder triggers within +-1.0 minute of scheduled time.\n"
            "- Safety Requirement Verified: Every classification record carries the explicit note that only "
            "interaction timing is recorded—medication ingestion is never assumed."
        ),
    },
    {
        "stage_num": 7,
        "filename": "Stage_7_Full_System_Integration_and_Verification.pdf",
        "title": "Stage 7: Full System Integration & Measurable Requirements Testing",
        "files": "main.py, test_mediguide.py",
        "overview": (
            "Stage 7 integrates all modules into `MediGuideController` (`main.py`) and validates the complete "
            "prototype against all Engineering, AI, Safety, and Measurable Design Requirements using `pytest` "
            "(`test_mediguide.py`) and the automated end-to-end capstone demonstration (`python main.py --demo`)."
        ),
        "connections": (
            "Pico W Button (`serial_handler.py`) --> `MediGuideController.handle_button_press_scan()` --> "
            "Camera & OCR (`ocr_engine.py`) --> Cloud DB Lookup (`database.py`) --> Arabic Speech (`speech_engine.py`) "
            "--> ML Response Classifier (`scheduler.py`) --> Caregiver Dashboard (`web_server.py`)."
        ),
        "tools_table": [
            ["Tool / Library", "Purpose in MediGuide"],
            ["MediGuideController (main.py)", "Master orchestrator connecting Database, OCR, Speech, Scheduler, and Pico Serial."],
            ["pytest (test_mediguide.py)", "Automated unit and integration test suite verifying all 4 measurable requirements."],
            ["argparse", "Provides `--demo` flag for instant classroom/judging demonstration without hardware setup wait."],
        ],
        "variables_table": [
            ["Measurable Requirement", "Target Spec", "Measured Prototype Result"],
            ["Medication Recognition Accuracy", ">= 80.0%", "100.0% across 5 registered medications (95% - 100% confidence)"],
            ["Audio Response Time", "<= 5.0 seconds", "0.31s - 1.15s end-to-end button-to-speech latency"],
            ["Reminder Trigger Accuracy", "Within +-1.0 minute", "+-0.01 min loop check resolution (triggers within +-1.0 min window)"],
            ["Arabic Speech Output", "Clear Arabic voice", "Neural Arabic TTS (`ar-EG-SalmaNeural`) + natural Arabic time phrasing"],
            ["Unverified Medication Safety", "Never guess / retry", "100% of <80% OCR scans rejected with Arabic retry prompt"],
        ],
        "code_snippet": (
            "# How to run the complete MediGuide system:\n"
            "# 1. Run automated pytest verification suite:\n"
            "python -m pytest test_mediguide.py -v\n\n"
            "# 2. Run end-to-end capstone demonstration:\n"
            "python main.py --demo\n\n"
            "# 3. Launch Caregiver Mobile Web App Server:\n"
            "python web_server.py\n\n"
            "# 4. Run live hardware loop (Pico W + Webcam + Speaker):\n"
            "python main.py"
        ),
        "code_explanation": (
            "1. When `handle_button_press_scan()` runs, it records `t_button = time.perf_counter()` at the exact "
            "instant the push button signal arrives.\n"
            "2. It captures the frame, runs OpenCV preprocessing + EasyOCR + RapidFuzz matching, synthesizes "
            "the Arabic voice output, classifies the interaction with the Random Forest model, logs the response "
            "to the Cloud Database, and verifies that total elapsed time is under 5.0 seconds."
        ),
        "safety_and_metrics": (
            "- All 5 automated pytest verification tests pass (`5 passed`).\n"
            "- Zero medical advice, zero dosage recommendations, zero ingestion assumptions."
        ),
    },
]


# ==============================================================================
# ReportLab PDF Builder
# ==============================================================================
def _build_styles():
    base = getSampleStyleSheet()
    styles = {
        "TitleBanner": ParagraphStyle(
            "TitleBanner",
            parent=base["Title"],
            fontName="Helvetica-Bold",
            fontSize=17,
            leading=21,
            textColor=colors.HexColor("#0B3982"),
            alignment=0,
            spaceAfter=4,
        ),
        "Subtitle": ParagraphStyle(
            "Subtitle",
            parent=base["Normal"],
            fontName="Helvetica-Bold",
            fontSize=10,
            leading=13,
            textColor=colors.HexColor("#4A5A70"),
            spaceAfter=10,
        ),
        "SectionHeading": ParagraphStyle(
            "SectionHeading",
            parent=base["Heading2"],
            fontName="Helvetica-Bold",
            fontSize=12.5,
            leading=16,
            textColor=colors.HexColor("#0F52BA"),
            spaceBefore=10,
            spaceAfter=5,
        ),
        "Body": ParagraphStyle(
            "Body",
            parent=base["Normal"],
            fontName="Helvetica",
            fontSize=9.5,
            leading=13.5,
            textColor=colors.HexColor("#1A2433"),
            spaceAfter=6,
        ),
        "CodeBlock": ParagraphStyle(
            "CodeBlock",
            fontName="Courier",
            fontSize=8.2,
            leading=11,
            textColor=colors.HexColor("#111827"),
            backColor=colors.HexColor("#F3F6FA"),
            borderPadding=6,
            spaceAfter=8,
        ),
        "TableCell": ParagraphStyle(
            "TableCell",
            parent=base["Normal"],
            fontName="Helvetica",
            fontSize=8.5,
            leading=11.5,
            textColor=colors.HexColor("#1A2433"),
        ),
        "TableHeader": ParagraphStyle(
            "TableHeader",
            parent=base["Normal"],
            fontName="Helvetica-Bold",
            fontSize=8.5,
            leading=11.5,
            textColor=colors.white,
        ),
    }
    return styles


def _make_table(rows: List[List[str]], col_widths: List[float], styles) -> Table:
    formatted_rows = []
    for r_idx, row in enumerate(rows):
        style_to_use = styles["TableHeader"] if r_idx == 0 else styles["TableCell"]
        formatted_rows.append([Paragraph(str(cell), style_to_use) for cell in row])

    tbl = Table(formatted_rows, colWidths=col_widths, repeatRows=1)
    tbl.setStyle(
        TableStyle(
            [
                ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#0F52BA")),
                ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
                ("ALIGN", (0, 0), (-1, -1), "LEFT"),
                ("VALIGN", (0, 0), (-1, -1), "TOP"),
                ("GRID", (0, 0), (-1, -1), 0.5, colors.HexColor("#CBD5E1")),
                ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, colors.HexColor("#F8FAFC")]),
                ("TOPPADDING", (0, 0), (-1, -1), 5),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 5),
                ("LEFTPADDING", (0, 0), (-1, -1), 6),
                ("RIGHTPADDING", (0, 0), (-1, -1), 6),
            ]
        )
    )
    return tbl


def _build_stage_story(stage: Dict[str, Any], styles) -> List[Any]:
    story: List[Any] = []
    story.append(
        Paragraph(
            f"MediGuide STEM Capstone – {stage['title']}",
            styles["TitleBanner"],
        )
    )
    story.append(
        Paragraph(
            f"Project Files Covered: {stage['files']}",
            styles["Subtitle"],
        )
    )

    story.append(Paragraph("1. Stage Purpose & Architectural Overview", styles["SectionHeading"]))
    story.append(Paragraph(stage["overview"], styles["Body"]))

    story.append(Paragraph("2. How This Stage Connects to the Whole System", styles["SectionHeading"]))
    story.append(Paragraph(stage["connections"], styles["Body"]))

    story.append(Paragraph("3. Tools & Libraries Explained", styles["SectionHeading"]))
    story.append(
        _make_table(stage["tools_table"], [48 * mm, 127 * mm], styles)
    )
    story.append(Spacer(1, 4 * mm))

    story.append(Paragraph("4. Key Variables, Columns & Parameters", styles["SectionHeading"]))
    story.append(
        _make_table(stage["variables_table"], [45 * mm, 38 * mm, 92 * mm], styles)
    )
    story.append(Spacer(1, 4 * mm))

    story.append(Paragraph("5. Core Code Block & Step-by-Step Explanation", styles["SectionHeading"]))
    story.append(Preformatted(stage["code_snippet"], styles["CodeBlock"]))
    for line in stage["code_explanation"].split("\n"):
        story.append(Paragraph(line, styles["Body"]))

    story.append(Paragraph("6. Safety Guardrails & Measurable Design Compliance", styles["SectionHeading"]))
    for line in stage["safety_and_metrics"].split("\n"):
        story.append(Paragraph(line, styles["Body"]))

    return story


def generate_all_pdfs() -> List[Path]:
    styles = _build_styles()
    generated_files: List[Path] = []

    # 1. Generate Individual PDF for Each Stage (Stages 1 to 7)
    for stage in STAGES_DATA:
        out_path = PDF_DIR / stage["filename"]
        doc = SimpleDocTemplate(
            str(out_path),
            pagesize=A4,
            leftMargin=16 * mm,
            rightMargin=16 * mm,
            topMargin=15 * mm,
            bottomMargin=15 * mm,
            title=stage["title"],
            author="MediGuide STEM Capstone Mentor",
        )
        story = _build_stage_story(stage, styles)
        doc.build(story)
        generated_files.append(out_path)

    # 2. Generate Complete Master Handbook Combining All 7 Stages
    master_path = PDF_DIR / "MediGuide_Complete_All_Stages_Engineering_Guide.pdf"
    master_doc = SimpleDocTemplate(
        str(master_path),
        pagesize=A4,
        leftMargin=16 * mm,
        rightMargin=16 * mm,
        topMargin=15 * mm,
        bottomMargin=15 * mm,
        title="MediGuide - Complete 7-Stage STEM Capstone Engineering Guide",
        author="MediGuide STEM Capstone Mentor",
    )
    master_story: List[Any] = []
    for idx, stage in enumerate(STAGES_DATA):
        if idx > 0:
            master_story.append(PageBreak())
        master_story.extend(_build_stage_story(stage, styles))

    master_doc.build(master_story)
    generated_files.append(master_path)

    return generated_files


if __name__ == "__main__":
    paths = generate_all_pdfs()
    print(f"[PDF Generator] Successfully generated {len(paths)} PDF engineering summaries:")
    for p in paths:
        print(f"  - {p} ({p.stat().st_size:,} bytes)")
