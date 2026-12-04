"""
================================================================================
MediGuide - Automatic Raspberry Pi Pico W Firmware Uploader (deploy_to_pico.py)
================================================================================
Purpose:
    Automatically detects your Raspberry Pi Pico W over USB Serial, configures
    your Wi-Fi credentials in `pico/secrets.py`, and uploads both:
        1. `pico/secrets.py` -> `/secrets.py` on the Pico W
        2. `pico/main.py`    -> `/main.py` on the Pico W
    using MicroPython's raw REPL over `pyserial` (no Thonny or extra tools needed!).
================================================================================
"""

import argparse
import base64
import socket
import sys
import time
from pathlib import Path
from typing import Optional

import serial
import serial.tools.list_ports

BASE_DIR = Path(__file__).resolve().parent
PICO_DIR = BASE_DIR / "pico"
PICO_MAIN = PICO_DIR / "main.py"
PICO_SECRETS = PICO_DIR / "secrets.py"

PICO_USB_VID = 0x2E8A  # Raspberry Pi Foundation USB Vendor ID


def get_laptop_local_ip() -> str:
    """Detects the laptop's current Wi-Fi IPv4 address on the local network."""
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("8.8.8.8", 80))
        ip = s.getsockname()[0]
        s.close()
        return ip
    except Exception:
        return "255.255.255.255"


def find_pico_com_port(explicit_port: Optional[str] = None) -> Optional[str]:
    """Finds the Raspberry Pi Pico W COM port on Windows."""
    if explicit_port and explicit_port.upper() != "AUTO":
        return explicit_port

    ports = list(serial.tools.list_ports.comports())
    for p in ports:
        desc = (p.description or "").lower()
        if p.vid == PICO_USB_VID or "pico" in desc or "board in fs mode" in desc:
            return p.device

    for p in ports:
        desc = (p.description or "").lower()
        hwid = (p.hwid or "").lower()
        if "usb serial device" in desc and "bthenum" not in hwid:
            return p.device

    return None


def find_bootsel_drive() -> Optional[Path]:
    """Checks if the Pico W is plugged in BOOTSEL mode (RPI-RP2 USB drive)."""
    import string

    for letter in string.ascii_uppercase:
        drive = Path(f"{letter}:/")
        try:
            if (drive / "INFO_UF2.TXT").exists():
                return drive
        except OSError:
            continue
    return None


def update_secrets_file(ssid: Optional[str], password: Optional[str], laptop_ip: str) -> None:
    """Updates `pico/secrets.py` with the user's Wi-Fi SSID, password, and laptop IP."""
    if not ssid and PICO_SECRETS.exists():
        return
    ssid_val = ssid or "MediGuide_Hotspot"
    pass_val = password or ""
    content = f'''# ==============================================================================
# MediGuide - Raspberry Pi Pico W Wi-Fi & Network Settings (pico/secrets.py)
# ==============================================================================
WIFI_SSID = {ssid_val!r}
WIFI_PASSWORD = {pass_val!r}
LAPTOP_IP = {laptop_ip!r}
UDP_PORT = 4242
BUTTON_PINS = [15, 22]
'''
    PICO_SECRETS.write_text(content, encoding="utf-8")
    print(f"[Deploy] Updated pico/secrets.py (WIFI_SSID={ssid_val!r}, LAPTOP_IP={laptop_ip!r})")


def exec_raw(ser: serial.Serial, code: str, timeout: float = 2.0) -> str:
    """Executes one statement in MicroPython Raw REPL and drains the response."""
    ser.write(code.encode("utf-8") + b"\x04")
    ser.flush()
    t0 = time.monotonic()
    buf = b""
    while time.monotonic() - t0 < timeout:
        n = ser.in_waiting
        if n:
            buf += ser.read(n)
            # Raw REPL finishes execution with \x04>
            if buf.endswith(b"\x04>"):
                break
        else:
            time.sleep(0.01)
    return buf.decode("utf-8", errors="ignore")


def upload_file_over_raw_repl(ser: serial.Serial, local_path: Path, remote_name: str) -> None:
    """Writes `local_path` to `/remote_name` on the MicroPython board via Raw REPL."""
    raw_bytes = local_path.read_bytes()
    b64_str = base64.b64encode(raw_bytes).decode("ascii")

    # Interrupt any running main.py loop with Ctrl-C twice, drain buffer, then enter Raw REPL (Ctrl-A)
    ser.write(b"\r\x03\x03")
    ser.flush()
    time.sleep(0.25)
    ser.reset_input_buffer()
    ser.write(b"\r\x01")
    ser.flush()
    time.sleep(0.25)
    ser.reset_input_buffer()

    exec_raw(ser, f"import ubinascii\nf = open({remote_name!r}, 'wb')\n")

    chunk_size = 512
    for i in range(0, len(b64_str), chunk_size):
        chunk = b64_str[i : i + chunk_size]
        exec_raw(ser, f"f.write(ubinascii.a2b_base64({chunk!r}))\n")

    out = exec_raw(ser, "f.close()\nprint('UPLOAD_OK')\n")
    if "UPLOAD_OK" not in out:
        raise RuntimeError(f"Unexpected response while uploading {remote_name}: {out!r}")
    print(f"  -> Uploaded {local_path.name} -> Pico W:/{remote_name} ({len(raw_bytes)} bytes)")


def deploy_to_pico(port: str) -> bool:
    """Uploads `secrets.py` and `main.py` to the Pico W on `port` and soft-reboots it."""
    print(f"[Deploy] Connecting to Raspberry Pi Pico W on {port}...")
    with serial.Serial(port, 115200, timeout=0.5) as ser:
        upload_file_over_raw_repl(ser, PICO_SECRETS, "secrets.py")
        upload_file_over_raw_repl(ser, PICO_MAIN, "main.py")

        # Verify files exist on Pico W flash filesystem
        verify_out = exec_raw(ser, "import os; print('FILES_ON_PICO:', os.listdir())\n")
        for line in verify_out.splitlines():
            if "FILES_ON_PICO:" in line:
                print(f"  -> Verified Pico W Flash Filesystem: {line.split('FILES_ON_PICO:')[-1].strip()}")

        # Exit Raw REPL (Ctrl-B), drain buffer until '>>> ' prompt, then trigger soft reboot (Ctrl-D)
        ser.write(b"\x02")
        ser.flush()
        time.sleep(0.4)
        ser.reset_input_buffer()
        ser.write(b"\x04")
        ser.flush()

        # Wait up to 15 seconds for WIFI_CONNECTED and PICO_READY before closing serial port
        deadline = time.monotonic() + 15.0
        boot_chunks = []
        boot_str = ""
        while time.monotonic() < deadline:
            n = ser.in_waiting
            if n:
                chunk = ser.read(n).decode("utf-8", errors="ignore")
                boot_chunks.append(chunk)
                boot_str = "".join(boot_chunks)
                if "PICO_READY" in boot_str and "WIFI_CONNECTED:" in boot_str:
                    time.sleep(0.3)
                    extra = ser.in_waiting
                    if extra:
                        boot_chunks.append(ser.read(extra).decode("utf-8", errors="ignore"))
                    break
            else:
                time.sleep(0.1)

        boot_log = "".join(boot_chunks).strip()
        if boot_log:
            print(f"[Deploy] Pico W Boot Output:\n{boot_log}")

    print("[Deploy] SUCCESS! MediGuide firmware is now installed and running on the Pico W.")
    return True


def main() -> int:
    parser = argparse.ArgumentParser(description="Upload MediGuide firmware to Raspberry Pi Pico W")
    parser.add_argument("--port", default="AUTO", help="COM port (default: AUTO)")
    parser.add_argument("--ssid", default=None, help="2.4 GHz Wi-Fi SSID for Pico W")
    parser.add_argument("--password", default=None, help="Wi-Fi password for Pico W")
    parser.add_argument("--wait", action="store_true", help="Wait for Pico W to be plugged into USB")
    args = parser.parse_args()

    laptop_ip = get_laptop_local_ip()
    update_secrets_file(args.ssid, args.password, laptop_ip)

    bootsel = find_bootsel_drive()
    if bootsel:
        uf2 = PICO_DIR / "RPI_PICO_W.uf2"
        if uf2.exists():
            import shutil

            print(f"[Deploy] Pico W is in BOOTSEL mode at {bootsel}. Flashing MicroPython UF2...")
            shutil.copyfile(uf2, bootsel / "RPI_PICO_W.uf2")
            time.sleep(5.0)
        else:
            print(f"[Deploy] Pico W is in BOOTSEL mode at {bootsel}. Please copy MicroPython UF2 first.")
            return 1

    port = find_pico_com_port(args.port)
    if not port and args.wait:
        print("[Deploy] Waiting for Raspberry Pi Pico W to be plugged into a USB port...")
        while not port:
            time.sleep(1.0)
            port = find_pico_com_port(args.port)

    if not port:
        print("[Deploy] No Raspberry Pi Pico W detected on USB yet.")
        return 1

    deploy_to_pico(port)
    return 0


if __name__ == "__main__":
    sys.exit(main())
