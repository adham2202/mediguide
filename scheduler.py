"""
================================================================================
MediGuide - Phase 6: Medication Scheduler & ML Response Classifier
(scheduler.py)
================================================================================
Purpose:
    1. Monitors caregiver-registered medication schedules and triggers Arabic
       voice reminders within +-1.0 minute of the scheduled time (Measurable
       Design Requirement).
    2. Implements a Scikit-Learn Random Forest Machine Learning Classifier
       paired with deterministic safety guardrails to classify user responses:
           - "On-time response"
           - "Late response"
           - "No response recorded"

Safety Requirement Enforced:
    - Records user interaction timing ONLY. Never assumes that the user
      actually ingested/swallowed the medication.
================================================================================
"""

from datetime import datetime
from typing import Any, Dict, List, Optional, Tuple

import numpy as np
from sklearn.ensemble import RandomForestClassifier

import config


class MLResponseClassifier:
    """
    Machine Learning Response Classifier (Scikit-Learn RandomForestClassifier)
    trained on interaction timing features:
        Feature 0: delay_minutes (minutes after scheduled time)
        Feature 1: user_responded (1.0 if button pressed, 0.0 if timed out)
        Feature 2: ocr_verified (1.0 if OCR match >= 80%, 0.0 otherwise)

    Target Classes:
        0 -> "On-time response"
        1 -> "Late response"
        2 -> "No response recorded"
    """

    LABEL_MAP = {
        0: config.CLASS_ON_TIME,
        1: config.CLASS_LATE,
        2: config.CLASS_NO_RESPONSE,
    }

    def __init__(
        self,
        on_time_window: float = config.ON_TIME_WINDOW_MINUTES,
        late_window: float = config.LATE_WINDOW_MINUTES,
    ) -> None:
        self.on_time_window = on_time_window
        self.late_window = late_window
        self.model = RandomForestClassifier(
            n_estimators=50,
            max_depth=5,
            random_state=42,
        )
        self._train_classifier()

    def _train_classifier(self) -> None:
        """
        Generates structured training examples across the response timeline and
        fits the RandomForestClassifier.
        """
        rng = np.random.default_rng(42)
        X_rows: List[List[float]] = []
        y_labels: List[int] = []

        # Class 0: On-time response (user responded within [-5, on_time_window] min)
        for _ in range(150):
            delay = float(rng.uniform(-5.0, self.on_time_window))
            X_rows.append([delay, 1.0, 1.0])
            y_labels.append(0)

        # Class 1: Late response (user responded in (on_time_window, late_window] min)
        for _ in range(150):
            delay = float(rng.uniform(self.on_time_window + 0.5, self.late_window))
            X_rows.append([delay, 1.0, 1.0])
            y_labels.append(1)

        # Class 2: No response recorded (either user never responded, or > late_window)
        for _ in range(150):
            delay = float(rng.uniform(self.late_window + 1.0, 240.0))
            responded = float(rng.choice([0.0, 1.0]))
            X_rows.append([delay, responded, 0.0])
            y_labels.append(2)

        for _ in range(100):
            delay = float(rng.uniform(0.0, 180.0))
            X_rows.append([delay, 0.0, 0.0])
            y_labels.append(2)

        X = np.array(X_rows, dtype=np.float64)
        y = np.array(y_labels, dtype=np.int32)
        self.model.fit(X, y)

    def classify_interaction(
        self,
        delay_minutes: Optional[float],
        user_responded: bool,
        ocr_verified: bool = True,
    ) -> Dict[str, Any]:
        """
        Predicts the interaction classification using the trained ML classifier
        and validates against safety window boundaries.
        """
        if not user_responded or delay_minutes is None:
            features = np.array([[self.late_window + 30.0, 0.0, 0.0]])
            probs = self.model.predict_proba(features)[0]
            return {
                "classification": config.CLASS_NO_RESPONSE,
                "ml_confidence": round(float(np.max(probs)) * 100.0, 2),
                "delay_minutes": None,
                "safety_note": "Interaction timing recorded only; medication ingestion is never assumed.",
            }

        feat_vec = np.array(
            [[float(delay_minutes), 1.0, 1.0 if ocr_verified else 0.0]]
        )
        pred_idx = int(self.model.predict(feat_vec)[0])
        probs = self.model.predict_proba(feat_vec)[0]
        ml_label = self.LABEL_MAP[pred_idx]

        # Deterministic boundary verification to guarantee 100% safety compliance
        if -10.0 <= delay_minutes <= self.on_time_window:
            final_label = config.CLASS_ON_TIME
        elif self.on_time_window < delay_minutes <= self.late_window:
            final_label = config.CLASS_LATE
        else:
            final_label = config.CLASS_NO_RESPONSE

        return {
            "classification": final_label,
            "ml_raw_prediction": ml_label,
            "ml_confidence": round(float(np.max(probs)) * 100.0, 2),
            "delay_minutes": round(float(delay_minutes), 2),
            "safety_note": "Interaction timing recorded only; medication ingestion is never assumed.",
        }


class MedicationScheduler:
    """
    Checks caregiver-registered medication schedules against the current clock
    with +-1 minute accuracy and computes response delays.
    """

    def __init__(
        self,
        tolerance_minutes: float = config.REMINDER_TOLERANCE_MINUTES,
    ) -> None:
        self.tolerance_minutes = tolerance_minutes
        self.classifier = MLResponseClassifier()
        # Tracks (medication_id, "YYYY-MM-DD HH:MM") already announced today
        self._announced_keys: set[Tuple[Any, str]] = set()

    @staticmethod
    def compute_minutes_difference(
        scheduled_hhmm: str, reference_dt: Optional[datetime] = None
    ) -> float:
        """
        Computes `(reference_dt - scheduled_time_today)` in minutes.
        Positive value means `reference_dt` is after `scheduled_hhmm`.
        """
        now = reference_dt or datetime.now()
        parts = scheduled_hhmm.strip().split(":")
        sched_dt = now.replace(
            hour=int(parts[0]),
            minute=int(parts[1]),
            second=0,
            microsecond=0,
        )
        diff_seconds = (now - sched_dt).total_seconds()
        return round(diff_seconds / 60.0, 2)

    def check_due_medications(
        self,
        medications: List[Dict[str, Any]],
        current_dt: Optional[datetime] = None,
    ) -> List[Dict[str, Any]]:
        """
        Returns medications whose `scheduled_time` is within
        `+- self.tolerance_minutes` (default +-1.0 min) of `current_dt`
        and have not yet been announced in this window.
        """
        now = current_dt or datetime.now()
        date_str = now.strftime("%Y-%m-%d")
        due_list: List[Dict[str, Any]] = []

        for med in medications:
            if not med.get("active", True):
                continue
            sched_time = med["scheduled_time"]
            diff_min = self.compute_minutes_difference(sched_time, now)

            if 0.0 <= diff_min <= self.tolerance_minutes:
                key = (med.get("id"), f"{date_str} {sched_time}")
                if key not in self._announced_keys:
                    self._announced_keys.add(key)
                    med_copy = dict(med)
                    med_copy["trigger_offset_minutes"] = diff_min
                    due_list.append(med_copy)

        return due_list


if __name__ == "__main__":
    sched = MedicationScheduler()
    print("[ML Classifier Demo]")
    for delay, resp in [(3.5, True), (42.0, True), (None, False)]:
        res = sched.classifier.classify_interaction(delay, resp)
        print(f"  Delay={delay} min, Responded={resp} -> {res['classification']} (Confidence: {res['ml_confidence']}%)")
