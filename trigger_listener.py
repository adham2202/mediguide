"""
================================================================================
MediGuide - Standalone Pico W Trigger Listener (trigger_listener.py)
================================================================================
Purpose:
    If the FastAPI server (`web_server.py`) is already running, it listens for
    Pico W button presses automatically via `PicoSerialHandler`.
    This standalone script can also be launched directly to monitor USB Serial
    and Wi-Fi UDP (port 4242) and forward any button press directly to
    `http://127.0.0.1:8000/api/ocr-scan-camera` (or execute the local OCR +
    Speech pipeline if the web server is not running).
================================================================================
"""

import time
import urllib.request
import urllib.error

from serial_handler import PicoSerialHandler


def trigger_laptop_scan() -> None:
    """Sends the scan order to the running MediGuide Web Server (or runs locally)."""
    url = "http://127.0.0.1:8000/api/ocr-scan-camera"
    try:
        req = urllib.request.Request(url, method="POST")
        with urllib.request.urlopen(req, timeout=15) as resp:
            print(f"[Pico Listener] Triggered Laptop Camera + OCR + Speaker (HTTP {resp.status})")
            return
    except urllib.error.URLError:
        # Fallback if web_server.py is not open: run MediGuideController directly
        from main import MediGuideController

        controller = MediGuideController(enable_live_audio=True)
        res = controller.handle_button_press_scan()
        print(f"[Pico Listener] Direct scan result: {res.get('status')}")


if __name__ == "__main__":
    handler = PicoSerialHandler(on_button_pressed=trigger_laptop_scan)
    handler.start_listening()
    status = handler.get_status()
    print("==================================================================")
    print("  MediGuide Pico W Remote Trigger Listener Active")
    print(f"  USB Serial Port : {status['usb_port'] or 'Waiting for Pico W USB (Auto-Detect)'}")
    print(f"  Wi-Fi UDP Port  : {status['udp_port']} (Listening on 0.0.0.0:{status['udp_port']})")
    print("==================================================================")
    try:
        while True:
            time.sleep(1.0)
    except KeyboardInterrupt:
        handler.stop_listening()
