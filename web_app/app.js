/**
 * ============================================================================
 * MediGuide - Caregiver Web App & Automatic Paper/Box Scanner (app.js)
 * ============================================================================
 */

const LOCAL_ENGINE_API = "http://127.0.0.1:8000/api";
let API_BASE =
    window.location.protocol === "file:"
        ? LOCAL_ENGINE_API
        : "/api";

/**
 * Automatically bridges the Vercel Cloud UI directly to the local Python EasyOCR
 * + Raspberry Pi Pico W server (`http://127.0.0.1:8000/api`) whenever `web_server.py`
 * is running on the same laptop!
 */
async function probeLocalHardwareEngine() {
    if (API_BASE === LOCAL_ENGINE_API || window.location.hostname === "127.0.0.1" || window.location.hostname === "localhost") {
        return;
    }
    try {
        const ctrl = new AbortController();
        const timer = setTimeout(() => ctrl.abort(), 1100);
        const resp = await fetch(`${LOCAL_ENGINE_API}/pico-status`, { signal: ctrl.signal });
        clearTimeout(timer);
        if (resp.ok) {
            API_BASE = LOCAL_ENGINE_API;
            // Sync any user-chosen browser languages immediately to local Python engine!
            const savedBrowserLangs = localStorage.getItem("mediguide_voice_langs");
            if (savedBrowserLangs) {
                try {
                    const parsed = JSON.parse(savedBrowserLangs);
                    if (Array.isArray(parsed) && parsed.length > 0) {
                        await fetch(`${LOCAL_ENGINE_API}/voice-languages`, {
                            method: "POST",
                            headers: { "Content-Type": "application/json" },
                            body: JSON.stringify({ languages: parsed }),
                        });
                    }
                } catch (_) {}
            }
            loadMedications();
            loadResponseLogs();
            loadProjectMetrics();
            loadLanguages();
            pollPicoHardwareStatus();
        }
    } catch (_) {
        // Pure cloud device without local Python server running — continue using Vercel /api
    }
}
probeLocalHardwareEngine();

const medicationForm = document.getElementById("medicationForm");
const medicationsTableBody = document.getElementById("medicationsTableBody");
const logsTableBody = document.getElementById("logsTableBody");
const formFeedback = document.getElementById("formFeedback");
const refreshMedsBtn = document.getElementById("refreshMedsBtn");
const refreshLogsBtn = document.getElementById("refreshLogsBtn");
const cloudStatusText = document.getElementById("cloudStatusText");

// Live Camera Scanner Elements
const scanCameraBtn = document.getElementById("scanCameraBtn");
const ocrResultContainer = document.getElementById("ocrResultContainer");
const ocrScannedImg = document.getElementById("ocrScannedImg");
const ocrStatusBadge = document.getElementById("ocrStatusBadge");
const ocrExtractedText = document.getElementById("ocrExtractedText");
const ocrMatchedMed = document.getElementById("ocrMatchedMed");
const ocrArabicVoice = document.getElementById("ocrArabicVoice");
const ocrTimingInfo = document.getElementById("ocrTimingInfo");

// Trigger Key Elements & State
const currentKeyBadge = document.getElementById("currentKeyBadge");
const changeKeyBtn = document.getElementById("changeKeyBtn");
const anyKeyModeBtn = document.getElementById("anyKeyModeBtn");

let triggerKeyCode = localStorage.getItem("mediguide_trigger_code") || "Space";
let triggerKeyLabel = localStorage.getItem("mediguide_trigger_label") || "Space";
let isWaitingForNewKey = false;
let isScanningCamera = false;

function updateTriggerKeyUI() {
    if (currentKeyBadge) {
        currentKeyBadge.textContent = triggerKeyLabel;
        currentKeyBadge.classList.remove("listening");
    }
    if (scanCameraBtn && !isScanningCamera) {
        scanCameraBtn.textContent = `Capture Camera & Scan (${triggerKeyLabel})`;
    }
}
updateTriggerKeyUI();

if (changeKeyBtn) {
    changeKeyBtn.addEventListener("click", () => {
        isWaitingForNewKey = true;
        currentKeyBadge.textContent = "Press key...";
        currentKeyBadge.classList.add("listening");
        changeKeyBtn.blur();
    });
}

if (anyKeyModeBtn) {
    anyKeyModeBtn.addEventListener("click", () => {
        isWaitingForNewKey = false;
        triggerKeyCode = "ANY_KEY";
        triggerKeyLabel = "ANY KEY";
        localStorage.setItem("mediguide_trigger_code", triggerKeyCode);
        localStorage.setItem("mediguide_trigger_label", triggerKeyLabel);
        updateTriggerKeyUI();
        anyKeyModeBtn.blur();
    });
}

window.addEventListener("keydown", (event) => {
    const activeTag = document.activeElement ? document.activeElement.tagName.toLowerCase() : "";
    const isTypingInInput =
        activeTag === "input" || activeTag === "textarea" || activeTag === "select";

    if (isWaitingForNewKey) {
        event.preventDefault();
        isWaitingForNewKey = false;
        triggerKeyCode = event.code || event.key;
        triggerKeyLabel =
            event.code === "Space"
                ? "Space"
                : event.key.length === 1
                  ? event.key.toUpperCase()
                  : event.code;
        localStorage.setItem("mediguide_trigger_code", triggerKeyCode);
        localStorage.setItem("mediguide_trigger_label", triggerKeyLabel);
        updateTriggerKeyUI();
        return;
    }

    if (isTypingInInput) return;
    if (["Shift", "Control", "Alt", "Meta"].includes(event.key)) return;

    const matchedKey =
        triggerKeyCode === "ANY_KEY" ||
        event.code === triggerKeyCode ||
        event.key === triggerKeyCode;

    if (matchedKey) {
        event.preventDefault();
        triggerCameraCapture();
    }
});

/**
 * Registered Medications Table
 */
let loadedMedications = [];

async function loadMedications() {
    try {
        const response = await fetch(`${API_BASE}/medications`);
        const data = await response.json();

        if (data.mode && cloudStatusText && !cloudStatusText.dataset.hwActive) {
            cloudStatusText.textContent = data.mode;
        }

        const meds = data.medications || [];
        loadedMedications = meds;
        if (meds.length === 0) {
            medicationsTableBody.innerHTML = `
                <tr>
                    <td colspan="3" class="empty-row">No medications registered</td>
                </tr>
            `;
            return;
        }

        medicationsTableBody.innerHTML = meds
            .map(
                (med) => `
                <tr>
                    <td><strong>${escapeHtml(med.name)}</strong></td>
                    <td><span class="time-chip">${escapeHtml(med.scheduled_time)}</span></td>
                    <td>
                        <div class="action-btn-group">
                            <button class="btn-secondary" onclick="openEditMedicationModal(${med.id})">Edit</button>
                            <button class="btn-secondary" onclick="testMedicationReminder(${med.id})">Remind</button>
                            <button class="btn-danger" onclick="deleteMedication(${med.id})">Delete</button>
                        </div>
                    </td>
                </tr>
            `
            )
            .join("");
    } catch (err) {
        console.error("Failed to load medications:", err);
        medicationsTableBody.innerHTML = `
            <tr>
                <td colspan="3" class="empty-row">Connection error</td>
            </tr>
        `;
    }
}

/**
 * Edit Medication Modal
 */
const editMedModal = document.getElementById("editMedModal");
const editMedicationForm = document.getElementById("editMedicationForm");
const closeEditModalBtn = document.getElementById("closeEditModalBtn");
const cancelEditBtn = document.getElementById("cancelEditBtn");
const editFormFeedback = document.getElementById("editFormFeedback");

function closeEditMedicationModal() {
    if (editMedModal) editMedModal.style.display = "none";
    if (editFormFeedback) editFormFeedback.textContent = "";
}

function openEditMedicationModal(id) {
    const med = loadedMedications.find((m) => m.id === id);
    if (!med || !editMedModal) return;
    document.getElementById("editMedId").value = med.id;
    document.getElementById("editMedName").value = med.name || "";
    document.getElementById("editMedTime").value = med.scheduled_time || "";
    document.getElementById("editMedNotes").value = med.notes || "";
    editFormFeedback.textContent = "";
    editMedModal.style.display = "flex";
    document.getElementById("editMedName").focus();
}

if (closeEditModalBtn) closeEditModalBtn.addEventListener("click", closeEditMedicationModal);
if (cancelEditBtn) cancelEditBtn.addEventListener("click", closeEditMedicationModal);
if (editMedModal) {
    editMedModal.addEventListener("click", (e) => {
        if (e.target === editMedModal) closeEditMedicationModal();
    });
}

if (editMedicationForm) {
    editMedicationForm.addEventListener("submit", async (event) => {
        event.preventDefault();
        const id = document.getElementById("editMedId").value;
        const payload = {
            name: document.getElementById("editMedName").value.trim(),
            scheduled_time: document.getElementById("editMedTime").value.trim(),
            notes: document.getElementById("editMedNotes").value.trim(),
        };
        editFormFeedback.textContent = "Saving...";
        editFormFeedback.style.color = "#0b6b6e";
        try {
            const resp = await fetch(`${API_BASE}/medications/${id}`, {
                method: "PUT",
                headers: { "Content-Type": "application/json" },
                body: JSON.stringify(payload),
            });
            const data = await resp.json();
            if (!resp.ok) throw new Error(data.detail || "Update failed.");
            closeEditMedicationModal();
            await loadMedications();
            loadProjectMetrics();
        } catch (err) {
            editFormFeedback.textContent = err.message;
            editFormFeedback.style.color = "#991b1b";
        }
    });
}

/**
 * Response Classification Logs (Zero OCR Score)
 */
async function loadResponseLogs() {
    try {
        const response = await fetch(`${API_BASE}/response-logs`);
        const data = await response.json();
        const logs = data.logs || [];

        if (logs.length === 0) {
            logsTableBody.innerHTML = `
                <tr>
                    <td colspan="5" class="empty-row">No logs yet</td>
                </tr>
            `;
            return;
        }

        logsTableBody.innerHTML = logs
            .map((log) => {
                let badgeClass = "badge-none";
                if (log.classification === "On-time response") {
                    badgeClass = "badge-ontime";
                } else if (log.classification === "Late response") {
                    badgeClass = "badge-late";
                }

                const respondedDisplay = log.responded_at
                    ? new Date(log.responded_at).toLocaleTimeString([], {
                          hour: "2-digit",
                          minute: "2-digit",
                          second: "2-digit",
                      })
                    : "—";

                const delayDisplay =
                    log.delay_minutes !== null && log.delay_minutes !== undefined
                        ? `${Number(log.delay_minutes).toFixed(1)} min`
                        : "—";

                return `
                    <tr>
                        <td><strong>${escapeHtml(log.medication_name)}</strong></td>
                        <td><span class="time-chip">${escapeHtml(log.scheduled_time)}</span></td>
                        <td>${respondedDisplay}</td>
                        <td>${delayDisplay}</td>
                        <td><span class="badge ${badgeClass}">${escapeHtml(log.classification)}</span></td>
                    </tr>
                `;
            })
            .join("");
    } catch (err) {
        console.error("Failed to load logs:", err);
    }
}

/**
 * Plays real MP3 voice announcements in the browser via /api/tts (works for Arabic
 * and all languages on Windows/Mac/Mobile even when OS Arabic voices aren't installed),
 * with automatic Web Speech API fallback.
 */
let activeBrowserAudio = null;
async function speakAnnouncementsInBrowser(announcements) {
    if (!announcements || !announcements.length) return;
    // Skip browser playback when connected to local Python server (already speaking on Laptop + Pico W)
    if (API_BASE === LOCAL_ENGINE_API || window.location.hostname === "127.0.0.1" || window.location.hostname === "localhost") {
        return;
    }
    if (activeBrowserAudio) {
        try {
            activeBrowserAudio.pause();
            activeBrowserAudio = null;
        } catch (_) {}
    }
    for (const item of announcements) {
        const text = (item && item.text) ? String(item.text).trim() : "";
        if (!text) continue;
        const code = item.code || item.lang || "ar";
        const playedMp3 = await new Promise((resolve) => {
            try {
                const audioUrl = `${API_BASE}/tts?lang=${encodeURIComponent(code)}&text=${encodeURIComponent(text)}`;
                const audio = new Audio(audioUrl);
                activeBrowserAudio = audio;
                audio.onended = () => resolve(true);
                audio.onerror = () => resolve(false);
                const p = audio.play();
                if (p && typeof p.catch === "function") {
                    p.catch(() => resolve(false));
                }
            } catch (_) {
                resolve(false);
            }
        });
        if (!playedMp3 && "speechSynthesis" in window) {
            try {
                window.speechSynthesis.cancel();
                const langMap = { ar: "ar-SA", en: "en-US", fr: "fr-FR", es: "es-ES", de: "de-DE" };
                const utter = new SpeechSynthesisUtterance(text);
                utter.lang = langMap[code] || code;
                window.speechSynthesis.speak(utter);
            } catch (_) {}
        }
    }
}

function stripArabicScript(str) {
    return String(str || "")
        .replace(/[\u0600-\u06FF\u0750-\u077F\u08A0-\u08FF\uFB50-\uFDFF\uFE70-\uFEFF]+/g, " ")
        .replace(/\s+/g, " ")
        .trim();
}

function formatVoiceLinesEnglishOnly(anns, fallbackLabel) {
    if (!anns || !anns.length) return fallbackLabel || "Voice played";
    return anns
        .map((a) => {
            const cleanText = stripArabicScript(a.text || "");
            const hasArabic = /[\u0600-\u06FF]/.test(a.text || "");
            const display = hasArabic || !cleanText ? "Voice announcement played" : escapeHtml(cleanText);
            return `<div class="voice-line"><span class="voice-lang">${escapeHtml(a.label || "Voice")}</span>${display}</div>`;
        })
        .join("");
}

/**
 * Render Live Medication Box Scan Result (Zero OCR Scores, Zero Written Arabic)
 */
function renderOcrResult(result) {
    ocrResultContainer.style.display = "block";
    if (result.image_data_url) {
        ocrScannedImg.src = result.image_data_url;
    }
    ocrExtractedText.textContent = stripArabicScript(result.extracted_text) || "No text detected";

    if (result.matched && result.matched_medication) {
        ocrStatusBadge.textContent = "Verified Medication Match";
        ocrStatusBadge.className = "ocr-status-banner status-verified";
        ocrMatchedMed.innerHTML = `<strong>${escapeHtml(stripArabicScript(result.matched_medication.name))}</strong> · <span class="time-chip">${escapeHtml(result.matched_medication.scheduled_time)}</span>`;
    } else {
        ocrStatusBadge.textContent = "Medication Not Recognized — Please Try Again";
        ocrStatusBadge.className = "ocr-status-banner status-rejected";
        ocrMatchedMed.textContent = "Not matched";
    }

    const anns = result.announcements || [];
    ocrArabicVoice.innerHTML = formatVoiceLinesEnglishOnly(anns, "Voice announcement played");

    if (result.button_to_voice_seconds !== undefined) {
        const winText = result.time_window ? `${result.time_window} · ` : "";
        ocrTimingInfo.textContent =
            `${winText}${result.button_to_voice_seconds}s ` +
            `(Camera ${result.capture_seconds || 0}s · OCR ${result.ocr_seconds}s · Voice ${result.speech_seconds}s)`;
    } else {
        ocrTimingInfo.textContent = `${result.total_seconds || 0}s`;
    }

    loadResponseLogs();
    loadProjectMetrics();
}

/**
 * Lazy-loaded Browser OCR Engine (Tesseract.js CDN) for Cloud & Browser-Webcam fallback
 */
let tesseractPromise = null;
function loadBrowserOcrScript() {
    if (window.Tesseract) return Promise.resolve(window.Tesseract);
    if (tesseractPromise) return tesseractPromise;
    tesseractPromise = new Promise((resolve, reject) => {
        const s = document.createElement("script");
        s.src = "https://cdn.jsdelivr.net/npm/tesseract.js@5/dist/tesseract.min.js";
        s.onload = () => resolve(window.Tesseract);
        s.onerror = () => reject(new Error("Could not load browser OCR engine."));
        document.head.appendChild(s);
    });
    return tesseractPromise;
}

function preprocessCanvasForBoxOcr(srcCanvas) {
    const out = document.createElement("canvas");
    out.width = srcCanvas.width;
    out.height = srcCanvas.height;
    const ctx = out.getContext("2d");
    ctx.drawImage(srcCanvas, 0, 0);
    const imgData = ctx.getImageData(0, 0, out.width, out.height);
    const d = imgData.data;
    // Grayscale + gentle contrast boost so box lettering stands out cleanly from background
    for (let i = 0; i < d.length; i += 4) {
        const lum = 0.299 * d[i] + 0.587 * d[i + 1] + 0.114 * d[i + 2];
        const boosted = Math.max(0, Math.min(255, (lum - 128) * 1.35 + 128));
        d[i] = boosted;
        d[i + 1] = boosted;
        d[i + 2] = boosted;
    }
    ctx.putImageData(imgData, 0, 0);
    return out.toDataURL("image/jpeg", 0.9);
}

async function runBrowserOcrOnDataUrl(dataUrl, mode = "paper") {
    const t0 = performance.now();
    const Tesseract = await loadBrowserOcrScript();
    const langSpec = mode === "box" ? "eng" : "eng+ara";
    const res = await Tesseract.recognize(dataUrl, langSpec);
    const ocrSeconds = Number(((performance.now() - t0) / 1000).toFixed(3));
    const dataObj = (res && res.data) || {};

    if (mode === "box" && Array.isArray(dataObj.words) && dataObj.words.length > 0) {
        // Filter out low-confidence wall/room-background hallucinations
        const cleanWords = dataObj.words
            .filter((w) => (w.confidence || 0) >= 48)
            .map((w) => String(w.text || "").replace(/[^A-Za-z0-9.\-+]/g, "").trim())
            .filter((t) => /[A-Za-z]{2,}|\d+\s*(?:mg|g|ml)?/i.test(t) && t.length >= 2);
        const filteredText = cleanWords.join(" ").trim();
        return {
            fullText: filteredText,
            lines: filteredText ? [filteredText] : [],
            ocrSeconds,
        };
    }

    const fullText = dataObj.text || "";
    const lines = fullText
        .split(/\r?\n/)
        .map((l) => l.trim())
        .filter(Boolean);
    return { fullText, lines, ocrSeconds };
}

function nowWallClock() {
    const d = new Date();
    return [d.getHours(), d.getMinutes(), d.getSeconds()]
        .map((n) => String(n).padStart(2, "0"))
        .join(":");
}

/**
 * Browser Camera Modal (`getUserMedia`) for Cloud / Busy-OpenCV fallback
 */
const browserCameraModal = document.getElementById("browserCameraModal");
const browserCamVideo = document.getElementById("browserCamVideo");
const browserCamTitle = document.getElementById("browserCamTitle");
const browserCamStatus = document.getElementById("browserCamStatus");
const snapBrowserCamBtn = document.getElementById("snapBrowserCamBtn");
const closeBrowserCamBtn = document.getElementById("closeBrowserCamBtn");
const cancelBrowserCamBtn = document.getElementById("cancelBrowserCamBtn");
let activeMediaStream = null;
let browserCamMode = null; // "paper" | "box"

function closeBrowserCameraModal() {
    if (activeMediaStream) {
        activeMediaStream.getTracks().forEach((t) => t.stop());
        activeMediaStream = null;
    }
    if (browserCamVideo) browserCamVideo.srcObject = null;
    if (browserCameraModal) browserCameraModal.style.display = "none";
    if (browserCamStatus) browserCamStatus.textContent = "";
    browserCamMode = null;
}

if (closeBrowserCamBtn) closeBrowserCamBtn.addEventListener("click", closeBrowserCameraModal);
if (cancelBrowserCamBtn) cancelBrowserCamBtn.addEventListener("click", closeBrowserCameraModal);

async function openBrowserCameraModal(mode) {
    if (!navigator.mediaDevices || !navigator.mediaDevices.getUserMedia) {
        throw new Error("Camera access is not supported in this browser.");
    }
    browserCamMode = mode;
    browserCamTitle.textContent = mode === "paper" ? "Scan Paper Schedule" : "Scan Medication Box";
    browserCamStatus.textContent = "";
    snapBrowserCamBtn.disabled = false;
    snapBrowserCamBtn.textContent = "Capture & Scan";
    browserCameraModal.style.display = "flex";
    activeMediaStream = await navigator.mediaDevices.getUserMedia({
        video: { facingMode: "environment", width: { ideal: 1280 }, height: { ideal: 720 } },
        audio: false,
    });
    browserCamVideo.srcObject = activeMediaStream;
}

async function parseApiJson(resp) {
    const raw = await resp.text();
    try {
        return raw ? JSON.parse(raw) : {};
    } catch (_) {
        throw new Error(raw ? raw.slice(0, 140) : `Server error (${resp.status})`);
    }
}

if (snapBrowserCamBtn) {
    snapBrowserCamBtn.addEventListener("click", async () => {
        if (!browserCamVideo || !browserCamMode) return;
        const mode = browserCamMode;
        const startWall = nowWallClock();
        const tCap = performance.now();

        const canvas = document.createElement("canvas");
        canvas.width = browserCamVideo.videoWidth || 1280;
        canvas.height = browserCamVideo.videoHeight || 720;
        const ctx = canvas.getContext("2d");
        ctx.drawImage(browserCamVideo, 0, 0, canvas.width, canvas.height);
        const dataUrl = canvas.toDataURL("image/jpeg", 0.85);
        const capSeconds = Number(((performance.now() - tCap) / 1000).toFixed(3));

        snapBrowserCamBtn.disabled = true;
        snapBrowserCamBtn.textContent = "Scanning...";
        browserCamStatus.textContent =
            mode === "paper" ? "Extracting prescription & updating database..." : "Scanning medication box...";
        browserCamStatus.style.color = "#0b6b6e";

        try {
            const blob = await new Promise((resolve) => canvas.toBlob(resolve, "image/jpeg", 0.88));
            if (mode === "paper") {
                const fd = new FormData();
                fd.append("file", blob, "camera_prescription.jpg");
                const serverResp = await fetch(`${API_BASE}/schedule-scan-upload?auto_save=true`, {
                    method: "POST",
                    body: fd,
                });

                if (serverResp.ok) {
                    const serverData = await parseApiJson(serverResp);
                    closeBrowserCameraModal();
                    await renderPaperScanResponse(serverData);
                    return;
                }

                const { lines, ocrSeconds } = await runBrowserOcrOnDataUrl(dataUrl);
                const resp = await fetch(`${API_BASE}/schedule-parse-text`, {
                    method: "POST",
                    headers: { "Content-Type": "application/json" },
                    body: JSON.stringify({
                        lines,
                        image_data_url: dataUrl,
                        capture_seconds: capSeconds,
                        ocr_seconds: ocrSeconds,
                        start_time: startWall,
                    }),
                });
                const data = await parseApiJson(resp);
                if (!resp.ok) throw new Error(data.detail || "Paper parse failed.");
                closeBrowserCameraModal();
                await renderPaperScanResponse(data);
            } else {
                // First try local Python EasyOCR + Pico W Speaker (/api/ocr-scan-upload)
                const fd = new FormData();
                fd.append("file", blob, "camera_box.jpg");
                const langQuery = selectedLangs.length ? `?langs=${encodeURIComponent(selectedLangs.join(","))}` : "";
                const localResp = await fetch(`${API_BASE}/ocr-scan-upload${langQuery}`, {
                    method: "POST",
                    body: fd,
                });
                if (localResp.ok) {
                    const localData = await parseApiJson(localResp);
                    closeBrowserCameraModal();
                    renderOcrResult(localData);
                    return;
                }

                // Cloud fallback (Vercel HTTP 501): run clean English box OCR + /api/ocr-match-text
                const enhancedDataUrl = preprocessCanvasForBoxOcr(canvas);
                const { fullText, ocrSeconds } = await runBrowserOcrOnDataUrl(enhancedDataUrl, "box");
                const resp = await fetch(`${API_BASE}/ocr-match-text`, {
                    method: "POST",
                    headers: { "Content-Type": "application/json" },
                    body: JSON.stringify({
                        extracted_text: fullText,
                        image_data_url: dataUrl,
                        capture_seconds: capSeconds,
                        ocr_seconds: ocrSeconds,
                        start_time: startWall,
                        end_time: nowWallClock(),
                        client_medications: loadedMedications,
                        languages: selectedLangs,
                    }),
                });
                const data = await parseApiJson(resp);
                if (!resp.ok) throw new Error(data.detail || "Box verification failed.");
                closeBrowserCameraModal();
                renderOcrResult(data);
                speakAnnouncementsInBrowser(data.announcements);
            }
        } catch (err) {
            browserCamStatus.textContent = err.message;
            browserCamStatus.style.color = "#991b1b";
            snapBrowserCamBtn.disabled = false;
            snapBrowserCamBtn.textContent = "Capture & Scan";
        }
    });
}

/**
 * Live Box Camera Scan (Local Python OpenCV+EasyOCR first, Browser Camera fallback on Cloud)
 */
async function triggerCameraCapture() {
    if (isScanningCamera) return;
    isScanningCamera = true;
    scanCameraBtn.disabled = true;
    scanCameraBtn.textContent = "Scanning...";
    scanCameraBtn.blur();
    try {
        const langQuery = selectedLangs.length ? `?langs=${encodeURIComponent(selectedLangs.join(","))}` : "";
        const resp = await fetch(`${API_BASE}/ocr-scan-camera${langQuery}`, { method: "POST" });
        if (resp.status === 501 || resp.status === 500) {
            await openBrowserCameraModal("box");
            return;
        }
        const data = await resp.json();
        if (!resp.ok) throw new Error(data.detail || "Camera scan failed.");
        renderOcrResult(data);
    } catch (err) {
        alert(`Scan Error: ${err.message}`);
    } finally {
        isScanningCamera = false;
        scanCameraBtn.disabled = false;
        updateTriggerKeyUI();
    }
}

scanCameraBtn.addEventListener("click", triggerCameraCapture);

/**
 * Paper / Prescription Scanner -> Automatic Database Fill
 */
const scanPaperCameraBtn = document.getElementById("scanPaperCameraBtn");
const scanPaperUploadTriggerBtn = document.getElementById("scanPaperUploadTriggerBtn");
const paperImageInput = document.getElementById("paperImageInput");
const paperScanFeedback = document.getElementById("paperScanFeedback");
const paperScanResultBox = document.getElementById("paperScanResultBox");
const paperScanPreviewImg = document.getElementById("paperScanPreviewImg");
const paperScanEntriesList = document.getElementById("paperScanEntriesList");

async function renderPaperScanResponse(data) {
    if (!paperScanResultBox) return;
    if (data.image_data_url) {
        paperScanPreviewImg.src = data.image_data_url;
        paperScanResultBox.style.display = "block";
    }
    const entries = data.entries || [];

    if (!entries.length) {
        paperScanFeedback.textContent = "No medication text detected — hold paper closer in clear light.";
        paperScanFeedback.style.color = "#991b1b";
        paperScanEntriesList.innerHTML = "";
        return;
    }

    paperScanResultBox.style.display = "block";
    paperScanEntriesList.innerHTML = entries
        .map((e) => {
            const badge = e.saved
                ? `<span class="badge badge-ontime">Saved to Database</span>`
                : `<span class="badge badge-late">Captured</span>`;
            return `
                <div class="paper-entry-card">
                    <div class="paper-entry-row">
                        <strong>${escapeHtml(stripArabicScript(e.name))}</strong>
                        <span class="time-chip">${escapeHtml(e.scheduled_time || "09:00")}</span>
                        ${badge}
                    </div>
                </div>`;
        })
        .join("");

    // Populate form inputs with latest captured entry & refresh database table
    const latest = entries[0];
    if (latest) {
        document.getElementById("medName").value = stripArabicScript(latest.name || "");
        document.getElementById("medTime").value = latest.scheduled_time || "09:00";
        document.getElementById("medNotes").value = stripArabicScript(latest.notes || "");
    }

    paperScanFeedback.textContent = `Automatically added ${data.saved_count || entries.length} medication(s) to database.`;
    paperScanFeedback.style.color = "#065f46";
    await loadMedications();
    loadProjectMetrics();
}

if (scanPaperCameraBtn) {
    scanPaperCameraBtn.addEventListener("click", async () => {
        paperScanFeedback.textContent = "";
        // Prefer live camera viewfinder so user can frame & focus the doctor's paper before capture
        if (navigator.mediaDevices && navigator.mediaDevices.getUserMedia) {
            try {
                await openBrowserCameraModal("paper");
                return;
            } catch (_) {
                // Fall back to direct backend webcam capture if browser permission unavailable
            }
        }
        scanPaperCameraBtn.disabled = true;
        paperScanFeedback.textContent = "Scanning paper...";
        paperScanFeedback.style.color = "#0b6b6e";
        try {
            const resp = await fetch(`${API_BASE}/schedule-scan-camera?auto_save=true`, {
                method: "POST",
            });
            const data = await resp.json();
            if (!resp.ok) throw new Error(data.detail || "Paper scan failed.");
            await renderPaperScanResponse(data);
        } catch (err) {
            paperScanFeedback.textContent = err.message;
            paperScanFeedback.style.color = "#991b1b";
        } finally {
            scanPaperCameraBtn.disabled = false;
        }
    });
}

if (scanPaperUploadTriggerBtn && paperImageInput) {
    scanPaperUploadTriggerBtn.addEventListener("click", () => {
        paperImageInput.value = "";
        paperImageInput.click();
    });

    paperImageInput.addEventListener("change", async () => {
        if (!paperImageInput.files || paperImageInput.files.length === 0) return;
        const file = paperImageInput.files[0];
        const formData = new FormData();
        formData.append("file", file);

        scanPaperUploadTriggerBtn.disabled = true;
        paperScanFeedback.textContent = "Extracting & saving to database...";
        paperScanFeedback.style.color = "#0b6b6e";

        try {
            const resp = await fetch(`${API_BASE}/schedule-scan-upload?auto_save=true`, {
                method: "POST",
                body: formData,
            });

            if (resp.status === 501) {
                // Cloud mode: run in-browser bilingual OCR on the selected file and auto-save!
                const startWall = nowWallClock();
                const dataUrl = await new Promise((resolve, reject) => {
                    const reader = new FileReader();
                    reader.onload = () => resolve(reader.result);
                    reader.onerror = () => reject(new Error("Could not read image file."));
                    reader.readAsDataURL(file);
                });
                const { lines, ocrSeconds } = await runBrowserOcrOnDataUrl(dataUrl);
                const parseResp = await fetch(`${API_BASE}/schedule-parse-text`, {
                    method: "POST",
                    headers: { "Content-Type": "application/json" },
                    body: JSON.stringify({
                        lines,
                        image_data_url: dataUrl,
                        capture_seconds: 0.02,
                        ocr_seconds: ocrSeconds,
                        start_time: startWall,
                    }),
                });
                const parseData = await parseResp.json();
                if (!parseResp.ok) throw new Error(parseData.detail || "Paper parse failed.");
                await renderPaperScanResponse(parseData);
                return;
            }

            const data = await resp.json();
            if (!resp.ok) throw new Error(data.detail || "Paper upload failed.");
            await renderPaperScanResponse(data);
        } catch (err) {
            paperScanFeedback.textContent = err.message;
            paperScanFeedback.style.color = "#991b1b";
        } finally {
            scanPaperUploadTriggerBtn.disabled = false;
        }
    });
}

/**
 * Manual Medication Form Submit
 */
medicationForm.addEventListener("submit", async (event) => {
    event.preventDefault();
    formFeedback.textContent = "Saving...";
    formFeedback.style.color = "#0b6b6e";

    const payload = {
        name: document.getElementById("medName").value.trim(),
        scheduled_time: document.getElementById("medTime").value.trim(),
        notes: document.getElementById("medNotes").value.trim(),
    };

    try {
        const response = await fetch(`${API_BASE}/medications`, {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify(payload),
        });

        if (!response.ok) {
            const errData = await response.json();
            throw new Error(errData.detail || "Save failed.");
        }

        formFeedback.textContent = `Saved "${payload.name}" (${payload.scheduled_time}).`;
        formFeedback.style.color = "#065f46";
        medicationForm.reset();
        await loadMedications();
    } catch (err) {
        formFeedback.textContent = err.message;
        formFeedback.style.color = "#991b1b";
    }
});

async function deleteMedication(id) {
    try {
        await fetch(`${API_BASE}/medications/${id}`, { method: "DELETE" });
        await loadMedications();
    } catch (err) {
        console.error("Error deleting medication:", err);
    }
}

function escapeHtml(str) {
    return String(str || "")
        .replace(/&/g, "&amp;")
        .replace(/</g, "&lt;")
        .replace(/>/g, "&gt;")
        .replace(/"/g, "&quot;");
}

refreshMedsBtn.addEventListener("click", loadMedications);
refreshLogsBtn.addEventListener("click", loadResponseLogs);

/**
 * Voice Languages Selector
 */
const langCheckboxList = document.getElementById("langCheckboxList");
const saveLangBtn = document.getElementById("saveLangBtn");
const multiLangToggleBtn = document.getElementById("multiLangToggleBtn");
const langFeedback = document.getElementById("langFeedback");
let availableLangs = [];
let selectedLangs = [];
let multiLangMode = localStorage.getItem("mediguide_multi_lang") === "1";

if (multiLangToggleBtn) {
    multiLangToggleBtn.textContent = multiLangMode ? "Multi-Select: On" : "Multi-Select: Off";
    multiLangToggleBtn.addEventListener("click", () => {
        multiLangMode = !multiLangMode;
        localStorage.setItem("mediguide_multi_lang", multiLangMode ? "1" : "0");
        multiLangToggleBtn.textContent = multiLangMode ? "Multi-Select: On" : "Multi-Select: Off";
        if (!multiLangMode && selectedLangs.length > 1) {
            selectedLangs = [selectedLangs[selectedLangs.length - 1]];
            persistSelectedLanguages();
        } else {
            renderLanguages();
        }
    });
}

async function persistSelectedLanguages() {
    if (selectedLangs.length === 0) {
        langFeedback.textContent = "Select at least one language.";
        langFeedback.style.color = "#991b1b";
        return;
    }
    localStorage.setItem("mediguide_voice_langs", JSON.stringify(selectedLangs));
    try {
        const resp = await fetch(`${API_BASE}/voice-languages`, {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ languages: selectedLangs }),
        });
        const data = await resp.json();
        if (!resp.ok) throw new Error(data.detail || "Save failed");
        selectedLangs = data.selected;
        localStorage.setItem("mediguide_voice_langs", JSON.stringify(selectedLangs));
        // Always sync local Pico W server (zero-preflight GET works even from https:// Vercel)
        if (API_BASE !== LOCAL_ENGINE_API) {
            const q = encodeURIComponent(selectedLangs.join(","));
            fetch(`${LOCAL_ENGINE_API}/voice-languages/set?langs=${q}`, { mode: "no-cors" }).catch(() => {});
            fetch(`http://localhost:8000/api/voice-languages/set?langs=${q}`, { mode: "no-cors" }).catch(() => {});
        }
        renderLanguages();
        const activeNames = selectedLangs
            .map((c) => (availableLangs.find((l) => l.code === c) || {}).label || c)
            .join(" → ");
        langFeedback.textContent = `Active voice: ${activeNames}`;
        langFeedback.style.color = "#065f46";
    } catch (err) {
        langFeedback.textContent = err.message;
        langFeedback.style.color = "#991b1b";
    }
}

function renderLanguages() {
    langCheckboxList.innerHTML = availableLangs
        .map((l) => {
            const idx = selectedLangs.indexOf(l.code);
            const checked = idx !== -1;
            const inputType = multiLangMode ? "checkbox" : "radio";
            const badgeHtml = checked && multiLangMode ? `<span class="order-num">${idx + 1}</span>` : "";
            return `
                <label class="lang-option ${checked ? "checked" : ""}">
                    <input type="${inputType}" name="voice_lang_choice" data-code="${l.code}" ${checked ? "checked" : ""} />
                    <span>${escapeHtml(l.label)}</span>
                    ${badgeHtml}
                </label>`;
        })
        .join("");

    langCheckboxList.querySelectorAll("input").forEach((inp) => {
        inp.addEventListener("change", () => {
            const code = inp.dataset.code;
            if (!multiLangMode) {
                selectedLangs = [code];
                persistSelectedLanguages();
                return;
            }
            if (inp.checked) {
                if (!selectedLangs.includes(code)) selectedLangs.push(code);
            } else {
                if (selectedLangs.length === 1 && selectedLangs[0] === code) {
                    inp.checked = true;
                    langFeedback.textContent = "At least one voice language must stay active.";
                    langFeedback.style.color = "#854d0e";
                    return;
                }
                selectedLangs = selectedLangs.filter((c) => c !== code);
            }
            persistSelectedLanguages();
        });
    });
}

async function loadLanguages() {
    try {
        const resp = await fetch(`${API_BASE}/voice-languages`);
        const data = await resp.json();
        availableLangs = data.available || [];
        const localSaved = localStorage.getItem("mediguide_voice_langs");
        let initial = data.selected || [];
        if (localSaved) {
            try {
                const parsed = JSON.parse(localSaved);
                if (Array.isArray(parsed) && parsed.length > 0) {
                    initial = parsed;
                }
            } catch (_) {}
        }
        if (!multiLangMode && initial.length > 1) {
            initial = [initial[initial.length - 1]];
        }
        selectedLangs = initial;
        localStorage.setItem("mediguide_voice_langs", JSON.stringify(selectedLangs));
        renderLanguages();
        const activeNames = selectedLangs
            .map((c) => (availableLangs.find((l) => l.code === c) || {}).label || c)
            .join(" → ");
        if (activeNames && langFeedback) {
            langFeedback.textContent = `Active voice: ${activeNames}`;
            langFeedback.style.color = "#065f46";
        }
        fetch(`${API_BASE}/voice-languages`, {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ languages: selectedLangs }),
        }).catch(() => {});
    } catch (_) {
        langCheckboxList.textContent = "Unavailable";
    }
}

saveLangBtn.addEventListener("click", persistSelectedLanguages);

loadLanguages();

/**
 * Section 5: Time Response & Time Drift (Zero OCR Scores)
 */
const resetTelemetryBtn = document.getElementById("resetTelemetryBtn");
const refreshMetricsBtn = document.getElementById("refreshMetricsBtn");
const telemetryTableBody = document.getElementById("telemetryTableBody");
const m1Value = document.getElementById("m1Value");
const m1Sub = document.getElementById("m1Sub");
const m2Value = document.getElementById("m2Value");
const m2Sub = document.getElementById("m2Sub");

function renderProjectMetrics(data) {
    const m1 = data.metric_1_response_time || {};
    const m2 = data.metric_2_reminder_drift || data.metric_6_reminder_drift || {};

    if (m1.total_scans > 0 && m1.latest_seconds !== null) {
        m1Value.textContent = `${m1.latest_seconds}s`;
        m1Value.style.color = m1.latest_seconds <= m1.target_seconds ? "#0b6b6e" : "#b45309";
        const winStr =
            m1.latest_window_str ||
            `Start: ${m1.latest_start_time || "--:--:--"} to ${m1.latest_end_time || "--:--:--"}`;
        m1Sub.innerHTML =
            `<span class="timing-window-pill">${escapeHtml(winStr)}</span>` +
            `<div class="telemetry-stats-line">Avg <strong>${m1.average_seconds}s</strong> · Min ${m1.min_seconds}s · Cam ${m1.avg_capture_seconds}s · OCR ${m1.avg_ocr_seconds}s · Voice ${m1.avg_speech_seconds}s</div>`;
    } else {
        m1Value.textContent = "Ready";
        m1Value.style.color = "#0b6b6e";
        m1Sub.innerHTML = `<span class="timing-window-pill">Start: --:--:-- to --:--:--</span>`;
    }

    const driftSec = m2.measured_reminder_drift_seconds ?? 0;
    const driftMin = m2.measured_reminder_drift_minutes ?? 0;
    const remWin = m2.reminder_window_str || "Start: --:--:00 to --:--:--";
    m2Value.textContent = `±${driftMin} min (${driftSec}s)`;
    m2Value.style.color = m2.meets_reminder_requirement !== false ? "#0b6b6e" : "#991b1b";
    m2Sub.innerHTML = `<span class="timing-window-pill">${escapeHtml(remWin)}</span>`;

    if (telemetryTableBody) {
        const scans = m1.recent_scans || [];
        if (!scans.length) {
            telemetryTableBody.innerHTML = `
                <tr>
                    <td colspan="6" class="empty-row">No timings recorded</td>
                </tr>`;
        } else {
            telemetryTableBody.innerHTML = scans
                .map((s) => {
                    const win =
                        s.time_window ||
                        `Start: ${s.start_time || "--:--:--"} to ${s.end_time || "--:--:--"}`;
                    const dur = Number(s.button_to_voice_seconds || 0).toFixed(3);
                    const badgeCls =
                        Number(s.button_to_voice_seconds) <= (m1.target_seconds || 5.0)
                            ? "badge-ontime"
                            : "badge-late";
                    const resultLabel = s.matched
                        ? `<span class="badge badge-ontime">${escapeHtml(s.matched_medication || "Matched")}</span>`
                        : `<span class="badge badge-none">Unrecognized</span>`;
                    return `
                        <tr>
                            <td><code>#${s.id}</code></td>
                            <td>${escapeHtml(s.trigger_source || "")}</td>
                            <td><span class="timing-window-pill">${escapeHtml(win)}</span></td>
                            <td><span class="badge ${badgeCls}">${dur}s</span></td>
                            <td>Cam ${s.capture_seconds}s · OCR ${s.ocr_seconds}s · Voice ${s.speech_seconds}s</td>
                            <td>${resultLabel}</td>
                        </tr>`;
                })
                .join("");
        }
    }
}

async function loadProjectMetrics() {
    try {
        const resp = await fetch(`${API_BASE}/metrics`);
        if (!resp.ok) return;
        const data = await resp.json();
        renderProjectMetrics(data);
    } catch (err) {
        console.error("Failed to load metrics:", err);
    }
}

if (resetTelemetryBtn) {
    resetTelemetryBtn.addEventListener("click", async () => {
        await fetch(`${API_BASE}/telemetry`, { method: "DELETE" });
        await loadProjectMetrics();
    });
}

if (refreshMetricsBtn) {
    refreshMetricsBtn.addEventListener("click", () => loadProjectMetrics());
}

/**
 * Live Scheduled Medication Reminders & Pico W Status Polling
 */
let lastPicoScanSeq = -1;
let lastReminderSeq = -1;

const liveReminderBanner = document.getElementById("liveReminderBanner");
const reminderHeadline = document.getElementById("reminderHeadline");
const reminderTimeBadge = document.getElementById("reminderTimeBadge");
const reminderSpokenBox = document.getElementById("reminderSpokenBox");
const reminderScanNowBtn = document.getElementById("reminderScanNowBtn");
const dismissReminderBtn = document.getElementById("dismissReminderBtn");

if (dismissReminderBtn && liveReminderBanner) {
    dismissReminderBtn.addEventListener("click", () => {
        liveReminderBanner.style.display = "none";
    });
}

if (reminderScanNowBtn) {
    reminderScanNowBtn.addEventListener("click", () => {
        triggerCameraCapture();
    });
}

function renderLiveReminder(rem) {
    if (!rem || !liveReminderBanner) return;
    const medName = stripArabicScript(
        rem.medication_name || (rem.medication && rem.medication.name) || "Medication"
    );

    reminderHeadline.textContent = `Time for ${medName}`;
    reminderTimeBadge.textContent = `${rem.scheduled_time || ""} → ${rem.triggered_at || ""}`;

    const anns = rem.announcements || [];
    reminderSpokenBox.innerHTML = formatVoiceLinesEnglishOnly(anns, "Voice reminder played");

    liveReminderBanner.style.display = "block";
    liveReminderBanner.scrollIntoView({ behavior: "smooth", block: "nearest" });
}

async function testMedicationReminder(id) {
    try {
        const langParam = selectedLangs.length ? `?langs=${encodeURIComponent(selectedLangs.join(","))}` : "";
        const resp = await fetch(`${API_BASE}/reminders/test/${id}${langParam}`, { method: "POST" });
        const data = await resp.json();
        if (resp.ok && data.reminder) {
            lastReminderSeq = data.reminder.reminder_seq;
            renderLiveReminder(data.reminder);
            if (data.reminder.announcements) {
                speakAnnouncementsInBrowser(data.reminder.announcements);
            }
        }
    } catch (err) {
        console.error("Error testing medication reminder:", err);
    }
}

async function pollPicoHardwareStatus() {
    try {
        const resp = await fetch(`${API_BASE}/pico-status`);
        if (!resp.ok) return;
        const data = await resp.json();

        const pico = data.pico || {};
        const spkLabel = data.speaker_mode || "Pico W I2S Speaker";
        if (pico.wifi_connected && pico.wifi_ip) {
            cloudStatusText.dataset.hwActive = "1";
            cloudStatusText.textContent = `Pico W (${pico.wifi_ip}) · ${spkLabel}`;
        } else if (pico.usb_connected && pico.usb_port) {
            cloudStatusText.dataset.hwActive = "1";
            cloudStatusText.textContent = `Pico W (${pico.usb_port}) · ${spkLabel}`;
        } else if (data.speaker_mode === "Vercel Cloud Portal") {
            cloudStatusText.textContent = "Cloud Connected";
        } else {
            cloudStatusText.textContent = `${spkLabel} · Pico W Standby`;
        }

        const rSeq = data.reminder_seq || 0;
        if (lastReminderSeq === -1) {
            lastReminderSeq = rSeq;
            if (
                data.last_reminder &&
                data.last_reminder.triggered_epoch &&
                Date.now() / 1000 - data.last_reminder.triggered_epoch <= 120
            ) {
                renderLiveReminder(data.last_reminder);
            }
        } else if (rSeq > lastReminderSeq && data.last_reminder) {
            lastReminderSeq = rSeq;
            renderLiveReminder(data.last_reminder);
        }

        if (data.in_progress && !isScanningCamera && scanCameraBtn) {
            scanCameraBtn.disabled = true;
            scanCameraBtn.textContent = "Pico W Pushbutton Scanning...";
        } else if (!data.in_progress && !isScanningCamera && scanCameraBtn) {
            scanCameraBtn.disabled = false;
            updateTriggerKeyUI();
        }

        if (lastPicoScanSeq === -1) {
            lastPicoScanSeq = data.scan_seq || 0;
            if (data.last_scan) {
                renderOcrResult(data.last_scan);
            }
            return;
        }

        if (data.scan_seq > lastPicoScanSeq && data.last_scan) {
            lastPicoScanSeq = data.scan_seq;
            renderOcrResult(data.last_scan);
            ocrResultContainer.scrollIntoView({ behavior: "smooth", block: "nearest" });
        }
    } catch (_) {}
}

loadMedications();
loadResponseLogs();
loadProjectMetrics();
pollPicoHardwareStatus();

setInterval(pollPicoHardwareStatus, 1000);
setInterval(() => {
    probeLocalHardwareEngine();
    loadMedications();
    loadResponseLogs();
    loadProjectMetrics();
}, 5000);
