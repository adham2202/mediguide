# MediGuide — Codebase Reference & Latency Optimization Guide (21s → 3s)

Complete technical overview of every code file in the **MediGuide** repository, followed by the engineering case study explaining how we reduced end-to-end response time from **~21 seconds down to ~3 seconds**.

---

## Part 1 — Every Code File Explained (Summary, Usage, Benefit & Mechanism)

### 1. Core Configuration & Database

#### `config.py`
* **Summary:** Central configuration module storing all thresholds, file paths, hardware settings, and safety rules.
* **Usage:** Imported across the entire backend so every module shares a single source of truth.
* **Benefit:** Enforces measurable requirements (`OCR_MATCH_THRESHOLD = 80.0%`, `MAX_AUDIO_RESPONSE_SECONDS = 5.0s`, `REMINDER_TOLERANCE_MINUTES = 1.0 min`, `PLAY_VOICE_ON_PICO_SPEAKER_ONLY = True`) without scattered magic numbers.
* **Mechanism:** Loads `.env` via `python-dotenv`, ensures writable `captures/` and `audio_cache/` folders, and exports typed constants and `SAFETY_RULES`.

#### `database.py`
* **Summary:** Dual-layer persistence manager (`CloudDatabaseManager`) for medications, response logs, scan telemetry, and reminder telemetry.
* **Usage:** Called by `web_server.py`, `main.py`, and `api/index.py` for all database reads and writes.
* **Benefit:** Provides cloud sync (Supabase PostgreSQL) when online and instant offline fault tolerance (`mediguide_cloud.db` SQLite mirror) when internet drops.
* **Mechanism:** Uses Supabase PostgREST HTTPS calls with a 60s offline backoff timer on network errors while mirroring every record into local SQLite tables.

#### `supabase_schema.sql`
* **Summary:** PostgreSQL schema script that creates the cloud `medications` and `response_logs` tables and RLS policies.
* **Usage:** Run once inside the Supabase SQL Editor when initializing a new cloud project.
* **Benefit:** Enforces database-level safety constraints so `classification` only accepts `On-time response`, `Late response`, or `No response recorded`.
* **Mechanism:** Standard PostgreSQL `CREATE TABLE`, `CHECK`, `FOREIGN KEY ... ON DELETE CASCADE`, and Row Level Security (`CREATE POLICY`) statements.

#### `voice_settings.json`
* **Summary:** Persistent JSON file storing the caregiver's active voice language(s) in speaking order (e.g., `{"languages": ["ar"]}`).
* **Usage:** Automatically read and updated by `speech_engine.py` whenever languages are toggled in the web UI.
* **Benefit:** Keeps Pico W voice language synced across server restarts and browser refreshes.
* **Mechanism:** Read on every `build_announcements()` call so language changes take effect immediately on the next button press.

---

### 2. AI, Computer Vision, Scheduling & Voice Pipeline

#### `ocr_engine.py`
* **Summary:** Computer vision capture, preprocessing, Deep Learning OCR, and fuzzy medication matcher (`MedicationOCREngine`).
* **Usage:** Triggered on every Pico W button press to capture a live webcam photo and match it against caregiver-registered medications.
* **Benefit:** Works on newly added medications with **zero retraining**, enforces `≥ 80%` match safety, and captures fresh frames in `~0.05s`.
* **Mechanism:** Runs a continuous DirectShow background frame-grabber thread (`_camera_grab_loop`) to keep the webcam buffer 100% live, resizes frames to `≤ 640px`, enhances contrast with OpenCV CLAHE, runs EasyOCR (`CRAFT + CRNN`), and scores registered drugs via RapidFuzz weighted similarity (`0.50 × primary_brand + 0.30 × token_set + 0.20 × partial`).

#### `prescription_parser.py`
* **Summary:** Bilingual medication lexicon, English↔Arabic phonetic transliterator, and unregistered-medication OCR detector (`detect_unregistered_medication`).
* **Usage:** Auto-generates Arabic spoken names when caregivers add English drug names, and checks unmatched OCR text to distinguish a real unregistered medicine box from a human, wall, or random object.
* **Benefit:** Lets MediGuide tell the patient *"This is Voltaren 50mg, but it is not registered in the database"* instead of a generic error—while still ignoring faces/backgrounds safely.
* **Mechanism:** Matches OCR tokens against `EN_TO_AR_LEXICON` via RapidFuzz (`≥ 84%`) or pairs clean alphabetic brand tokens with pharmaceutical dosage/formulation cues (`mg`, `g`, `ml`, `tablets`, `capsules`, `syrup`, `gel`, `cream`).

#### `scheduler.py`
* **Summary:** 1-second background reminder scheduler (`MedicationScheduler`) and Scikit-Learn adherence classifier (`MLResponseClassifier`).
* **Usage:** Polled every second by `web_server.py` for due reminders and invoked after verified scans to classify timing.
* **Benefit:** Achieves `≤ ±1.0 min` reminder accuracy (typically `~1s` drift) and classifies user interaction timing without ever assuming ingestion.
* **Mechanism:** Deduplicates daily reminders via `(medication_id, date HH:MM)` keys and runs a 50-tree `RandomForestClassifier` (trained on 550 structured samples of `delay_minutes`, `user_responded`, `ocr_verified`) reinforced with deterministic clinical boundary checks.

#### `languages.py`
* **Summary:** 7-language voice template registry (`ar`, `en`, `fr`, `es`, `de`, `tr`, `it`) and due-medication conflict checker (`find_due_medication_conflict`).
* **Usage:** Generates spoken text for `recognized`, `reminder`, `wrong_medication`, `unregistered_medication`, and `retry` events.
* **Benefit:** Protects patients when 2+ drugs are registered: if Medicine A is currently due (`due_now` or within 30 min) and the user scans Medicine B, it warns them it's the wrong medication and asks to scan again.
* **Mechanism:** Computes relative dose status (`due_now`, `passed_recent`, `remaining`), formats natural time/duration grammar per language, and checks active schedules for due conflicts.

#### `speech_engine.py`
* **Summary:** Neural TTS synthesizer, SHA-256 audio cache, 7-stage speech mastering DSP, and single-channel playback worker (`ArabicSpeechEngine`).
* **Usage:** Converts announcements into mastered 25 kHz PCM audio streamed to the Pico W speaker.
* **Benefit:** Produces loud, intelligible voice with zero distortion or overlap, and prevents audio from leaking to the laptop speaker when the Pico W is connected.
* **Mechanism:** Calls `edge-tts` (capped at `2.2s` timeout, with `gTTS` and offline chime fallbacks), caches MP3s by SHA-256 hash, upsamples `24 kHz → 25 kHz`, runs a 7-stage SciPy DSP pipeline (bass exciter, 185–10,600 Hz bandpass, 3-band clarity EQ, noise gate, 2.8:1 compressor, soft limiter + TPDF dither), and streams PCM to `serial_handler.py`.

---

### 3. Raspberry Pi Pico W Hardware & Transport Layer

#### `pico/main.py`
* **Summary:** MicroPython firmware running directly on the Raspberry Pi Pico W.
* **Usage:** Flashed to `/main.py` on the Pico W via `deploy_to_pico.py`.
* **Benefit:** Drives both the tactile pushbutton trigger and a low-noise wideband HD I2S speaker on a `$6` wireless board.
* **Mechanism:** Locks RP2040 PLL to `128 MHz` (`25,000 Hz` I2S = exact `FRAC=0` integer divider), raises AHB DMA priority, locks 3.3V SMPS to fixed-PWM, sends debounced `BUTTON_PRESSED` over USB + Wi-Fi UDP `4242`, receives PCM over Wi-Fi TCP `4243` / USB Serial, expands mono→stereo in `@micropython.viper`, drives MAX98357A (`GP16/17/18`), sends a post-playback heartbeat, and clamps I2S pins to `0V` when idle.

#### `pico/secrets.py`
* **Summary:** Board-specific Wi-Fi credentials, laptop IP, and GPIO pin configuration on the Pico W.
* **Usage:** Imported at boot by `pico/main.py`; updated via `deploy_to_pico.py` or edited when changing breadboard pins.
* **Benefit:** Decouples network/pin settings from the firmware logic.
* **Mechanism:** Declares `WIFI_SSID`, `WIFI_PASSWORD`, `LAPTOP_IP`, `UDP_PORT`, `TCP_AUDIO_PORT`, `BUTTON_PINS`, `I2S_SCK_PIN`, `I2S_WS_PIN`, `I2S_SD_PIN`, and `AUDIO_SAMPLE_RATE`.

#### `serial_handler.py`
* **Summary:** Laptop-side USB Serial + Wi-Fi UDP/TCP hardware bridge (`PicoSerialHandler`).
* **Usage:** Managed by `web_server.py` to receive Pico W button presses and stream audio to the Pico W speaker.
* **Benefit:** Auto-detects Pico W COM ports (`VID 0x2E8A`), auto-starts Windows Mobile Hotspot, discovers Pico W Wi-Fi IPs automatically, and guarantees CRC-verified audio (`CRC_MATCH=True`).
* **Mechanism:** Runs background USB & UDP `4242` listener threads with 250ms deduplication, streams PCM over Wi-Fi TCP `4243` (`1.2s` fast connect timeout + instant USB failover), and falls back to Base64-chunked USB Serial.

#### `deploy_to_pico.py`
* **Summary:** Automatic MicroPython firmware flasher and Wi-Fi configurator over USB.
* **Usage:** Run `python deploy_to_pico.py` (optionally with `--ssid` and `--password`).
* **Benefit:** Removes the need for Thonny; even auto-flashes `pico/RPI_PICO_W.uf2` if the board is plugged in BOOTSEL mode.
* **Mechanism:** Uses `pyserial` to enter MicroPython Raw REPL (`Ctrl-C`, `Ctrl-A`), writes Base64 chunks to `/secrets.py` and `/main.py`, verifies flash files, and soft-reboots (`Ctrl-D`).

---

### 4. Servers, Caregiver Frontend & Cloud Deployment

#### `web_server.py`
* **Summary:** Main local FastAPI server hosting the Caregiver Portal, REST API, live OCR/voice pipeline, scheduler, and Pico W bridge.
* **Usage:** Primary app server (`python web_server.py` → `http://127.0.0.1:8000`).
* **Benefit:** Executes all AI and hardware tasks locally in `~2–4s` with zero cloud dependency.
* **Mechanism:** Wires `PicoSerialHandler`, `MedicationOCREngine`, `ArabicSpeechEngine`, `MedicationScheduler`, and `CloudDatabaseManager` into REST routes and background threads.

#### `main.py`
* **Summary:** Standalone CLI controller (`MediGuideController`) and automated `--demo` runner.
* **Usage:** Run `python main.py` or `python main.py --demo`.
* **Benefit:** Enables headless testing and end-to-end verification without opening a browser.
* **Mechanism:** Runs the same OCR → conflict/unregistered check → TTS → ML classification → DB logging workflow in a Python loop.

#### `web_app/index.html`, `web_app/app.js`, `web_app/style.css` *(and `public/` mirror)*
* **Summary:** Caregiver Web Application UI (`public/` mirrors `web_app/` for Vercel deployment).
* **Usage:** Opened in Chrome/Edge at `http://127.0.0.1:8000` (or Vercel HTTPS URL).
* **Benefit:** Lets caregivers add/edit/delete medications, select voice languages, and view live Pico W scan results, logs, and timing metrics — with box scanning locked strictly to the physical Pico W button.
* **Mechanism:** Polls `/api/pico-status` every 1s, syncs with `http://127.0.0.1:8000/api` automatically when opened on the local laptop, and displays color-coded banners for Verified Match, Wrong Medication, Unregistered Medication, and Retry.

#### `api/index.py`
* **Summary:** Lightweight Vercel Serverless FastAPI backend for remote cloud access.
* **Usage:** Deployed automatically on Vercel under `/api/*`.
* **Benefit:** Allows remote caregivers to view/edit schedules and metrics from any browser.
* **Mechanism:** Serves CRUD, language settings, metrics, and `/api/tts` via Supabase (or `/tmp` SQLite), returning `HTTP 501` for local-hardware endpoints so `app.js` bridges to the local laptop when present.

---

### 5. Launchers, Metrics, Tests & Documentation

#### `run_all.bat`
* **Summary:** 1-click Windows launcher script.
* **Usage:** Double-click to run `deploy_to_pico.py` then `web_server.py`.
* **Benefit:** Simplifies booth setup to a single click.

#### `trigger_listener.py`
* **Summary:** Standalone Pico W button listener forwarding presses to `/api/ocr-scan-camera` (or `MediGuideController`).
* **Usage:** Optional standalone hardware debugging tool.
* **Benefit:** Isolates button trigger testing from the web server.

#### `metrics_evaluator.py`
* **Summary:** Computes live Time Response, Reminder Drift, System/AI Accuracy, Precision, and Safety Specificity.
* **Usage:** Called by `GET /api/metrics`.
* **Benefit:** Feeds objective, judge-verifiable performance telemetry to the dashboard.
* **Mechanism:** Aggregates `scan_telemetry`, `reminder_telemetry`, and `response_logs`, plus a 300-sample independent Random Forest validation benchmark.

#### `test_mediguide.py`
* **Summary:** Automated `pytest` verification suite (10 tests).
* **Usage:** Run `python -m pytest test_mediguide.py -v`.
* **Benefit:** Automatically verifies CRUD, `≤ 5s` Arabic TTS, `≥ 80%` OCR accuracy + unknown rejection, `±1 min` scheduler accuracy, wrong-medication conflict alerts, and unregistered-medication vs. non-medicine filtering.

#### `live_camera_ocr_test.py`
* **Summary:** OpenCV live webcam preview window for interactive camera framing and OCR calibration.
* **Usage:** Run `python live_camera_ocr_test.py`.
* **Benefit:** Makes it easy to tune lighting and box distance before live demos.

#### `generate_stage_pdfs.py`
* **Summary:** ReportLab script that builds the 7 stage engineering PDFs and combined master handbook in `docs/pdf_summaries/`.
* **Usage:** Run `python generate_stage_pdfs.py`.
* **Benefit:** Generates print-ready capstone documentation automatically.

---

## Part 2 — Engineering Case Study: How We Dropped Response Time from ~21s to ~3s

During live exhibition laptop testing, end-to-end latency spiked to **~21 seconds** (with **~16 seconds** spent in connection/capture overhead). By profiling every stage from button press to speaker output, we identified and eliminated **5 root causes**:

| Bottleneck | Before (Root Cause) | After (Engineering Fix) | Time Saved |
| :--- | :--- | :--- | :--- |
| **1. Pico W Wi-Fi TCP Failover Stall** | When Pico W was on USB or had a stale Wi-Fi IP, `serial_handler.py` retried `socket.create_connection(..., timeout=5.0)` **3 times** (`3 × 5.0s + 0.9s = 15.9s`), and `speech_engine.py` wrapped it in an outer 2× retry loop. | Lowered local LAN TCP connect timeout to **`1.2s`** (real LAN connects in `<50ms`), added **instant USB failover** when USB is open, cleared stale IPs on timeout, and removed the duplicate outer retry loop. | **~14–16s saved** |
| **2. Windows Webcam Cold-Open (MSMF)** | `cv2.VideoCapture(0)` used Windows **MSMF** by default and closed/reopened the camera on every single press (`4–12s` cold-open per scan). | Switched to **`cv2.CAP_DSHOW` (DirectShow)** on Windows and kept a **pre-opened persistent camera handle** initialized at server startup. | **~4–10s saved** |
| **3. Stale DirectShow Ring Buffer** | Keeping the webcam open without draining it caused DirectShow's 4–6 frame ring buffer to return the **previous** capture on the next press. | Added a lightweight daemon thread (`_camera_grab_loop`) continuously draining frames at ~30 fps; `capture_from_webcam()` waits only for 1 frame timestamped strictly **after** the button press (`~0.05s`). | **0.05s capture + 100% live frame** |
| **4. Heavy CPU EasyOCR & Startup Lock** | Resized frames to `960px` wide (slow on CPU-only laptops) and `warmup()` locked `_ocr_lock` for ~20s loading an unused Arabic+English bilingual model. | Resized frames to **`≤ 640px`** with `canvas_size=640, mag_ratio=1.0` (maintaining `≥ 80%` accuracy in `pytest`) and removed the unused bilingual reader from `warmup()`. | **~2.5–4s saved per scan** |
| **5. Unbounded Network TTS Timeout** | `edge-tts` had no timeout; on slow venue Wi-Fi it could stall 10–15s before falling back to `gTTS`. | Wrapped `edge-tts` in **`asyncio.wait_for(..., timeout=2.2)`** so slow networks fail over immediately to `gTTS` while SHA-256 caching makes repeat announcements instant (`~0.01s`). | **Up to 10s+ saved on slow Wi-Fi** |

### Resulting End-to-End Pipeline Budget (~2.5 – 3.5 Seconds Total)
1. **Pico W Button → Laptop Trigger:** `~0.02s` (USB Serial or Wi-Fi UDP `4242`)
2. **Live Fresh Webcam Capture:** `~0.05 – 0.15s` (DirectShow background grabber)
3. **OpenCV CLAHE + 640px EasyOCR + RapidFuzz:** `~1.2 – 2.0s` (CPU-only laptop)
4. **Neural TTS Generation (or SHA-256 Cache) + 7-Stage DSP:** `~0.1 – 1.2s`
5. **Pico W PCM Audio Stream Start:** `~0.05s` (Wi-Fi TCP `4243` or USB Serial)
* **Total Button-to-Voice Time:** **`~2.0 – 3.5 seconds`** (well below the `≤ 5.0s` clinical usability target).
