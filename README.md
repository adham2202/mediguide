# MediGuide – AI-Powered Arabic Medication Assistant for Visually Impaired Users
**Grade 12 STEM Capstone Project**

---

## 1. Project Overview & System Architecture

MediGuide helps visually impaired users identify caregiver-registered medications and remember their scheduled times through clear **Arabic voice announcements**, triggered via a physical push button connected to a **Raspberry Pi Pico W**.

```text
[Caregiver's Phone Browser]
       │  (1) Opens Web App (http://<laptop-ip>:8000) & registers medication + time
       ▼
[Cloud Database: Supabase PostgreSQL + Local Cloud-Mirror SQLite]
       │  (2) Python fetches active schedules & logs interaction classifications
       ▼
[Laptop: Python Main Controller (main.py)] ◄── (3) USB Serial ("BUTTON_PRESSED") ── [Raspberry Pi Pico W + Push Button (GP15)]
       ├──► [Laptop Camera + OpenCV + EasyOCR + RapidFuzz] ──► Matches box text (>= 80% threshold, zero retraining)
       ├──► [MedicationScheduler + Scikit-Learn RandomForest] ──► +-1 min reminders & classifies On-time / Late / No response
       └──► [ArabicSpeechEngine (Neural Arabic TTS)] ──► Outputs clear Arabic voice announcement in <= 5 seconds
```

---

## 2. Project File Structure

| File / Folder | Stage | Purpose |
| :--- | :--- | :--- |
| `.env` & `config.py` | Stage 1 | Central configuration, thresholds (`OCR_MATCH_THRESHOLD=80.0`), and safety rules |
| `supabase_schema.sql` | Stage 1 | SQL script to create `medications` and `response_logs` tables in Supabase Cloud |
| `database.py` | Stage 1 | `CloudDatabaseManager` syncing Supabase REST API with `mediguide_cloud.db` |
| `web_server.py` | Stage 2 | FastAPI web server hosting the Caregiver Web Portal and REST endpoints |
| `web_app/index.html`, `style.css`, `app.js` | Stage 2 | Mobile-friendly Caregiver Web Application |
| `speech_engine.py` | Stage 3 | `ArabicSpeechEngine` (Neural Arabic TTS, SHA-256 audio cache, natural Arabic time phrasing) |
| `ocr_engine.py` | Stage 4 | `MedicationOCREngine` (Webcam capture, OpenCV CLAHE preprocessing, EasyOCR, RapidFuzz >=80% matcher) |
| `pico/main.py` | Stage 5 | MicroPython firmware for Raspberry Pi Pico W (`GP15` button debounce + USB Serial + optional I2S beep) |
| `serial_handler.py` | Stage 5 | `PicoSerialHandler` auto-detecting Pico W USB COM port (`VID 0x2E8A`) + software simulation mode |
| `scheduler.py` | Stage 6 | `MedicationScheduler` (±1 min accuracy) & `MLResponseClassifier` (Scikit-Learn RandomForest) |
| `main.py` | Stage 7 | Master controller supporting both live hardware runtime and `--demo` verification mode |
| `test_mediguide.py` | Stage 7 | Automated `pytest` verification suite testing all measurable and safety requirements |
| `generate_stage_pdfs.py` | Docs | Generates individual PDF engineering summaries for all 7 stages + Master PDF Guide |
| `docs/pdf_summaries/` | Docs | Contains the 7 Stage PDFs and `MediGuide_Complete_All_Stages_Engineering_Guide.pdf` |

---

## 3. Hardware Wiring (Raspberry Pi Pico W)

### Push Button Wiring (No External Resistor Required)
- **Push Button Pin 1** → **GP15** (Physical Pin 20 on Pico W)
- **Push Button Pin 2** → **GND** (Physical Pin 18 on Pico W)
- **Pico W USB Port** → Connected to Laptop USB port via Micro-USB data cable

### Optional I2S Amplifier (MAX98357A) & Speaker Wiring
- **MAX98357A BCLK** → **GP16** (Physical Pin 21)
- **MAX98357A LRC (WS)** → **GP17** (Physical Pin 22)
- **MAX98357A DIN** → **GP18** (Physical Pin 24)
- **MAX98357A VIN** → **VBUS (5V)** (Physical Pin 40)
- **MAX98357A GND** → **GND** (Physical Pin 38)

---

## 4. How to Run & Test MediGuide

### A. Run the Complete Automated Capstone Demo
```powershell
python d:\Yehia\MediGuide\main.py --demo
```

### B. Launch the Caregiver Mobile Web Application
```powershell
python d:\Yehia\MediGuide\web_server.py
```
Then open **http://127.0.0.1:8000** on your laptop (or `http://<your-laptop-wifi-ip>:8000` on a phone connected to the same Wi-Fi).

### C. Run Automated Pytest Verification Suite
```powershell
python -m pytest d:\Yehia\MediGuide\test_mediguide.py -v
```

### D. Run Live Hardware Assistant (Pico W + Webcam + Arabic Voice)
```powershell
python d:\Yehia\MediGuide\main.py
```
