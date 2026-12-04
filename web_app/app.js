/**
 * ============================================================================
 * MediGuide - Phase 2 & 4: Caregiver Web App & Live OCR Verifier (app.js)
 * ============================================================================
 */

// Uses relative /api on both http://127.0.0.1:8000 and Vercel deployments; falls back to localhost when opened via file://
const API_BASE =
    window.location.protocol === "file:"
        ? "http://127.0.0.1:8000/api"
        : "/api";

const medicationForm = document.getElementById("medicationForm");
const medicationsTableBody = document.getElementById("medicationsTableBody");
const logsTableBody = document.getElementById("logsTableBody");
const formFeedback = document.getElementById("formFeedback");
const refreshMedsBtn = document.getElementById("refreshMedsBtn");
const refreshLogsBtn = document.getElementById("refreshLogsBtn");
const cloudStatusText = document.getElementById("cloudStatusText");

// Live OCR Verifier Elements
const scanCameraBtn = document.getElementById("scanCameraBtn");
const scanUploadBtn = document.getElementById("scanUploadBtn");
const boxImageInput = document.getElementById("boxImageInput");
const ocrResultContainer = document.getElementById("ocrResultContainer");
const ocrScannedImg = document.getElementById("ocrScannedImg");
const ocrStatusBadge = document.getElementById("ocrStatusBadge");
const ocrExtractedText = document.getElementById("ocrExtractedText");
const ocrConfidenceScore = document.getElementById("ocrConfidenceScore");
const ocrMatchedMed = document.getElementById("ocrMatchedMed");
const ocrArabicVoice = document.getElementById("ocrArabicVoice");
const ocrTimingInfo = document.getElementById("ocrTimingInfo");
const ocrAllScoresList = document.getElementById("ocrAllScoresList");

// Custom Trigger Key Elements & State
const currentKeyBadge = document.getElementById("currentKeyBadge");
const changeKeyBtn = document.getElementById("changeKeyBtn");
const anyKeyModeBtn = document.getElementById("anyKeyModeBtn");

// Load saved trigger key from localStorage (defaults to "Space" / " ")
let triggerKeyCode = localStorage.getItem("mediguide_trigger_code") || "Space";
let triggerKeyLabel = localStorage.getItem("mediguide_trigger_label") || "Space";
let isWaitingForNewKey = false;
let isScanningCamera = false;

function updateTriggerKeyUI() {
    if ( currentKeyBadge ) {
        currentKeyBadge.textContent = triggerKeyLabel;
        currentKeyBadge.classList.remove("listening");
    }
    if ( scanCameraBtn && !isScanningCamera ) {
        scanCameraBtn.textContent = `Capture from Laptop Camera & Run OCR (or Press ${triggerKeyLabel})`;
    }
}
updateTriggerKeyUI();

/**
 * Click "Choose Any Key..." then press any key on the keyboard to bind it.
 */
if (changeKeyBtn) {
    changeKeyBtn.addEventListener("click", () => {
        isWaitingForNewKey = true;
        currentKeyBadge.textContent = "Press any key now...";
        currentKeyBadge.classList.add("listening");
        changeKeyBtn.blur();
    });
}

/**
 * Click "Use 'Any Key' Mode" so pressing ANY key on the keyboard captures.
 */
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

/**
 * Global Keyboard Listener:
 *   1. If waiting to record a custom key, binds that key.
 *   2. If user is typing inside an <input> box, ignores shortcut so typing works normally.
 *   3. Otherwise, pressing the chosen key (or ANY key in "ANY_KEY" mode) triggers
 *      the Laptop Camera Capture & OCR immediately!
 */
window.addEventListener("keydown", (event) => {
    const activeTag = document.activeElement ? document.activeElement.tagName.toLowerCase() : "";
    const isTypingInInput =
        activeTag === "input" || activeTag === "textarea" || activeTag === "select";

    // Mode 1: Recording a new custom trigger key
    if (isWaitingForNewKey) {
        event.preventDefault();
        isWaitingForNewKey = false;
        triggerKeyCode = event.code || event.key;
        triggerKeyLabel = event.code === "Space" ? "Space" : (event.key.length === 1 ? event.key.toUpperCase() : event.code);
        localStorage.setItem("mediguide_trigger_code", triggerKeyCode);
        localStorage.setItem("mediguide_trigger_label", triggerKeyLabel);
        updateTriggerKeyUI();
        return;
    }

    // Do not fire camera capture while user is typing in the form inputs
    if (isTypingInInput) {
        return;
    }

    // Ignore pure modifier keys when in ANY_KEY mode
    if (["Shift", "Control", "Alt", "Meta"].includes(event.key)) {
        return;
    }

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
 * Fetches all registered medications from the Cloud Database API.
 */
let loadedMedications = [];

async function loadMedications() {
    try {
        const response = await fetch(`${API_BASE}/medications`);
        const data = await response.json();

        if (data.mode) {
            cloudStatusText.textContent = data.mode;
        }

        const meds = data.medications || [];
        loadedMedications = meds;
        if (meds.length === 0) {
            medicationsTableBody.innerHTML = `
                <tr>
                    <td colspan="4" class="empty-row">No medications registered yet. Add one on the left.</td>
                </tr>
            `;
            return;
        }

        medicationsTableBody.innerHTML = meds
            .map(
                (med) => `
                <tr>
                    <td><strong>${escapeHtml(med.name)}</strong></td>
                    <td dir="rtl">${escapeHtml(med.arabic_name || med.name)}</td>
                    <td><code>${escapeHtml(med.scheduled_time)}</code></td>
                    <td>
                        <div class="action-btn-group">
                            <button class="btn-secondary" onclick="openEditMedicationModal(${med.id})" title="Edit medicine name, Arabic name, time, or notes">
                                ✏️ Edit
                            </button>
                            <button class="btn-secondary" onclick="testMedicationReminder(${med.id})" title="Test reminder alert &amp; laptop voice now">
                                🔔 Remind
                            </button>
                            <button class="btn-danger" onclick="deleteMedication(${med.id})">
                                Delete
                            </button>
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
                <td colspan="4" class="empty-row">Error connecting to MediGuide Cloud API.</td>
            </tr>
        `;
    }
}

/**
 * Edit Medication Modal logic
 */
const editMedModal = document.getElementById("editMedModal");
const editMedicationForm = document.getElementById("editMedicationForm");
const closeEditModalBtn = document.getElementById("closeEditModalBtn");
const cancelEditBtn = document.getElementById("cancelEditBtn");
const editFormFeedback = document.getElementById("editFormFeedback");

function closeEditMedicationModal() {
    if (editMedModal) {
        editMedModal.style.display = "none";
    }
    if (editFormFeedback) {
        editFormFeedback.textContent = "";
    }
}

function openEditMedicationModal(id) {
    const med = loadedMedications.find((m) => m.id === id);
    if (!med || !editMedModal) return;
    document.getElementById("editMedId").value = med.id;
    document.getElementById("editMedName").value = med.name || "";
    document.getElementById("editMedArabicName").value = med.arabic_name || med.name || "";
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
            arabic_name: document.getElementById("editMedArabicName").value.trim(),
            scheduled_time: document.getElementById("editMedTime").value.trim(),
            notes: document.getElementById("editMedNotes").value.trim(),
        };
        editFormFeedback.textContent = "Saving changes...";
        editFormFeedback.style.color = "#0f52ba";
        try {
            const resp = await fetch(`${API_BASE}/medications/${id}`, {
                method: "PUT",
                headers: { "Content-Type": "application/json" },
                body: JSON.stringify(payload),
            });
            const data = await resp.json();
            if (!resp.ok) {
                throw new Error(data.detail || "Failed to update medication.");
            }
            closeEditMedicationModal();
            await loadMedications();
            loadProjectMetrics(false);
        } catch (err) {
            editFormFeedback.textContent = `Error: ${err.message}`;
            editFormFeedback.style.color = "#b42318";
        }
    });
}

/**
 * Fetches response classification logs from the Cloud Database API.
 */
async function loadResponseLogs() {
    try {
        const response = await fetch(`${API_BASE}/response-logs`);
        const data = await response.json();
        const logs = data.logs || [];

        if (logs.length === 0) {
            logsTableBody.innerHTML = `
                <tr>
                    <td colspan="6" class="empty-row">No user responses logged yet.</td>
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

                const ocrDisplay =
                    log.ocr_confidence && Number(log.ocr_confidence) > 0
                        ? `${Number(log.ocr_confidence).toFixed(1)}%`
                        : "—";

                return `
                    <tr>
                        <td><strong>${escapeHtml(log.medication_name)}</strong></td>
                        <td><code>${escapeHtml(log.scheduled_time)}</code></td>
                        <td>${respondedDisplay}</td>
                        <td>${delayDisplay}</td>
                        <td>${ocrDisplay}</td>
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
 * Renders the detailed OCR inspection result in Section 3.
 */
function renderOcrResult(result) {
    ocrResultContainer.style.display = "block";
    ocrScannedImg.src = result.image_data_url || "";
    ocrExtractedText.textContent =
        result.extracted_text || "(No legible text detected in frame)";
    ocrConfidenceScore.innerHTML = `<strong>${Number(result.confidence).toFixed(2)}%</strong>`;

    if (result.matched && result.matched_medication) {
        ocrStatusBadge.textContent = `VERIFIED MATCH (Confidence ${result.confidence}% >= 80.0% Threshold)`;
        ocrStatusBadge.style.backgroundColor = "#e6f6ec";
        ocrStatusBadge.style.color = "#0d6832";
        ocrMatchedMed.innerHTML = `<strong>${escapeHtml(result.matched_medication.name)}</strong> (${escapeHtml(result.matched_medication.arabic_name)}) @ <code>${escapeHtml(result.matched_medication.scheduled_time)}</code>`;
    } else {
        ocrStatusBadge.textContent = `UNCERTAIN / REJECTED (Highest Score ${result.confidence}% < 80.0% Threshold) — User Asked to Retry`;
        ocrStatusBadge.style.backgroundColor = "#fde8e8";
        ocrStatusBadge.style.color = "#b42318";
        ocrMatchedMed.textContent = "None (Safety Guardrail blocked unverified announcement)";
    }

    const anns = result.announcements || [];
    if (anns.length) {
        ocrArabicVoice.innerHTML = anns
            .map(
                (a) =>
                    `<div class="voice-line" dir="auto"><span class="voice-lang">${escapeHtml(a.label)}</span>${escapeHtml(a.text)}</div>`
            )
            .join("");
    } else {
        ocrArabicVoice.textContent = result.arabic_announcement || "";
    }
    if (result.button_to_voice_seconds !== undefined) {
        const targetText = result.meets_5s_target ? "✅ ≤ 5.0s Target" : "⚠️ > 5.0s";
        const winText = result.time_window
            ? `${result.time_window} | `
            : "";
        ocrTimingInfo.textContent =
            `${winText}Elapsed: ${result.button_to_voice_seconds}s ` +
            `(Camera: ${result.capture_seconds || 0}s | OCR: ${result.ocr_seconds}s | Voice: ${result.speech_seconds}s) [${targetText}]`;
    } else {
        ocrTimingInfo.textContent = `OCR Extraction: ${result.ocr_seconds}s | Total End-to-End: ${result.total_seconds}s`;
    }

    const allScores = result.all_scores || [];
    ocrAllScoresList.innerHTML = allScores
        .map(
            (item) =>
                `<li><strong>${escapeHtml(item.name)}</strong>: <code>${Number(item.score).toFixed(2)}%</code> ${
                    item.score >= 80 ? "✅ (>= 80%)" : "❌ (< 80%)"
                }</li>`
        )
        .join("");

    loadResponseLogs();
    loadProjectMetrics(false);
}

/**
 * Option A: Capture live frame from Laptop Camera and run EasyOCR
 */
async function triggerCameraCapture() {
    if (isScanningCamera) {
        return;
    }
    isScanningCamera = true;
    scanCameraBtn.disabled = true;
    scanCameraBtn.textContent = "Capturing from Camera & Running EasyOCR...";
    scanCameraBtn.blur();
    try {
        const resp = await fetch(`${API_BASE}/ocr-scan-camera`, {
            method: "POST",
        });
        const data = await resp.json();
        if (!resp.ok) {
            throw new Error(data.detail || "Camera scan failed.");
        }
        renderOcrResult(data);
    } catch (err) {
        alert(`Camera OCR Error: ${err.message}`);
    } finally {
        isScanningCamera = false;
        scanCameraBtn.disabled = false;
        updateTriggerKeyUI();
    }
}

scanCameraBtn.addEventListener("click", triggerCameraCapture);

/**
 * Option B: Upload an image of a medication box and run EasyOCR
 */
scanUploadBtn.addEventListener("click", async () => {
    if (!boxImageInput.files || boxImageInput.files.length === 0) {
        alert("Please select an image file of a medication box first.");
        return;
    }
    const file = boxImageInput.files[0];
    const formData = new FormData();
    formData.append("file", file);

    scanUploadBtn.disabled = true;
    scanUploadBtn.textContent = "Running EasyOCR on Uploaded Photo...";
    try {
        const resp = await fetch(`${API_BASE}/ocr-scan-upload`, {
            method: "POST",
            body: formData,
        });
        const data = await resp.json();
        if (!resp.ok) {
            throw new Error(data.detail || "Uploaded image OCR failed.");
        }
        renderOcrResult(data);
    } catch (err) {
        alert(`Upload OCR Error: ${err.message}`);
    } finally {
        scanUploadBtn.disabled = false;
        scanUploadBtn.textContent = "Run OCR on Uploaded Photo";
    }
});

/**
 * Paper / Prescription Schedule Scanner (English & Arabic Auto-Capture)
 */
const scanPaperCameraBtn = document.getElementById("scanPaperCameraBtn");
const scanPaperUploadBtn = document.getElementById("scanPaperUploadBtn");
const paperImageInput = document.getElementById("paperImageInput");
const paperAutoSaveCheckbox = document.getElementById("paperAutoSaveCheckbox");
const paperScanFeedback = document.getElementById("paperScanFeedback");
const paperScanResultBox = document.getElementById("paperScanResultBox");
const paperScanPreviewImg = document.getElementById("paperScanPreviewImg");
const paperScanEntriesList = document.getElementById("paperScanEntriesList");
const paperRawText = document.getElementById("paperRawText");
let lastPaperEntries = [];

function fillMedicationFormFromEntry(idx) {
    const item = lastPaperEntries[idx];
    if (!item) return;
    document.getElementById("medName").value = item.name || "";
    document.getElementById("medArabicName").value = item.arabic_name || "";
    if (item.scheduled_time) {
        document.getElementById("medTime").value = item.scheduled_time;
    }
    document.getElementById("medNotes").value = item.notes || "Scanned from paper";
    document.getElementById("medName").focus();
}

function renderPaperScanResponse(data) {
    if (!paperScanResultBox) return;
    paperScanResultBox.style.display = "block";
    paperScanPreviewImg.src = data.image_data_url || "";
    paperRawText.textContent = data.extracted_text || "(No text detected)";
    lastPaperEntries = data.entries || [];

    if (!lastPaperEntries.length) {
        paperScanFeedback.textContent = "Could not detect a medication name on the paper. Try holding the paper closer with clear lighting.";
        paperScanFeedback.style.color = "#b42318";
        paperScanEntriesList.innerHTML = "";
        return;
    }

    paperScanEntriesList.innerHTML = lastPaperEntries
        .map((e, idx) => {
            const statusBadge = e.saved
                ? `<span class="badge badge-ontime">✅ Saved (#${e.id})</span>`
                : `<button type="button" class="btn-secondary" onclick="fillMedicationFormFromEntry(${idx})">Use in Form</button>`;
            const timeEn = e.time_en ? `${escapeHtml(e.time_en)} (${escapeHtml(e.scheduled_time)})` : "<em>Not found — pick time below</em>";
            const timeAr = e.time_ar ? escapeHtml(e.time_ar) : "—";
            return `
                <div class="paper-entry-card">
                    <div class="paper-entry-row">
                        <span><strong>EN Name:</strong> ${escapeHtml(e.name)}</span>
                        ${statusBadge}
                    </div>
                    <div class="paper-entry-row" dir="rtl">
                        <span><strong>الاسم بالعربية:</strong> ${escapeHtml(e.arabic_name)}</span>
                    </div>
                    <div class="paper-entry-row">
                        <span><strong>EN Time:</strong> <code>${timeEn}</code></span>
                    </div>
                    <div class="paper-entry-row" dir="rtl">
                        <span><strong>الموعد بالعربية:</strong> ${timeAr}</span>
                    </div>
                </div>`;
        })
        .join("");

    // Populate the form automatically if auto-save was off or if time was missing
    const firstUnsaved = lastPaperEntries.findIndex((e) => !e.saved);
    if (firstUnsaved !== -1) {
        fillMedicationFormFromEntry(firstUnsaved);
    }

    if (data.saved_count > 0) {
        paperScanFeedback.textContent = `Captured & saved ${data.saved_count} medication schedule(s) (${data.time_window || ""})!`;
        paperScanFeedback.style.color = "#0d6832";
        loadMedications();
        loadProjectMetrics(false);
    } else {
        paperScanFeedback.textContent = "Captured medication from paper — review/select time below and click Save.";
        paperScanFeedback.style.color = "#0f52ba";
    }
}

if (scanPaperCameraBtn) {
    scanPaperCameraBtn.addEventListener("click", async () => {
        const autoSave = paperAutoSaveCheckbox ? paperAutoSaveCheckbox.checked : true;
        scanPaperCameraBtn.disabled = true;
        scanPaperCameraBtn.textContent = "📷 Capturing Paper & Reading English + Arabic...";
        paperScanFeedback.textContent = "Scanning paper from Laptop Camera...";
        paperScanFeedback.style.color = "#0f52ba";
        try {
            const resp = await fetch(`${API_BASE}/schedule-scan-camera?auto_save=${autoSave}`, {
                method: "POST",
            });
            const data = await resp.json();
            if (!resp.ok) {
                throw new Error(data.detail || "Camera paper scan failed.");
            }
            renderPaperScanResponse(data);
        } catch (err) {
            paperScanFeedback.textContent = `Error: ${err.message}`;
            paperScanFeedback.style.color = "#b42318";
        } finally {
            scanPaperCameraBtn.disabled = false;
            scanPaperCameraBtn.textContent = "📷 Scan Paper with Laptop Camera";
        }
    });
}

if (scanPaperUploadBtn) {
    scanPaperUploadBtn.addEventListener("click", async () => {
        if (!paperImageInput || !paperImageInput.files || paperImageInput.files.length === 0) {
            alert("Please choose an image of a prescription or schedule paper first.");
            return;
        }
        const autoSave = paperAutoSaveCheckbox ? paperAutoSaveCheckbox.checked : true;
        const formData = new FormData();
        formData.append("file", paperImageInput.files[0]);

        scanPaperUploadBtn.disabled = true;
        scanPaperUploadBtn.textContent = "Scanning Paper...";
        paperScanFeedback.textContent = "Extracting English & Arabic medicine + time...";
        paperScanFeedback.style.color = "#0f52ba";
        try {
            const resp = await fetch(`${API_BASE}/schedule-scan-upload?auto_save=${autoSave}`, {
                method: "POST",
                body: formData,
            });
            const data = await resp.json();
            if (!resp.ok) {
                throw new Error(data.detail || "Uploaded paper scan failed.");
            }
            renderPaperScanResponse(data);
        } catch (err) {
            paperScanFeedback.textContent = `Error: ${err.message}`;
            paperScanFeedback.style.color = "#b42318";
        } finally {
            scanPaperUploadBtn.disabled = false;
            scanPaperUploadBtn.textContent = "🖼️ Scan Uploaded Paper";
        }
    });
}

/**
 * Handles Caregiver Form Submission to register a new medication.
 */
medicationForm.addEventListener("submit", async (event) => {
    event.preventDefault();
    formFeedback.textContent = "Saving to Cloud Database...";
    formFeedback.style.color = "#0f52ba";

    const payload = {
        name: document.getElementById("medName").value.trim(),
        arabic_name: document.getElementById("medArabicName").value.trim(),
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
            throw new Error(errData.detail || "Failed to register medication.");
        }

        formFeedback.textContent = `Saved "${payload.name}" (${payload.scheduled_time}) successfully!`;
        formFeedback.style.color = "#0d6832";
        medicationForm.reset();
        await loadMedications();
    } catch (err) {
        formFeedback.textContent = `Error: ${err.message}`;
        formFeedback.style.color = "#b42318";
    }
});

/**
 * Deletes a medication schedule by ID.
 */
async function deleteMedication(id) {
    try {
        await fetch(`${API_BASE}/medications/${id}`, { method: "DELETE" });
        await loadMedications();
    } catch (err) {
        console.error("Error deleting medication:", err);
    }
}

/**
 * Escapes HTML special characters to prevent XSS injection.
 */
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
 * Voice language selector
 *   - Ticking a language appends it to `selectedLangs` (speaking order).
 *   - Unticking removes it.
 *   - "Save Languages" sends the ordered list to the server.
 */
const langCheckboxList = document.getElementById("langCheckboxList");
const langOrderText = document.getElementById("langOrderText");
const saveLangBtn = document.getElementById("saveLangBtn");
const langFeedback = document.getElementById("langFeedback");
let availableLangs = [];
let selectedLangs = [];

function renderLanguages() {
    langCheckboxList.innerHTML = availableLangs
        .map((l) => {
            const idx = selectedLangs.indexOf(l.code);
            const checked = idx !== -1;
            return `
                <label class="lang-option ${checked ? "checked" : ""}">
                    <input type="checkbox" data-code="${l.code}" ${checked ? "checked" : ""} />
                    <span>${escapeHtml(l.label)} <small>(${escapeHtml(l.native)})</small></span>
                    ${checked ? `<span class="order-num">${idx + 1}</span>` : ""}
                </label>`;
        })
        .join("");

    langOrderText.textContent = selectedLangs.length
        ? selectedLangs
              .map((c) => (availableLangs.find((l) => l.code === c) || {}).label || c)
              .join(" → ")
        : "None selected";

    langCheckboxList.querySelectorAll("input[type=checkbox]").forEach((cb) => {
        cb.addEventListener("change", () => {
            const code = cb.dataset.code;
            if (cb.checked) {
                if (!selectedLangs.includes(code)) selectedLangs.push(code);
            } else {
                selectedLangs = selectedLangs.filter((c) => c !== code);
            }
            langFeedback.textContent = "Unsaved changes — click Save Languages.";
            langFeedback.style.color = "#9c5400";
            renderLanguages();
        });
    });
}

async function loadLanguages() {
    try {
        const resp = await fetch(`${API_BASE}/voice-languages`);
        const data = await resp.json();
        availableLangs = data.available || [];
        selectedLangs = data.selected || [];
        renderLanguages();
    } catch (err) {
        langCheckboxList.textContent = "Could not load languages from the server.";
    }
}

saveLangBtn.addEventListener("click", async () => {
    if (selectedLangs.length === 0) {
        langFeedback.textContent = "Please select at least one language.";
        langFeedback.style.color = "#b42318";
        return;
    }
    try {
        const resp = await fetch(`${API_BASE}/voice-languages`, {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ languages: selectedLangs }),
        });
        const data = await resp.json();
        if (!resp.ok) throw new Error(data.detail || "Save failed");
        selectedLangs = data.selected;
        renderLanguages();
        langFeedback.textContent = "Saved! The next scan will be spoken in these languages.";
        langFeedback.style.color = "#0d6832";
    } catch (err) {
        langFeedback.textContent = `Error: ${err.message}`;
        langFeedback.style.color = "#b42318";
    }
});

loadLanguages();

// Section 5: System & AI Performance Metrics
const resetTelemetryBtn = document.getElementById("resetTelemetryBtn");
const refreshMetricsBtn = document.getElementById("refreshMetricsBtn");
const runBenchmarkBtn = document.getElementById("runBenchmarkBtn");
const telemetryTableBody = document.getElementById("telemetryTableBody");
const m1Value = document.getElementById("m1Value");
const m1Sub = document.getElementById("m1Sub");
const m2Value = document.getElementById("m2Value");
const m2Sub = document.getElementById("m2Sub");
const m3Value = document.getElementById("m3Value");
const m3Sub = document.getElementById("m3Sub");
const m4Value = document.getElementById("m4Value");
const m4Sub = document.getElementById("m4Sub");
const m5Value = document.getElementById("m5Value");
const m5Sub = document.getElementById("m5Sub");
const m6Value = document.getElementById("m6Value");
const m6Sub = document.getElementById("m6Sub");
const metricsBreakdown = document.getElementById("metricsBreakdown");

function renderProjectMetrics(data) {
    const m1 = data.metric_1_response_time || {};
    const m2 = data.metric_2_system_accuracy || {};
    const m3 = data.metric_3_ai_accuracy || {};
    const m4 = data.metric_4_ai_precision || {};
    const m5 = data.metric_5_specificity || {};
    const m6 = data.metric_6_reminder_drift || {};

    if (m1.total_scans > 0 && m1.latest_seconds !== null) {
        m1Value.textContent = `${m1.latest_seconds}s`;
        m1Value.style.color = m1.latest_seconds <= m1.target_seconds ? "#0d6832" : "#9c5400";
        const winStr = m1.latest_window_str || `Start: ${m1.latest_start_time || "--:--:--"} to ${m1.latest_end_time || "--:--:--"}`;
        m1Sub.innerHTML =
            `<span class="timing-window-pill">${escapeHtml(winStr)}</span><br>` +
            `Avg: <strong>${m1.average_seconds}s</strong> | Min: ${m1.min_seconds}s (${m1.within_target_pct}% ≤ ${m1.target_seconds}s, n=${m1.total_scans})<br>` +
            `Cam: ${m1.avg_capture_seconds}s | OCR: ${m1.avg_ocr_seconds}s | Voice: ${m1.avg_speech_seconds}s`;
    } else {
        m1Value.textContent = "Ready";
        m1Value.style.color = "#0d6832";
        m1Sub.innerHTML =
            `<span class="timing-window-pill">Start: --:--:-- to --:--:--</span><br>` +
            `Awaiting scan trigger (Target: ≤ ${m1.target_seconds || 5.0}s)`;
    }

    m2Value.textContent = `${m2.accuracy_pct}%`;
    m2Sub.innerHTML =
        `OCR + RapidFuzz Identification<br>` +
        `Target: <strong>≥ ${m2.target_pct}%</strong>`;

    m3Value.textContent = `${m3.accuracy_pct}%`;
    m3Sub.innerHTML =
        `Random Forest Classifier (n=${m3.sample_count ?? 300} samples)<br>` +
        `Target: <strong>≥ ${m3.target_pct}%</strong>`;

    m4Value.textContent = `${m4.precision_pct}%`;
    m4Sub.innerHTML =
        `False Positives: <strong>${m4.false_positives}</strong><br>` +
        `Zero false-positive medication verification`;

    m5Value.textContent = `${m5.specificity_pct}%`;
    m5Sub.innerHTML =
        `Safety Rejection (TN / TN+FP): <strong>${m5.unregistered_boxes_rejected}</strong><br>` +
        `Rejects unregistered &amp; unclear boxes (&lt; 80%)`;

    const driftSec = m6.measured_reminder_drift_seconds ?? 0;
    const driftMin = m6.measured_reminder_drift_minutes ?? 0;
    const remWin = m6.reminder_window_str || "Start: --:--:00 to --:--:--";
    m6Value.textContent = `±${driftMin} min (${driftSec}s)`;
    m6Value.style.color = m6.meets_reminder_requirement !== false ? "#0d6832" : "#b42318";
    const adhLine =
        m6.on_time_adherence_pct !== null && m6.on_time_adherence_pct !== undefined
            ? `Adherence: <strong>${m6.on_time_adherence_pct}%</strong> (On-Time: ${m6.on_time_count}, Late: ${m6.late_count})`
            : `Target: ≤ ±${m6.reminder_tolerance_minutes} min (±60s)`;
    m6Sub.innerHTML =
        `<span class="timing-window-pill">${escapeHtml(remWin)}</span><br>` +
        `${escapeHtml(m6.reminder_source || "Schedule Drift")} ≤ ±${m6.reminder_tolerance_minutes} min<br>${adhLine}`;

    const ocrB = m5.ocr_benchmark || {};
    const mlB = m5.ml_benchmark || {};
    metricsBreakdown.innerHTML =
        `<strong>Evaluation Mode:</strong> ${escapeHtml(ocrB.mode || "")} | ` +
        `<strong>OCR Confusion Matrix:</strong> TP=${ocrB.tp ?? 0}, TN=${ocrB.tn ?? 0}, FP=${ocrB.fp ?? 0}, FN=${ocrB.fn ?? 0} | ` +
        `<strong>ML Validation Set:</strong> ${mlB.sample_count ?? 0} samples | ` +
        `<strong>Updated:</strong> ${escapeHtml(data.generated_at || "")}`;

    if (telemetryTableBody) {
        const scans = m1.recent_scans || [];
        if (!scans.length) {
            telemetryTableBody.innerHTML = `
                <tr>
                    <td colspan="6" class="empty-row">No scan timings recorded yet. Press the Pico W button or scan a box above.</td>
                </tr>`;
        } else {
            telemetryTableBody.innerHTML = scans
                .map((s) => {
                    const win = s.time_window || `Start: ${s.start_time || "--:--:--"} to ${s.end_time || "--:--:--"}`;
                    const dur = Number(s.button_to_voice_seconds || 0).toFixed(3);
                    const badgeCls = Number(s.button_to_voice_seconds) <= (m1.target_seconds || 5.0) ? "badge-ontime" : "badge-late";
                    const ocrLabel = s.matched
                        ? `✅ ${escapeHtml(s.matched_medication || "Matched")} (${s.ocr_confidence}%)`
                        : `🛡️ Rejected <80% (${s.ocr_confidence}%)`;
                    return `
                        <tr>
                            <td><code>#${s.id}</code></td>
                            <td>${escapeHtml(s.trigger_source || "")}</td>
                            <td><span class="timing-window-pill">${escapeHtml(win)}</span></td>
                            <td><span class="badge ${badgeCls}">${dur}s</span></td>
                            <td>Cam ${s.capture_seconds}s • OCR ${s.ocr_seconds}s • Voice ${s.speech_seconds}s</td>
                            <td>${ocrLabel}</td>
                        </tr>`;
                })
                .join("");
        }
    }
}

async function loadProjectMetrics(runBenchmark = false) {
    try {
        const url = runBenchmark ? `${API_BASE}/metrics/benchmark` : `${API_BASE}/metrics`;
        const resp = await fetch(url, { method: runBenchmark ? "POST" : "GET" });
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
        await loadProjectMetrics(false);
    });
}

if (refreshMetricsBtn) {
    refreshMetricsBtn.addEventListener("click", () => loadProjectMetrics(false));
}
if (runBenchmarkBtn) {
    runBenchmarkBtn.addEventListener("click", async () => {
        runBenchmarkBtn.disabled = true;
        runBenchmarkBtn.textContent = "Running Live EasyOCR + ML Benchmark...";
        await loadProjectMetrics(true);
        runBenchmarkBtn.disabled = false;
        runBenchmarkBtn.textContent = "Run Live AI Benchmark";
    });
}

// Initial load & periodic refresh every 5 seconds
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
    const medName = rem.medication_name || (rem.medication && rem.medication.name) || "Medication";
    const arName = rem.arabic_name || (rem.medication && rem.medication.arabic_name) || "";
    const labelName = arName && arName !== medName ? `${medName} (${arName})` : medName;

    reminderHeadline.textContent = `⏰ It is time for ${labelName}!`;
    reminderTimeBadge.textContent = `Scheduled ${rem.scheduled_time || ""} • Triggered ${rem.triggered_at || ""}`;

    const anns = rem.announcements || [];
    if (anns.length) {
        reminderSpokenBox.innerHTML = anns
            .map(
                (a) =>
                    `<div class="voice-line" dir="auto"><span class="voice-lang">${escapeHtml(a.label)}</span>${escapeHtml(a.text)}</div>`
            )
            .join("");
    } else {
        reminderSpokenBox.textContent = rem.arabic_announcement || "";
    }

    liveReminderBanner.style.display = "block";
    liveReminderBanner.scrollIntoView({ behavior: "smooth", block: "nearest" });
}

async function testMedicationReminder(id) {
    try {
        const resp = await fetch(`${API_BASE}/reminders/test/${id}`, { method: "POST" });
        const data = await resp.json();
        if (resp.ok && data.reminder) {
            lastReminderSeq = data.reminder.reminder_seq;
            renderLiveReminder(data.reminder);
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
        if (pico.wifi_connected && pico.wifi_ip) {
            cloudStatusText.textContent = `Pico W Wi-Fi Hotspot (${pico.wifi_ip}) • Laptop Speaker`;
        } else if (pico.usb_connected && pico.usb_port) {
            cloudStatusText.textContent = `Pico W (${pico.usb_port}) • Laptop Speaker`;
        } else {
            cloudStatusText.textContent = `Waiting for Pico W Hotspot... • Laptop Speaker`;
        }

        // Check for automatic scheduled medication-time reminders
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
            scanCameraBtn.textContent = "🔘 Pico W Pushbutton Pressed! Capturing & Running EasyOCR...";
        } else if (!data.in_progress && !isScanningCamera && scanCameraBtn) {
            scanCameraBtn.disabled = false;
            updateTriggerKeyUI();
        }

        if (lastPicoScanSeq === -1) {
            // Initialize baseline sequence on page load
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
    } catch (err) {
        // Ignore transient network errors while polling
    }
}

loadMedications();
loadResponseLogs();
loadProjectMetrics(false);
pollPicoHardwareStatus();

setInterval(pollPicoHardwareStatus, 1000);
setInterval(() => {
    loadMedications();
    loadResponseLogs();
    loadProjectMetrics(false);
}, 5000);
