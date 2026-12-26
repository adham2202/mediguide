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

// Live Pico W Scanner Output Elements (Hardware Trigger Only)
const picoScannerStatus = document.getElementById("picoScannerStatus");
const ocrResultContainer = document.getElementById("ocrResultContainer");
const ocrScannedImg = document.getElementById("ocrScannedImg");
const ocrStatusBadge = document.getElementById("ocrStatusBadge");
const ocrExtractedText = document.getElementById("ocrExtractedText");
const ocrMatchedMed = document.getElementById("ocrMatchedMed");
const ocrArabicVoice = document.getElementById("ocrArabicVoice");
const ocrTimingInfo = document.getElementById("ocrTimingInfo");

/**
 * Registered Medications Table
 */
let loadedMedications = [];

function renderMedicationsTable(meds) {
    loadedMedications = meds || [];
    if (loadedMedications.length === 0) {
        medicationsTableBody.innerHTML = `
            <tr>
                <td colspan="3" class="empty-row">No medications registered</td>
            </tr>
        `;
        return;
    }

    medicationsTableBody.innerHTML = loadedMedications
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
}

async function loadMedications() {
    try {
        const response = await fetch(`${API_BASE}/medications`);
        const data = await response.json();

        if (data.mode && cloudStatusText && !cloudStatusText.dataset.hwActive) {
            cloudStatusText.textContent = data.mode;
        }

        renderMedicationsTable(data.medications || []);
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

    if (result.wrong_medication) {
        const exp = result.expected_medication || {};
        const scanned = result.matched_medication || {};
        ocrStatusBadge.textContent = "Wrong Medication for Current Time — Please Scan Again";
        ocrStatusBadge.className = "ocr-status-banner status-rejected";
        ocrMatchedMed.innerHTML =
            `Scanned: <strong>${escapeHtml(stripArabicScript(scanned.name || "Unknown"))}</strong> · ` +
            `Due Now: <strong>${escapeHtml(stripArabicScript(exp.name || "Scheduled Medication"))}</strong> ` +
            `<span class="time-chip">${escapeHtml(exp.scheduled_time || "")}</span>`;
    } else if (result.unregistered_medication && result.detected_medication) {
        const detName = stripArabicScript(result.detected_medication.name || "") || result.detected_medication.name || "Medication";
        ocrStatusBadge.textContent = "Unregistered Medication — Not in Database";
        ocrStatusBadge.className = "ocr-status-banner status-rejected";
        ocrMatchedMed.innerHTML = `<strong>${escapeHtml(detName)}</strong> · Not registered in caregiver schedule`;
    } else if (result.matched && result.matched_medication) {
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
const dismissReminderBtn = document.getElementById("dismissReminderBtn");

if (dismissReminderBtn && liveReminderBanner) {
    dismissReminderBtn.addEventListener("click", () => {
        liveReminderBanner.style.display = "none";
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

        if (picoScannerStatus) {
            if (data.in_progress) {
                picoScannerStatus.textContent = "Pico W Pushbutton Scanning — Capturing camera & verifying medication...";
                picoScannerStatus.style.color = "#b45309";
            } else {
                picoScannerStatus.textContent = "Hardware Trigger Only — Press the Raspberry Pi Pico W button to scan a medication box.";
                picoScannerStatus.style.color = "#0b6b6e";
            }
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
