"""
================================================================================
MediGuide - Live Webcam Window OCR & Voice Verifier (live_camera_ocr_test.py)
================================================================================
How to use:
    1. Run:
           python d:/Yehia/MediGuide/live_camera_ocr_test.py
    2. A live camera window will open showing your laptop webcam feed.
    3. Hold any real medication box (or phone screen showing a medication box)
       in front of the camera.
    4. Press [SPACE] on your keyboard (or press the Raspberry Pi Pico W push
       button) to capture the frame, run EasyOCR + >=80% Fuzzy Matching against
       the medications you registered in the database, and hear the Arabic
       voice announcement aloud!
    5. Press [Q] or [ESC] to close the camera window.
================================================================================
"""

import sys
import cv2

import config
from main import MediGuideController


def run_live_camera_window() -> None:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")

    controller = MediGuideController(enable_live_audio=True)
    controller.serial_handler.start_listening()

    meds = controller.db.get_medications(active_only=True)
    print("=" * 74)
    print("  MEDIGUIDE - LIVE WEBCAM OCR & ARABIC VOICE VERIFICATION")
    print("=" * 74)
    print(f"  Currently Registered Medications in Your Database ({len(meds)}):")
    for m in meds:
        print(f"    - {m['name']} ({m['arabic_name']}) @ {m['scheduled_time']}")
    print("-" * 74)
    print("  Controls:")
    print("    [SPACE] or [ANY KEY] (except Q/ESC) -> Capture frame, run OCR & speak Arabic")
    print("    [Q] or [ESC]                        -> Quit")
    print("=" * 74)

    cap = cv2.VideoCapture(config.CAMERA_INDEX)
    if not cap.isOpened():
        print("[Error] Could not open laptop webcam (CAMERA_INDEX=0).")
        return

    status_banner = "Hold medication box in front of camera & press SPACE or ANY KEY"
    banner_color = (200, 120, 15)

    try:
        while True:
            ret, frame = cap.read()
            if not ret or frame is None:
                continue

            display = frame.copy()
            h, w = display.shape[:2]

            # Draw target framing box for medication package
            cv2.rectangle(
                display,
                (int(w * 0.12), int(h * 0.18)),
                (int(w * 0.88), int(h * 0.82)),
                banner_color,
                2,
            )
            cv2.rectangle(display, (0, 0), (w, 42), (20, 30, 48), -1)
            cv2.putText(
                display,
                status_banner,
                (14, 28),
                cv2.FONT_HERSHEY_SIMPLEX,
                0.62,
                (255, 255, 255),
                2,
                cv2.LINE_AA,
            )

            cv2.imshow("MediGuide - Live Camera OCR Verifier (Press SPACE to Scan, Q to Quit)", display)

            key = cv2.waitKey(20) & 0xFF
            button_pressed = controller.serial_handler.poll_button_event(timeout=0.005)

            if key in (ord("q"), ord("Q"), 27):
                break

            if (key != 255) or button_pressed:
                save_path = config.CAPTURES_DIR / "live_window_scan.png"
                cv2.imwrite(str(save_path), frame)
                print("\n[Scanning] Frame captured! Running EasyOCR & Fuzzy Matching...")

                res = controller.handle_button_press_scan(override_image_path=save_path)
                print(f"  -> Raw Text Extracted by EasyOCR : '{res['extracted_text']}'")
                print(f"  -> Match Confidence Score        : {res['ocr_confidence']}% (Threshold >= 80.0%)")
                print(f"  -> Total Response Time           : {res['total_response_seconds']}s")

                if res["status"] == "VERIFIED_MATCH" and res["medication"]:
                    med_name = res["medication"]["name"]
                    status_banner = f"MATCHED: {med_name} ({res['ocr_confidence']}%)"
                    banner_color = (40, 180, 70)
                else:
                    status_banner = f"UNCERTAIN ({res['ocr_confidence']}% < 80%) - Please Retry"
                    banner_color = (40, 50, 220)

            elif key in (ord("q"), ord("Q"), 27):
                break

    finally:
        cap.release()
        cv2.destroyAllWindows()
        controller.serial_handler.stop_listening()


if __name__ == "__main__":
    run_live_camera_window()
