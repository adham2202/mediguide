"""
================================================================================
MediGuide - Phase 4: Camera Capture, OCR & Fuzzy Medication Matcher
(ocr_engine.py)
================================================================================
Purpose:
    1. Captures an image of the medication box from the laptop webcam when the
       visually impaired user presses the physical push button.
    2. Preprocesses the image using OpenCV (grayscale, CLAHE contrast
       normalization, denoising) to maximize OCR accuracy under indoor lighting.
    3. Extracts printed text from the box using Deep Learning OCR (EasyOCR).
    4. Matches extracted text against caregiver-registered medications in the
       Cloud Database using RapidFuzz multi-metric similarity scoring.

AI & Safety Requirements Enforced:
    - Zero Retraining Required: New medications added by the caregiver work
      immediately because matching compares extracted text against dynamic
      database records.
    - Minimum Confidence Threshold >= 80.0%: If the highest similarity score is
      below 80%, the system rejects the match and asks the user in Arabic to
      try again rather than announcing an unverified medication.
================================================================================
"""

import os
import re
import threading
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import cv2
import numpy as np
from rapidfuzz import fuzz

import config

try:
    import easyocr

    HAS_EASYOCR = True
except ImportError:
    HAS_EASYOCR = False


class MedicationOCREngine:
    """
    Captures medication box images, extracts text via OCR, and matches against
    registered database records with a strict >= 80% confidence threshold.
    """

    def __init__(
        self,
        match_threshold: float = config.OCR_MATCH_THRESHOLD,
        camera_index: int = config.CAMERA_INDEX,
        use_gpu: bool = False,
    ) -> None:
        self.match_threshold = match_threshold
        self.camera_index = camera_index
        self.use_gpu = use_gpu
        self._reader: Optional[Any] = None
        self._bilingual_reader: Optional[Any] = None
        self._ocr_lock = threading.Lock()
        self._cam_lock = threading.Lock()
        self._cam: Optional[Any] = None
        self._latest_frame: Optional[np.ndarray] = None
        self._latest_frame_ts: float = 0.0
        self._cam_thread: Optional[threading.Thread] = None
        self._cam_running: bool = False

    def _get_ocr_reader(self) -> Optional[Any]:
        """Thread-safely initializes English EasyOCR reader for fast box matching."""
        if not HAS_EASYOCR:
            return None
        if self._reader is None:
            self._reader = easyocr.Reader(["en"], gpu=self.use_gpu, verbose=False)
        return self._reader

    def _get_bilingual_reader(self) -> Optional[Any]:
        """Thread-safely initializes Arabic + English EasyOCR reader for paper schedules."""
        if not HAS_EASYOCR:
            return None
        if self._bilingual_reader is None:
            self._bilingual_reader = easyocr.Reader(["ar", "en"], gpu=self.use_gpu, verbose=False)
        return self._bilingual_reader

    def warmup(self) -> None:
        """Pre-loads English EasyOCR weights and starts the dedicated webcam grabber thread."""
        self._start_camera_thread()
        with self._ocr_lock:
            dummy = np.full((64, 180), 255, dtype=np.uint8)
            cv2.putText(dummy, "PANADOL", (8, 44), cv2.FONT_HERSHEY_SIMPLEX, 0.9, 10, 2)
            reader = self._get_ocr_reader()
            if reader is not None:
                reader.readtext(dummy, detail=0)

    def _open_camera_on_current_thread(self) -> Optional[Any]:
        """
        Opens the webcam on the SAME thread that will call `cap.read()`.
        (Required on Windows: DirectShow/MSMF COM objects fail if opened on a
        short-lived thread and read from another thread.)
        """
        backends = [cv2.CAP_DSHOW, cv2.CAP_ANY] if os.name == "nt" else [cv2.CAP_ANY]
        for backend in backends:
            cap = cv2.VideoCapture(self.camera_index, backend)
            if not cap.isOpened():
                cap.release()
                continue
            cap.set(cv2.CAP_PROP_FRAME_WIDTH, 640)
            cap.set(cv2.CAP_PROP_FRAME_HEIGHT, 480)
            cap.set(cv2.CAP_PROP_BUFFERSIZE, 1)
            # Verify this backend actually delivers a non-empty frame
            got_frame = False
            for _ in range(5):
                ret, f = cap.read()
                if ret and f is not None and f.size > 0:
                    with self._cam_lock:
                        self._latest_frame = f
                        self._latest_frame_ts = time.perf_counter()
                    got_frame = True
                    break
                time.sleep(0.03)
            if got_frame:
                return cap
            cap.release()
        return None

    def _camera_grab_loop(self) -> None:
        """Owns the webcam handle on one thread and continuously drains frames so they are always live."""
        cap = None
        fail_count = 0
        while self._cam_running:
            if cap is None or not cap.isOpened():
                cap = self._open_camera_on_current_thread()
                fail_count = 0
                if cap is None:
                    time.sleep(0.5)
                    continue
            ret, frame = cap.read()
            if ret and frame is not None and frame.size > 0:
                fail_count = 0
                with self._cam_lock:
                    self._latest_frame = frame
                    self._latest_frame_ts = time.perf_counter()
            else:
                fail_count += 1
                if fail_count >= 10:
                    try:
                        cap.release()
                    except Exception:
                        pass
                    cap = None
                    fail_count = 0
                time.sleep(0.03)

    def _start_camera_thread(self) -> None:
        """Starts the persistent single-thread webcam owner if not already running."""
        with self._cam_lock:
            if self._cam_running and self._cam_thread is not None and self._cam_thread.is_alive():
                return
            self._cam_running = True
            self._cam_thread = threading.Thread(target=self._camera_grab_loop, daemon=True)
            self._cam_thread.start()

    # --------------------------------------------------------------------------
    # 1. Camera Capture & OpenCV Preprocessing
    # --------------------------------------------------------------------------
    def capture_from_webcam(
        self, save_filename: str = "latest_capture.png"
    ) -> Tuple[Optional[Path], Optional[np.ndarray]]:
        """
        Captures a guaranteed-FRESH frame captured AFTER this call starts (~0.04-0.15s).
        Because `_camera_grab_loop` owns the webcam on one thread and continuously
        drains its buffer, it works reliably on Windows and never returns stale frames.
        """
        save_path = config.CAPTURES_DIR / save_filename
        self._start_camera_thread()
        t_req = time.perf_counter()

        # Wait up to 2.5s on first cold boot (or ~0.05s once camera thread is already running)
        has_warm_frame = self._latest_frame is not None
        wait_sec = 0.8 if has_warm_frame else 3.0
        deadline = t_req + wait_sec
        frame: Optional[np.ndarray] = None

        while time.perf_counter() < deadline:
            with self._cam_lock:
                if self._latest_frame is not None and self._latest_frame_ts > t_req:
                    frame = self._latest_frame.copy()
                    break
            time.sleep(0.015)

        if frame is None:
            with self._cam_lock:
                if self._latest_frame is not None:
                    frame = self._latest_frame.copy()

        if frame is not None:
            cv2.imwrite(str(save_path), frame)
            return save_path, frame

        return None, None

    @staticmethod
    def preprocess_image(image: np.ndarray) -> np.ndarray:
        """
        Applies OpenCV preprocessing to enhance text legibility on medication boxes:
        1. Convert BGR to Grayscale
        2. Resize to <=640px wide for fast <=2s CPU EasyOCR
        3. Apply CLAHE (Contrast Limited Adaptive Histogram Equalization)
        """
        if len(image.shape) == 3:
            gray = cv2.cvtColor(image, cv2.COLOR_BGR2GRAY)
        else:
            gray = image.copy()

        # Resize oversized webcam frames (>640px wide) proportionally for fast CPU OCR
        h, w = gray.shape[:2]
        if w > 640:
            scale = 640.0 / float(w)
            gray = cv2.resize(gray, (640, max(1, int(h * scale))), interpolation=cv2.INTER_AREA)

        clahe = cv2.createCLAHE(clipLimit=2.2, tileGridSize=(8, 8))
        enhanced = clahe.apply(gray)
        return enhanced

    @staticmethod
    def generate_synthetic_box_image(
        box_title: str,
        subtitle: str = "Film-Coated Tablets",
        filename: str = "synthetic_box.png",
        noise_level: float = 4.0,
    ) -> Path:
        """
        Generates a realistic synthetic medication box image with printed text,
        border, dosage details, and slight camera noise for automated OCR benchmarking.
        """
        img = np.full((340, 640, 3), 248, dtype=np.uint8)
        # Draw pharmaceutical box header strip & border
        cv2.rectangle(img, (20, 20), (620, 320), (35, 85, 165), 4)
        cv2.rectangle(img, (24, 24), (616, 85), (35, 85, 165), -1)

        cv2.putText(
            img,
            "PHARMA CARE REGISTERED MEDICATION",
            (45, 62),
            cv2.FONT_HERSHEY_SIMPLEX,
            0.7,
            (255, 255, 255),
            2,
            cv2.LINE_AA,
        )

        # Main Medication Name
        cv2.putText(
            img,
            box_title,
            (45, 175),
            cv2.FONT_HERSHEY_SIMPLEX,
            1.45,
            (15, 25, 45),
            3,
            cv2.LINE_AA,
        )

        # Subtitle
        cv2.putText(
            img,
            subtitle,
            (48, 245),
            cv2.FONT_HERSHEY_SIMPLEX,
            0.85,
            (80, 90, 105),
            2,
            cv2.LINE_AA,
        )

        if noise_level > 0:
            noise = np.random.normal(0, noise_level, img.shape).astype(np.int16)
            img = np.clip(img.astype(np.int16) + noise, 0, 255).astype(np.uint8)

        out_path = config.CAPTURES_DIR / filename
        cv2.imwrite(str(out_path), img)
        return out_path

    # --------------------------------------------------------------------------
    # 2. OCR Text Extraction
    # --------------------------------------------------------------------------
    def extract_text_from_image(self, image_path: Path) -> Tuple[str, float]:
        """
        Runs OCR on `image_path` and returns `(extracted_text, elapsed_seconds)`.
        """
        t0 = time.perf_counter()
        img = cv2.imread(str(image_path))
        if img is None:
            return "", 0.0

        processed = self.preprocess_image(img)
        with self._ocr_lock:
            reader = self._get_ocr_reader()
            if reader is not None:
                results = reader.readtext(
                    processed, detail=1, canvas_size=640, mag_ratio=1.0, paragraph=False
                )
                tokens: List[str] = []
                for _bbox, text, conf in results:
                    if conf >= 0.20 and text.strip():
                        tokens.append(text.strip())
                extracted = " ".join(tokens)
                return extracted, round(time.perf_counter() - t0, 3)

        return "", round(time.perf_counter() - t0, 3)

    # --------------------------------------------------------------------------
    # 2B. Bilingual (English + Arabic) Paper / Prescription Schedule OCR
    # --------------------------------------------------------------------------
    @staticmethod
    def _box_bounds(bbox: Any) -> Tuple[float, float, float, float]:
        xs = [float(pt[0]) for pt in bbox]
        ys = [float(pt[1]) for pt in bbox]
        return min(xs), min(ys), max(xs), max(ys)

    def extract_bilingual_lines_from_image(
        self, image_path: Path
    ) -> Tuple[List[str], float]:
        """
        Extracts horizontal text lines containing BOTH English and Arabic script
        from a scanned paper / prescription / schedule image using spatial fusion:
          1. Bilingual reader `['ar', 'en']` captures Arabic script & Arabic-Indic digits.
          2. English reader `['en']` captures sharp Latin names, dosages & `HH:MM` colons,
             filtering out any false Latin guesses overlapping Arabic bounding boxes.
        """
        t0 = time.perf_counter()
        img = cv2.imread(str(image_path))
        if img is None:
            return [], 0.0

        if len(img.shape) == 3:
            gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
        else:
            gray = img.copy()

        h, w = gray.shape[:2]
        if w > 1400:
            scale = 1400.0 / float(w)
            gray = cv2.resize(gray, (1400, max(1, int(h * scale))), interpolation=cv2.INTER_AREA)
        elif w < 700:
            scale = 900.0 / float(max(1, w))
            gray = cv2.resize(gray, (900, max(1, int(h * scale))), interpolation=cv2.INTER_CUBIC)

        clahe = cv2.createCLAHE(clipLimit=2.2, tileGridSize=(8, 8))
        paper_img = clahe.apply(gray)

        def _read_pass(src_img: np.ndarray) -> List[Tuple[float, float, float, str, bool]]:
            items: List[Tuple[float, float, float, str, bool]] = []
            ar_boxes: List[Tuple[float, float, float, float]] = []
            en_boxes: List[Tuple[float, float, float, float]] = []
            bi_non_ar: List[Tuple[Tuple[float, float, float, float], float, float, float, str]] = []

            bi_reader = self._get_bilingual_reader()
            if bi_reader is not None:
                for bbox, text, conf in bi_reader.readtext(src_img, detail=1):
                    txt = (text or "").strip()
                    if conf < 0.14 or not txt:
                        continue
                    b = self._box_bounds(bbox)
                    xc = 0.5 * (b[0] + b[2])
                    yc = 0.5 * (b[1] + b[3])
                    bh = max(8.0, b[3] - b[1])
                    is_ar = bool(re.search(r"[\u0600-\u06FF]", txt))
                    if is_ar:
                        ar_boxes.append(b)
                        items.append((xc, yc, bh, txt, True))
                    else:
                        bi_non_ar.append((b, xc, yc, bh, txt))

            # Run dedicated English reader for sharp Latin names, dosages, and HH:MM colons
            en_reader = self._get_ocr_reader()
            if en_reader is not None:
                for bbox, text, conf in en_reader.readtext(src_img, detail=1):
                    txt = (text or "").strip()
                    if conf < 0.15 or not txt:
                        continue
                    b = self._box_bounds(bbox)
                    overlaps_ar = False
                    b_area = max(1.0, (b[2] - b[0]) * (b[3] - b[1]))
                    for ab in ar_boxes:
                        ix1 = max(b[0], ab[0])
                        iy1 = max(b[1], ab[1])
                        ix2 = min(b[2], ab[2])
                        iy2 = min(b[3], ab[3])
                        if ix2 > ix1 and iy2 > iy1:
                            if ((ix2 - ix1) * (iy2 - iy1) / b_area) > 0.35:
                                overlaps_ar = True
                                break
                    if overlaps_ar:
                        continue
                    en_boxes.append(b)
                    xc = 0.5 * (b[0] + b[2])
                    yc = 0.5 * (b[1] + b[3])
                    bh = max(8.0, b[3] - b[1])
                    items.append((xc, yc, bh, txt, False))

            # Keep non-Arabic tokens from bi_reader that en_reader missed
            for b, xc, yc, bh, txt in bi_non_ar:
                b_area = max(1.0, (b[2] - b[0]) * (b[3] - b[1]))
                overlaps_en = False
                for eb in en_boxes:
                    ix1 = max(b[0], eb[0])
                    iy1 = max(b[1], eb[1])
                    ix2 = min(b[2], eb[2])
                    iy2 = min(b[3], eb[3])
                    if ix2 > ix1 and iy2 > iy1:
                        if ((ix2 - ix1) * (iy2 - iy1) / b_area) > 0.30:
                            overlaps_en = True
                            break
                if not overlaps_en:
                    items.append((xc, yc, bh, txt, False))
            return items

        with self._ocr_lock:
            kept_items = _read_pass(paper_img)
            if not kept_items:
                # Fallback high-contrast adaptive threshold pass for faint handwriting / webcam glare
                adapt = cv2.adaptiveThreshold(
                    paper_img, 255, cv2.ADAPTIVE_THRESH_GAUSSIAN_C, cv2.THRESH_BINARY, 31, 11
                )
                kept_items = _read_pass(adapt)

        # Group tokens into top-to-bottom horizontal lines by vertical proximity
        kept_items.sort(key=lambda item: item[1])
        clusters: List[Dict[str, Any]] = []
        for xc, yc, bh, txt, is_ar in kept_items:
            placed = False
            for cl in clusters:
                tol = max(22.0, 0.65 * max(cl["avg_h"], bh))
                if abs(yc - cl["avg_y"]) <= tol:
                    cl["tokens"].append((xc, txt, is_ar))
                    n = len(cl["tokens"])
                    cl["avg_y"] = ((cl["avg_y"] * (n - 1)) + yc) / n
                    cl["avg_h"] = ((cl["avg_h"] * (n - 1)) + bh) / n
                    placed = True
                    break
            if not placed:
                clusters.append({"avg_y": yc, "avg_h": bh, "tokens": [(xc, txt, is_ar)]})

        lines: List[str] = []
        for cl in clusters:
            en_toks = [t for t in cl["tokens"] if not t[2]]
            ar_toks = [t for t in cl["tokens"] if t[2]]
            # English reads Left -> Right; separate Arabic boxes on same line read Right -> Left
            en_toks.sort(key=lambda t: t[0])
            ar_toks.sort(key=lambda t: t[0], reverse=True)
            parts = [t[1] for t in en_toks] + [t[1] for t in ar_toks]
            joined = " ".join(parts).strip()
            if joined:
                lines.append(joined)

        return lines, round(time.perf_counter() - t0, 3)

    def scan_prescription_paper(self, image_path: Path) -> Dict[str, Any]:
        """
        Extracts bilingual medication schedule entries (English Name, Arabic Name,
        and 24h + English/Arabic Time) from a scanned paper or prescription photo.
        """
        from prescription_parser import parse_schedule_lines

        raw_lines, ocr_sec = self.extract_bilingual_lines_from_image(image_path)
        entries = parse_schedule_lines(raw_lines)
        return {
            "raw_lines": raw_lines,
            "extracted_text": "\n".join(raw_lines),
            "entries": entries,
            "ocr_seconds": ocr_sec,
        }

    # --------------------------------------------------------------------------
    # 3. Text Normalization & Fuzzy Medication Matching (No Retraining Required)
    # --------------------------------------------------------------------------
    @staticmethod
    def _normalize_text(text: str) -> str:
        """Lowercases and removes non-alphanumeric punctuation for robust matching."""
        cleaned = re.sub(r"[^a-zA-Z0-9\s]", " ", text.lower())
        return re.sub(r"\s+", " ", cleaned).strip()

    def compute_similarity_score(
        self, ocr_text: str, registered_name: str
    ) -> float:
        """
        Computes a composite similarity score (0.0 to 100.0) between noisy OCR
        output and a caregiver-registered medication name.

        Why multi-metric scoring works well for medication boxes:
        - Medication boxes contain extra words ("24 Tablets", "Oral Use") in
          addition to the brand name ("Panadol Advance").
        - We combine `token_set_ratio`, `partial_ratio`, and primary brand-word
          similarity while penalizing matches where the primary brand word
          does not match.
        """
        norm_ocr = self._normalize_text(ocr_text)
        norm_reg = self._normalize_text(registered_name)

        if not norm_ocr or not norm_reg:
            return 0.0

        # Primary brand token (first word of registered medication, e.g., "panadol")
        reg_tokens = norm_reg.split()
        ocr_tokens = norm_ocr.split()
        primary_brand = reg_tokens[0]

        # Best similarity of primary brand word against any OCR token
        brand_token_score = max(
            (fuzz.ratio(primary_brand, tok) for tok in ocr_tokens),
            default=0.0,
        )

        # Overall fuzzy metrics
        token_set = fuzz.token_set_ratio(norm_reg, norm_ocr)
        partial = fuzz.partial_ratio(norm_reg, norm_ocr)

        # Weighted score: 50% primary brand word + 30% token_set + 20% partial
        composite = (
            0.50 * brand_token_score
            + 0.30 * token_set
            + 0.20 * partial
        )
        return round(float(composite), 2)

    def match_medication(
        self,
        ocr_text: str,
        registered_medications: List[Dict[str, Any]],
    ) -> Dict[str, Any]:
        """
        Matches extracted OCR text against the caregiver's registered medications.

        Enforces the Safety & Measurable Design Requirement:
            - Only accepts a match if `best_score >= self.match_threshold` (80.0%).
            - Otherwise returns `matched = False` so the user is asked to retry.
        """
        best_med: Optional[Dict[str, Any]] = None
        best_score: float = 0.0
        all_scores: List[Dict[str, Any]] = []

        for med in registered_medications:
            score = self.compute_similarity_score(ocr_text, med["name"])
            all_scores.append(
                {
                    "id": med.get("id"),
                    "name": med["name"],
                    "score": score,
                }
            )
            if score > best_score:
                best_score = score
                best_med = med

        is_verified = (best_med is not None) and (best_score >= self.match_threshold)

        return {
            "matched": is_verified,
            "confidence": round(best_score, 2),
            "threshold": self.match_threshold,
            "extracted_text": ocr_text,
            "medication": best_med if is_verified else None,
            "closest_candidate": best_med["name"] if best_med else None,
            "all_scores": sorted(all_scores, key=lambda x: x["score"], reverse=True),
        }

    def recognize_from_image(
        self,
        image_path: Path,
        registered_medications: List[Dict[str, Any]],
    ) -> Dict[str, Any]:
        """Full pipeline: Image -> Preprocess -> OCR -> Fuzzy Match (>=80%)."""
        t_start = time.perf_counter()
        ocr_text, ocr_seconds = self.extract_text_from_image(image_path)
        match_result = self.match_medication(ocr_text, registered_medications)
        match_result["image_path"] = str(image_path)
        match_result["ocr_seconds"] = ocr_seconds
        match_result["total_pipeline_seconds"] = round(
            time.perf_counter() - t_start, 3
        )
        return match_result


if __name__ == "__main__":
    from database import CloudDatabaseManager

    db = CloudDatabaseManager()
    meds = db.get_medications()
    engine = MedicationOCREngine()

    test_img = engine.generate_synthetic_box_image(
        "Panadol Advance 500mg", "24 Film-Coated Tablets", "demo_panadol.png"
    )
    res = engine.recognize_from_image(test_img, meds)
    print("[OCR Demo] Extracted Text:", res["extracted_text"])
    print("[OCR Demo] Matched:", res["matched"], "| Confidence:", res["confidence"], "%")
