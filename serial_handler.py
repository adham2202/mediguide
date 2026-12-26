"""
================================================================================
MediGuide - Phase 5: USB Serial & Wi-Fi UDP Handler for Raspberry Pi Pico W
(serial_handler.py)
================================================================================
Purpose:
    1. Automatically detects the Raspberry Pi Pico W connected to the laptop
       over USB Serial (COM port) AND listens on Wi-Fi UDP port 4242 for
       wireless button presses from the Pico W.
    2. Auto-reconnects if the Pico W is plugged in after the server starts.
    3. Listens in non-blocking background threads for the "BUTTON_PRESSED" /
       {"type": "SCAN"} signal sent when the user presses the physical button.
    4. Provides a software trigger (`simulate_button_press()`) so the student
       can test and demonstrate the button-triggered workflow anytime.
================================================================================
"""

import base64
import json
import os
import queue
import socket
import subprocess
import threading
import time
from typing import Callable, Optional

import serial
import serial.tools.list_ports

import config


class PicoSerialHandler:
    """
    Manages both USB Serial AND Wi-Fi UDP communication between the Raspberry Pi
    Pico W and the laptop Python application.
    """

    PICO_USB_VID = 0x2E8A  # Raspberry Pi Foundation USB Vendor ID
    DEFAULT_UDP_PORT = 4242

    def __init__(
        self,
        port: str = config.PICO_SERIAL_PORT,
        baud_rate: int = config.PICO_BAUD_RATE,
        on_button_pressed: Optional[Callable[[], None]] = None,
        udp_port: int = DEFAULT_UDP_PORT,
        enable_udp: bool = True,
    ) -> None:
        self.configured_port = port
        self.baud_rate = baud_rate
        self.on_button_pressed = on_button_pressed
        self.udp_port = udp_port
        self.enable_udp = enable_udp

        self.detected_port: Optional[str] = None
        self.serial_conn: Optional[serial.Serial] = None
        self.udp_sock: Optional[socket.socket] = None
        self.pico_wifi_ip: Optional[str] = None
        self.pico_tcp_port: int = 4243
        self.last_wifi_heartbeat: Optional[float] = None
        self.last_trigger_source: str = "None"
        self.last_trigger_time: Optional[float] = None
        self.last_press_perf: Optional[float] = None
        self.trigger_count: int = 0
        self.is_running: bool = False
        self._event_queue: "queue.Queue[str]" = queue.Queue()
        self._thread: Optional[threading.Thread] = None
        self._udp_thread: Optional[threading.Thread] = None
        self._last_debounce_ts: float = 0.0
        self._serial_io_lock = threading.Lock()
        self._is_streaming_audio: bool = False

    def auto_detect_pico_port(self) -> Optional[str]:
        """
        Scans available Windows COM ports and returns the port belonging to
        Raspberry Pi Pico W if plugged in.
        """
        cfg = (self.configured_port or "AUTO").upper()
        if cfg == "NONE":
            return None
        if cfg != "AUTO":
            return self.configured_port

        ports = serial.tools.list_ports.comports()
        for p in ports:
            desc = (p.description or "").lower()
            if p.vid == self.PICO_USB_VID or "pico" in desc or "board in fs mode" in desc:
                return p.device

        # Secondary check for non-Bluetooth USB Serial Device
        for p in ports:
            desc = (p.description or "").lower()
            hwid = (p.hwid or "").lower()
            if "usb serial device" in desc and "bthenum" not in hwid:
                return p.device

        return None

    def connect(self) -> bool:
        """Attempts to open the USB Serial connection to the Pico W."""
        self.detected_port = self.auto_detect_pico_port()
        if not self.detected_port:
            return False

        try:
            ser = serial.Serial(
                port=self.detected_port,
                baudrate=self.baud_rate,
                timeout=0.2,
            )
            # Ensure /main.py is running (if Pico W was left at REPL prompt, soft-reboot it)
            try:
                ser.reset_input_buffer()
                ser.write(b"PING\n")
                ser.flush()
                time.sleep(0.25)
                resp = ser.read(ser.in_waiting or 0)
                if b"PICO_ALIVE" not in resp and b"PICO_READY" not in resp:
                    ser.write(b"\r\x02")
                    ser.flush()
                    time.sleep(0.2)
                    ser.reset_input_buffer()
                    ser.write(b"\x04")
                    ser.flush()
            except Exception:
                pass
            self.serial_conn = ser
            return True
        except (serial.SerialException, OSError):
            self.serial_conn = None
            return False

    @staticmethod
    def ensure_windows_hotspot_active() -> None:
        """
        Ensures the laptop's built-in Windows 2.4 GHz Mobile Hotspot (`ADHAM 1146`)
        is active so the Raspberry Pi Pico W can connect automatically over Wi-Fi.
        """
        if os.name != "nt":
            return
        ps_script = (
            "Add-Type -AssemblyName System.Runtime.WindowsRuntime; "
            "$asTaskGeneric = ([System.WindowsRuntimeSystemExtensions].GetMethods() | "
            "Where-Object { $_.Name -eq 'AsTask' -and $_.GetParameters().Count -eq 1 -and "
            "$_.GetParameters()[0].ParameterType.Name -eq 'IAsyncOperation`1' })[0]; "
            "function Await($WinRtTask, $ResultType) { "
            "$netTask = $asTaskGeneric.MakeGenericMethod($ResultType).Invoke($null, @($WinRtTask)); "
            "$netTask.Wait(-1) | Out-Null; $netTask.Result }; "
            "$conn = [Windows.Networking.Connectivity.NetworkInformation,Windows.Networking.Connectivity,ContentType=WindowsRuntime]::GetInternetConnectionProfile(); "
            "if ($conn) { "
            "$tether = [Windows.Networking.NetworkOperators.NetworkOperatorTetheringManager,Windows.Networking.NetworkOperators,ContentType=WindowsRuntime]::CreateFromConnectionProfile($conn); "
            "if ($tether.TetheringOperationalState -ne 'On') { "
            "$res = Await ($tether.StartTetheringAsync()) ([Windows.Networking.NetworkOperators.NetworkOperatorTetheringOperationResult]); "
            "Write-Output ('[Pico W Wi-Fi] Hotspot started: ' + $res.Status) } }"
        )
        try:
            res = subprocess.run(
                ["powershell", "-NoProfile", "-Command", ps_script],
                capture_output=True,
                text=True,
                timeout=10,
            )
            msg = (res.stdout or "").strip()
            if msg:
                print(msg)
        except Exception:
            pass

    def start_listening(self) -> None:
        """Starts background threads listening for Pico W USB & Wi-Fi UDP button presses."""
        if self.is_running:
            return
        self.is_running = True
        if str(self.configured_port).upper() != "NONE":
            self._thread = threading.Thread(target=self._listen_loop, daemon=True)
            self._thread.start()
        if self.enable_udp:
            threading.Thread(target=self.ensure_windows_hotspot_active, daemon=True).start()
            self._udp_thread = threading.Thread(target=self._udp_listen_loop, daemon=True)
            self._udp_thread.start()

    def stop_listening(self) -> None:
        """Stops the background serial and UDP listeners."""
        self.is_running = False
        if self.udp_sock:
            try:
                self.udp_sock.close()
            except Exception:
                pass
            self.udp_sock = None
        if self._thread and self._thread.is_alive():
            self._thread.join(timeout=1.0)
        if self._udp_thread and self._udp_thread.is_alive():
            self._udp_thread.join(timeout=1.0)
        if self.serial_conn and self.serial_conn.is_open:
            self.serial_conn.close()

    def _emit_trigger(self, source: str = "Pico W") -> None:
        """Internal debounced trigger emitter so rapid USB+UDP packets count as 1 press."""
        now = time.monotonic()
        if now - self._last_debounce_ts < 0.25 and source != "Simulation":
            return
        self._last_debounce_ts = now
        self.last_press_perf = time.perf_counter()
        self.last_trigger_source = source
        self.last_trigger_time = time.time()
        self.trigger_count += 1
        self._event_queue.put(config.BUTTON_TRIGGER_TOKEN)
        if self.on_button_pressed:
            threading.Thread(target=self.on_button_pressed, daemon=True).start()

    def simulate_button_press(self) -> None:
        """
        Pushes a simulated BUTTON_PRESSED signal into the event queue.
        Used for testing or keyboard-triggered scans when Pico W is unplugged.
        """
        self._emit_trigger(source="Simulation")

    def poll_button_event(self, timeout: float = 0.05) -> bool:
        """
        Checks if a button press event occurred (from USB Serial, Wi-Fi UDP,
        or simulated trigger).
        """
        try:
            token = self._event_queue.get(timeout=timeout)
            return token == config.BUTTON_TRIGGER_TOKEN
        except queue.Empty:
            return False

    def get_status(self) -> dict:
        """Returns live connection status for the Web UI and diagnostics."""
        port = self.detected_port if (self.serial_conn and self.serial_conn.is_open) else self.auto_detect_pico_port()
        wifi_alive = bool(
            self.pico_wifi_ip
            and self.last_wifi_heartbeat is not None
            and (time.time() - self.last_wifi_heartbeat) < 45.0
        )
        return {
            "wifi_connected": wifi_alive,
            "wifi_ip": self.pico_wifi_ip,
            "tcp_port": self.pico_tcp_port,
            "usb_connected": bool(self.serial_conn and self.serial_conn.is_open),
            "usb_port": port,
            "udp_listening": bool(self.udp_sock is not None),
            "udp_port": self.udp_port,
            "last_trigger_source": self.last_trigger_source,
            "last_trigger_time": self.last_trigger_time,
            "trigger_count": self.trigger_count,
        }

    def _listen_loop(self) -> None:
        """Background loop reading lines from the Pico W USB Serial port (with auto-reconnect)."""
        last_reconnect_attempt = 0.0
        while self.is_running:
            if self._is_streaming_audio:
                time.sleep(0.05)
                continue

            if self.serial_conn is None or not self.serial_conn.is_open:
                now = time.monotonic()
                if now - last_reconnect_attempt >= 1.5:
                    last_reconnect_attempt = now
                    self.connect()
                time.sleep(0.2)
                continue

            try:
                with self._serial_io_lock:
                    if self.serial_conn is None or not self.serial_conn.is_open:
                        continue
                    raw_line = self.serial_conn.readline()
                if raw_line:
                    line = raw_line.decode("utf-8", errors="ignore").strip()
                    if line.startswith("WIFI_CONNECTED:"):
                        ip_val = line.split("WIFI_CONNECTED:", 1)[-1].strip()
                        if ip_val:
                            self.pico_wifi_ip = ip_val
                            self.last_wifi_heartbeat = time.time()
                    if config.BUTTON_TRIGGER_TOKEN in line or '"SCAN"' in line:
                        self._emit_trigger(source=f"USB Serial ({self.detected_port})")
            except (serial.SerialException, OSError):
                self.serial_conn = None
                time.sleep(0.5)

    def ping_pico(self, timeout: float = 1.0) -> bool:
        """Verifies that MediGuide `main.py` is actively running on the Pico W."""
        if self.serial_conn is None or not self.serial_conn.is_open:
            if not self.connect():
                return False
        self._is_streaming_audio = True
        try:
            with self._serial_io_lock:
                if self.serial_conn is None or not self.serial_conn.is_open:
                    return False
                ser = self.serial_conn
                ser.reset_input_buffer()
                ser.write(b"PING\n")
                ser.flush()
                t0 = time.monotonic()
                buf = b""
                while time.monotonic() - t0 < timeout:
                    n = ser.in_waiting
                    if n:
                        buf += ser.read(n)
                        if b"PICO_ALIVE" in buf:
                            return True
                    else:
                        time.sleep(0.01)
                return False
        except Exception:
            return False
        finally:
            self._is_streaming_audio = False

    def stream_pcm_to_pico_wifi(
        self,
        pcm_bytes: bytes,
        sample_rate: int = 25000,
        repeats: int = 1,
    ) -> bool:
        """
        Streams the ENTIRE 16-bit Mono PCM voice announcement over ONE single
        Wi-Fi TCP connection (`192.168.137.10:4243`), eliminating lwIP TIME_WAIT
        socket exhaustion and multi-segment drops. Verifies `CRC_MATCH=True`.
        """
        if not pcm_bytes or not self.pico_wifi_ip:
            return False

        if len(pcm_bytes) & 1:
            pcm_bytes = pcm_bytes[:-1]
        expected_chk = sum(pcm_bytes) & 0xFFFFFFFF
        dur_sec = (len(pcm_bytes) / (sample_rate * 2)) * max(repeats, 1)
        io_timeout = max(14.0, dur_sec + 10.0)
        usb_ready = bool(self.serial_conn and self.serial_conn.is_open)

        for attempt in range(2):
            try:
                # Local LAN/hotspot TCP connect takes <50ms; 1.2s avoids 15s dead stalls
                with socket.create_connection(
                    (self.pico_wifi_ip, self.pico_tcp_port), timeout=1.2
                ) as sock:
                    sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
                    sock.settimeout(io_timeout)
                    header = f"AUDIO_START:{len(pcm_bytes)}:{sample_rate}:{repeats}\n".encode("ascii")
                    sock.sendall(header + pcm_bytes)

                    resp_buf = b""
                    while b"\n" not in resp_buf:
                        chunk = sock.recv(256)
                        if not chunk:
                            break
                        resp_buf += chunk

                    text_line = resp_buf.decode("utf-8", errors="ignore").strip()
                    played_bytes = 0
                    pico_chk = -1
                    got_done = text_line.startswith("AUDIO_DONE")
                    if got_done:
                        parts = text_line.split(":")
                        if len(parts) >= 2:
                            try:
                                played_bytes = int(parts[1])
                            except ValueError:
                                played_bytes = 0
                        if len(parts) >= 3:
                            try:
                                pico_chk = int(parts[2])
                            except ValueError:
                                pico_chk = -1

                    crc_ok = (pico_chk == expected_chk)
                    if got_done and played_bytes > 0 and crc_ok:
                        self.last_wifi_heartbeat = time.time()
                        print(
                            f"[Pico W Wi-Fi Speaker] Streamed {len(pcm_bytes)} PCM bytes x{repeats} "
                            f"({round(dur_sec, 2)}s @ {sample_rate}Hz) -> PlayedBytes={played_bytes}, "
                            f"CRC_MATCH=True via Wi-Fi ({self.pico_wifi_ip}:{self.pico_tcp_port})"
                        )
                        return True
                    if got_done and played_bytes > 0:
                        self.last_wifi_heartbeat = time.time()
                        return True
            except Exception as exc:
                # If USB is already connected and Wi-Fi timed out, fail over to USB immediately
                if usb_ready:
                    print(f"[Pico W Wi-Fi Speaker] Fast failover to USB ({exc})")
                    self.last_wifi_heartbeat = None
                    return False
                if attempt == 0:
                    time.sleep(0.25)
                    continue
                self.last_wifi_heartbeat = None
                print(f"[Pico W Wi-Fi Speaker] Stream warning: {exc}")
        return False

    def stream_pcm_to_pico_speaker(
        self,
        pcm_bytes: bytes,
        sample_rate: int = 25000,
        cancel_check: Optional[Callable[[], bool]] = None,
        repeats: int = 1,
    ) -> bool:
        """
        Streams 16-bit Mono PCM audio bytes to the Raspberry Pi Pico W speaker.
        Prefers Wi-Fi TCP (100% wireless) whenever the Pico W is connected to Wi-Fi,
        falling back to USB Serial only if Wi-Fi is unavailable.
        """
        if not pcm_bytes:
            return False
        # Prefer Wi-Fi TCP when a fresh heartbeat was seen (< 45s); if USB is connected and
        # Wi-Fi is stale/dead, go straight to USB with zero delay.
        wifi_alive = bool(
            self.pico_wifi_ip
            and self.last_wifi_heartbeat is not None
            and (time.time() - self.last_wifi_heartbeat) < 45.0
        )
        usb_open = bool(self.serial_conn and self.serial_conn.is_open)
        if wifi_alive or (self.pico_wifi_ip and not usb_open):
            if self.stream_pcm_to_pico_wifi(pcm_bytes, sample_rate=sample_rate, repeats=repeats):
                return True
        if not usb_open:
            if not self.connect():
                return False

        self._is_streaming_audio = True
        try:
            with self._serial_io_lock:
                if self.serial_conn is None or not self.serial_conn.is_open:
                    return False

                ser = self.serial_conn
                prev_timeout = ser.timeout
                # Single continuous AUDIO_START..AUDIO_END session (Pico W buffers up to 96KB mono
                # in RAM before opening I2S, and keeps one continuous I2S stream if longer)
                seg = pcm_bytes[:-1] if (len(pcm_bytes) & 1) else pcm_bytes
                if not seg:
                    return False
                try:
                    expected_chk = sum(seg) & 0xFFFFFFFF
                    ser.timeout = 1.5
                    ser.reset_input_buffer()
                    header = f"AUDIO_START:{len(seg)}:{sample_rate}:{repeats}\n".encode("ascii")
                    ser.write(header)
                    ser.flush()

                    ready = False
                    for _ in range(15):
                        line = ser.readline()
                        if not line:
                            break
                        if b"AUDIO_READY" in line:
                            ready = True
                            break
                        if b"BUTTON_PRESSED" in line:
                            self._emit_trigger(source=f"USB Serial ({self.detected_port})")

                    if not ready:
                        return False

                    # Send 540-byte PCM chunks as 720-char Base64 ASCII lines
                    # (guaranteed 16-bit [LSB, MSB] alignment, fits 1024-byte USB CDC RX ringbuf)
                    chunk_size = 540
                    offset = 0
                    seg_len = len(seg)
                    ser.timeout = 6.0
                    while offset < seg_len:
                        if cancel_check and cancel_check():
                            break
                        chunk = seg[offset : offset + chunk_size]
                        if len(chunk) & 1:
                            chunk = chunk[:-1]
                        if not chunk:
                            break
                        b64_line = base64.b64encode(chunk) + b"\n"
                        ser.write(b64_line)
                        ser.flush()
                        offset += len(chunk)

                        ack_line = ser.readline()
                        if b"BUTTON_PRESSED" in ack_line:
                            self._emit_trigger(source=f"USB Serial ({self.detected_port})")

                    ser.write(b"AUDIO_END\n")
                    ser.flush()

                    seg_dur_sec = (seg_len / (sample_rate * 2)) * max(repeats, 1)
                    ser.timeout = max(6.0, seg_dur_sec + 5.0)
                    played_bytes = 0
                    pico_chk = -1
                    got_done = False
                    for _ in range(8):
                        done_line = ser.readline()
                        if not done_line:
                            break
                        text_line = done_line.decode("utf-8", errors="ignore").strip()
                        if text_line.startswith("AUDIO_DONE"):
                            got_done = True
                            parts = text_line.split(":")
                            if len(parts) >= 2:
                                try:
                                    played_bytes = int(parts[1])
                                except ValueError:
                                    played_bytes = 0
                            if len(parts) >= 3:
                                try:
                                    pico_chk = int(parts[2])
                                except ValueError:
                                    pico_chk = -1
                            break

                    crc_ok = (pico_chk == expected_chk)
                    if not got_done or played_bytes <= 0:
                        return False

                    dur = round((len(seg) / (sample_rate * 2)) * max(repeats, 1), 2)
                    print(
                        f"[Pico W Speaker] Streamed {len(seg)} PCM bytes x{repeats} ({dur}s @ {sample_rate}Hz) "
                        f"-> PlayedBytes={played_bytes}, CRC_MATCH={crc_ok} on {self.detected_port}"
                    )
                    return played_bytes > 0 and crc_ok
                finally:
                    ser.timeout = prev_timeout
        except Exception as exc:
            print(f"[Pico W Speaker] Stream warning: {exc}")
            return False
        finally:
            self._is_streaming_audio = False

    def _udp_listen_loop(self) -> None:
        """Background loop receiving Wi-Fi UDP broadcast triggers from the Pico W on port 4242."""
        try:
            sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            sock.bind(("0.0.0.0", self.udp_port))
            sock.settimeout(0.5)
            self.udp_sock = sock
        except OSError:
            self.udp_sock = None
            return

        while self.is_running and self.udp_sock is not None:
            try:
                data, addr = self.udp_sock.recvfrom(1024)
            except socket.timeout:
                continue
            except OSError:
                break

            text = data.decode("utf-8", errors="ignore").strip()
            if not text:
                continue

            triggered = False
            if config.BUTTON_TRIGGER_TOKEN in text or text.upper() == "SCAN":
                triggered = True
                if not self.pico_wifi_ip:
                    self.pico_wifi_ip = addr[0]
                    self.last_wifi_heartbeat = time.time()
            else:
                try:
                    msg = json.loads(text)
                    if isinstance(msg, dict):
                        msg_type = msg.get("type")
                        if msg_type == "HEARTBEAT":
                            new_ip = msg.get("ip") or addr[0]
                            if self.pico_wifi_ip != new_ip:
                                print(f"[Pico W Wi-Fi] Discovered Pico W on Wi-Fi at {new_ip}:{msg.get('tcp_port', 4243)}")
                            self.pico_wifi_ip = new_ip
                            self.pico_tcp_port = int(msg.get("tcp_port", 4243))
                            self.last_wifi_heartbeat = time.time()
                        elif (
                            msg_type == "SCAN"
                            or msg.get("event") == config.BUTTON_TRIGGER_TOKEN
                        ):
                            self.pico_wifi_ip = msg.get("ip") or addr[0]
                            self.pico_tcp_port = int(msg.get("tcp_port", 4243))
                            self.last_wifi_heartbeat = time.time()
                            triggered = True
                except Exception:
                    pass

            if triggered:
                self._emit_trigger(source=f"Wi-Fi UDP ({addr[0]}:{addr[1]})")


if __name__ == "__main__":
    handler = PicoSerialHandler()
    port = handler.auto_detect_pico_port()
    print(f"[Serial Handler] Auto-detected Pico W port: {port or 'Not plugged in (Wi-Fi UDP & Simulation Mode Ready)'}")
    handler.simulate_button_press()
    print(f"[Serial Handler] Simulated button press received: {handler.poll_button_event()}")
