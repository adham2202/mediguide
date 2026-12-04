"""
================================================================================
MediGuide - Phase 5: Raspberry Pi Pico W Wireless (Wi-Fi) Speaker & Button
(pico/main.py)
================================================================================
Wireless Architecture (No USB Data Cable Needed Once Flashed):
    1. Connects automatically to `WIFI_SSID` (`ADHAM 1146` 2.4 GHz Hotspot).
    2. Broadcasts a UDP HEARTBEAT every 3s on port `4242` so the laptop
       auto-discovers the Pico W's Wi-Fi IP address (`192.168.137.x`).
    3. Sends `{"type": "SCAN", "event": "BUTTON_PRESSED"}` 3x over Wi-Fi UDP
       when the pushbutton (GP15, GP22, or BOOTSEL) is pressed.
    4. Runs a single-connection Wi-Fi TCP Audio Server on port `4243` to receive
       an entire voice message (short or 12+ seconds long), verify checksum,
       expand in-place to I2S.STEREO @ 15,625 Hz (exact integer PIO divider
       125.000 = zero fractional BCLK jitter!), and play over MAX98357A.
================================================================================
"""

import gc
import sys
import time

try:
    from machine import Pin, I2S
    import math
    import micropython
    import struct
    import ubinascii
    import uselect

    RUNNING_ON_PICO = True
except ImportError:
    RUNNING_ON_PICO = False

try:
    import ujson as json
except ImportError:
    import json

try:
    import secrets

    WIFI_SSID = getattr(secrets, "WIFI_SSID", "")
    WIFI_PASSWORD = getattr(secrets, "WIFI_PASSWORD", "")
    LAPTOP_IP = getattr(secrets, "LAPTOP_IP", "192.168.137.1")
    UDP_PORT = getattr(secrets, "UDP_PORT", 4242)
    TCP_AUDIO_PORT = getattr(secrets, "TCP_AUDIO_PORT", 4243)
    BUTTON_PINS = getattr(secrets, "BUTTON_PINS", [15, 22])
    I2S_SCK_PIN = getattr(secrets, "I2S_SCK_PIN", 16)  # Pin 21 (BCLK)
    I2S_WS_PIN = getattr(secrets, "I2S_WS_PIN", 17)   # Pin 22 (LRC)
    I2S_SD_PIN = getattr(secrets, "I2S_SD_PIN", 18)   # Pin 24 (DIN)
    AUDIO_SAMPLE_RATE = getattr(secrets, "AUDIO_SAMPLE_RATE", 15625)
except ImportError:
    WIFI_SSID = ""
    WIFI_PASSWORD = ""
    LAPTOP_IP = "192.168.137.1"
    UDP_PORT = 4242
    TCP_AUDIO_PORT = 4243
    BUTTON_PINS = [15, 22]
    I2S_SCK_PIN = 16
    I2S_WS_PIN = 17
    I2S_SD_PIN = 18
    AUDIO_SAMPLE_RATE = 15625

DEBOUNCE_MS = 250

# Pre-allocate contiguous PCM RAM buffer before Wi-Fi allocates heap
try:
    PCM_RAM = bytearray(96000)  # Holds up to 48,000 Mono bytes -> expanded to 96,000 Stereo bytes
except MemoryError:
    PCM_RAM = bytearray(64000)


if RUNNING_ON_PICO:
    @micropython.viper
    def expand_mono_to_stereo_in_place(buf: ptr16, num_samples: int):
        """Expands `num_samples` 16-bit mono samples in-place to [L=v, R=v] stereo."""
        i = num_samples - 1
        while i >= 0:
            v = buf[i]
            dst = i * 2
            buf[dst] = v
            buf[dst + 1] = v
            i -= 1
else:
    def expand_mono_to_stereo_in_place(buf, num_samples: int) -> None:
        pass


def enable_low_noise_3v3_regulator() -> None:
    """Forces RT6150B 3.3V regulator from PFM into low-ripple PWM mode."""
    if not RUNNING_ON_PICO:
        return
    try:
        Pin("WL_GPIO1", Pin.OUT).value(1)
    except Exception:
        pass


def ticks_ms() -> int:
    if hasattr(time, "ticks_ms"):
        return time.ticks_ms()
    return int(time.time() * 1000)


def ticks_diff(now_val: int, old_val: int) -> int:
    if hasattr(time, "ticks_diff"):
        return time.ticks_diff(now_val, old_val)
    return now_val - old_val


def sleep_ms(ms: int) -> None:
    if hasattr(time, "sleep_ms"):
        time.sleep_ms(ms)
    else:
        time.sleep(ms / 1000.0)


def open_i2s_speaker(rate: int = AUDIO_SAMPLE_RATE):
    """
    Opens Pico W hardware I2S in STEREO mode @ 15,625 Hz:
      15,625 * 64 = 1,000,000 Hz -> RP2040 125 MHz PIO divider = 125.000 (0 jitter!)
    """
    if not RUNNING_ON_PICO:
        return None
    try:
        return I2S(
            0,
            sck=Pin(I2S_SCK_PIN),
            ws=Pin(I2S_WS_PIN),
            sd=Pin(I2S_SD_PIN),
            mode=I2S.TX,
            bits=16,
            format=I2S.STEREO,
            rate=rate,
            ibuf=32768,
        )
    except Exception:
        return None


def play_i2s_ack_beep() -> None:
    """Emits a brief integer-clocked startup chime on the MAX98357A speaker."""
    if not RUNNING_ON_PICO:
        return
    audio_out = open_i2s_speaker(15625)
    if audio_out is None:
        return
    try:
        num_frames = int(15625 * 0.14)
        buf = bytearray(num_frames * 4)
        for i in range(num_frames):
            freq = 784.0 if i < (num_frames // 2) else 1046.5
            val = int(7000 * math.sin(2.0 * math.pi * freq * (i / 15625.0)))
            struct.pack_into("<hh", buf, i * 4, val, val)
        audio_out.write(bytearray(1024))
        audio_out.write(buf)
        audio_out.write(bytearray(1024))
        sleep_ms(220)
    except Exception:
        pass
    finally:
        try:
            audio_out.deinit()
        except Exception:
            pass


def _flush_mono_buffer_as_stereo(audio_out, pcm_mv, pos: int, rate: int, repeats: int):
    """Expands `pos` mono bytes (even) in-place to `pos * 2` stereo bytes and plays via I2S."""
    even_pos = pos & ~1
    if even_pos <= 0:
        return audio_out, 0, 0
    chk = sum(pcm_mv[0:even_pos]) & 0xFFFFFFFF
    num_samples = even_pos // 2
    expand_mono_to_stereo_in_place(PCM_RAM, num_samples)
    stereo_bytes = even_pos * 2

    if audio_out is None:
        audio_out = open_i2s_speaker(rate)
        if audio_out is not None:
            audio_out.write(bytearray(1024))

    played = 0
    if audio_out is not None:
        for r in range(repeats):
            audio_out.write(pcm_mv[0:stereo_bytes])
            played += stereo_bytes
            if r < repeats - 1:
                audio_out.write(bytearray(15624))  # ~0.25s silence @ 15,625 Hz stereo

    return audio_out, played, chk


def receive_and_play_pcm_stream(rate: int, repeats: int, led) -> None:
    """USB Serial Base64 fallback audio receiver."""
    if not RUNNING_ON_PICO:
        sys.stdout.write("AUDIO_DONE:0:0\n")
        return

    gc.collect()
    audio_out = None
    micropython.kbd_intr(-1)
    led.value(1)
    sys.stdout.write("AUDIO_READY\n")

    half_cap = (len(PCM_RAM) // 2) & ~1
    pcm_mv = memoryview(PCM_RAM)
    pos = 0
    total_played = 0
    chk = 0
    rep_count = repeats if repeats >= 1 else 1

    try:
        while True:
            line = sys.stdin.readline()
            if not line:
                break
            trimmed = line.strip()
            if not trimmed:
                continue
            if trimmed == "AUDIO_END":
                break
            try:
                pcm = ubinascii.a2b_base64(trimmed)
                usable_len = len(pcm) & ~1
                if usable_len > 0:
                    if pos + usable_len > half_cap:
                        audio_out, played_seg, seg_chk = _flush_mono_buffer_as_stereo(
                            audio_out, pcm_mv, pos, rate, 1
                        )
                        chk = (chk + seg_chk) & 0xFFFFFFFF
                        total_played += played_seg
                        pos = 0
                    if usable_len <= half_cap:
                        PCM_RAM[pos : pos + usable_len] = pcm[:usable_len]
                        pos += usable_len
            except Exception:
                pass
            sys.stdout.write("K\n")

        if pos > 0:
            audio_out, played_seg, seg_chk = _flush_mono_buffer_as_stereo(
                audio_out, pcm_mv, pos, rate, rep_count
            )
            chk = (chk + seg_chk) & 0xFFFFFFFF
            total_played += played_seg

        if audio_out is not None:
            audio_out.write(bytearray(4096))
            sleep_ms(280)
    except Exception:
        pass
    finally:
        micropython.kbd_intr(3)
        if audio_out is not None:
            try:
                audio_out.deinit()
            except Exception:
                pass
        led.value(0)
        gc.collect()
        sys.stdout.write("AUDIO_DONE:%d:%d\n" % (total_played, chk))


def _tcp_read_line(client) -> str:
    """Reads one newline-terminated ASCII header line from a TCP client socket."""
    buf = bytearray()
    while len(buf) < 128:
        ch = client.recv(1)
        if not ch or ch == b"\n":
            break
        if ch != b"\r":
            buf.extend(ch)
    return buf.decode("utf-8", "ignore").strip()


def check_incoming_wifi_tcp(tcp_srv, led) -> None:
    """
    Single-connection Wi-Fi TCP Audio Server on port 4243:
      Receives the entire voice announcement (short or 12+ seconds) over ONE
      TCP socket (`AUDIO_START:<total_bytes>:<rate>:<repeats>\n` + raw 16-bit
      Mono PCM bytes):
        - If total_bytes <= half_cap: loads all bytes into PCM_RAM first, then
          plays `repeats` times with Wi-Fi idle.
        - If total_bytes > half_cap: pre-buffers 24,576 mono bytes (49,152 stereo)
          to fill the 32KB I2S DMA buffer, then streams remaining 4,096-byte
          blocks seamlessly over the same TCP socket with even-byte carry
          preservation so 16-bit [LSB, MSB] alignment never shifts!
    """
    if tcp_srv is None:
        return
    try:
        client, _addr = tcp_srv.accept()
    except OSError:
        return

    gc.collect()
    audio_out = None
    led.value(1)
    total_played = 0
    chk = 0

    try:
        client.settimeout(8.0)
        header = _tcp_read_line(client)
        if not header.startswith("AUDIO_START:"):
            client.send(b"AUDIO_DONE:0:0\n")
            return

        parts = header.split(":")
        total_bytes = int(parts[1]) if len(parts) > 1 else 0
        rate = int(parts[2]) if len(parts) > 2 else AUDIO_SAMPLE_RATE
        repeats = int(parts[3]) if len(parts) > 3 else 1
        rep_count = repeats if repeats >= 1 else 1

        half_cap = (len(PCM_RAM) // 2) & ~1
        pcm_mv = memoryview(PCM_RAM)
        remaining = total_bytes
        pos = 0
        # For long streams > half_cap: pre-buffer 24,576 mono bytes first, then 4,096 blocks
        block_target = half_cap if total_bytes <= half_cap else min(24576, half_cap)

        while remaining > 0:
            space = block_target - pos
            if space <= 0:
                rem_odd = pos & 1
                carry_byte = PCM_RAM[pos - 1] if rem_odd else 0
                even_pos = pos - rem_odd
                if even_pos > 0:
                    audio_out, played_seg, seg_chk = _flush_mono_buffer_as_stereo(
                        audio_out, pcm_mv, even_pos, rate, 1
                    )
                    chk = (chk + seg_chk) & 0xFFFFFFFF
                    total_played += played_seg
                if rem_odd:
                    PCM_RAM[0] = carry_byte
                    pos = 1
                else:
                    pos = 0
                block_target = min(4096, half_cap)
                space = block_target - pos

            to_read = 2048 if remaining > 2048 else remaining
            if to_read > space:
                to_read = space
            data = client.recv(to_read)
            if not data:
                break
            n = len(data)
            PCM_RAM[pos : pos + n] = data
            pos += n
            remaining -= n

        usable = pos & ~1
        if usable > 0:
            audio_out, played_seg, seg_chk = _flush_mono_buffer_as_stereo(
                audio_out, pcm_mv, usable, rate, rep_count if total_played == 0 else 1
            )
            chk = (chk + seg_chk) & 0xFFFFFFFF
            total_played += played_seg

        if audio_out is not None:
            audio_out.write(bytearray(4096))
            sleep_ms(300)

        client.send(("AUDIO_DONE:%d:%d\n" % (total_played, chk)).encode("ascii"))
    except Exception:
        try:
            client.send(b"AUDIO_DONE:0:0\n")
        except Exception:
            pass
    finally:
        if audio_out is not None:
            try:
                audio_out.deinit()
            except Exception:
                pass
        try:
            client.close()
        except Exception:
            pass
        led.value(0)
        gc.collect()


def init_wifi_udp():
    """Connects Raspberry Pi Pico W cleanly to Wi-Fi and returns (wlan, udp_sock)."""
    if not RUNNING_ON_PICO or not WIFI_SSID:
        return None, None
    try:
        import network
        import socket

        wlan = network.WLAN(network.STA_IF)
        wlan.active(False)
        sleep_ms(200)
        wlan.active(True)

        for _attempt in range(2):
            if wlan.isconnected():
                break
            sys.stdout.write("WIFI_CONNECTING:%s\n" % WIFI_SSID)
            wlan.connect(WIFI_SSID, WIFI_PASSWORD)
            for _ in range(24):
                st = wlan.status()
                if st == 3 or st < 0:
                    break
                sleep_ms(500)
            if wlan.isconnected():
                break
            sleep_ms(500)

        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
        except Exception:
            pass

        if wlan.isconnected():
            sys.stdout.write("WIFI_CONNECTED:%s\n" % wlan.ifconfig()[0])
            send_wifi_heartbeat(wlan, sock)
        else:
            sys.stdout.write("WIFI_STATUS:%s\n" % wlan.status())
        return wlan, sock
    except Exception:
        return None, None


def init_tcp_audio_server(port: int = TCP_AUDIO_PORT):
    """Creates non-blocking Wi-Fi TCP audio server socket on port 4243."""
    if not RUNNING_ON_PICO or not WIFI_SSID:
        return None
    try:
        import socket

        srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        try:
            srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        except Exception:
            pass
        srv.bind(("0.0.0.0", port))
        srv.listen(2)
        srv.setblocking(False)
        return srv
    except Exception:
        return None


def send_wifi_heartbeat(wlan, sock) -> None:
    """Broadcasts Pico W Wi-Fi IP and TCP audio port to laptop on UDP port 4242."""
    if sock is None or wlan is None:
        return
    try:
        if not wlan.isconnected():
            if WIFI_SSID and wlan.status() not in (1, 2):
                wlan.connect(WIFI_SSID, WIFI_PASSWORD)
            return
        ip = wlan.ifconfig()[0]
        payload = json.dumps(
            {"type": "HEARTBEAT", "ip": ip, "tcp_port": TCP_AUDIO_PORT}
        ).encode("utf-8")
        if LAPTOP_IP:
            sock.sendto(payload, (LAPTOP_IP, UDP_PORT))
        sock.sendto(payload, ("255.255.255.255", UDP_PORT))
    except Exception:
        pass


def send_trigger_all_transports(wlan, sock, press_count: int) -> None:
    """Sends BUTTON_PRESSED over Wi-Fi UDP (3x redundancy) and USB Serial."""
    sys.stdout.write("BUTTON_PRESSED\n")
    if sock is not None and wlan is not None:
        try:
            if wlan.isconnected():
                ip = wlan.ifconfig()[0]
                payload = json.dumps(
                    {
                        "type": "SCAN",
                        "event": "BUTTON_PRESSED",
                        "ip": ip,
                        "tcp_port": TCP_AUDIO_PORT,
                        "count": press_count,
                    }
                ).encode("utf-8")
                for _ in range(3):
                    if LAPTOP_IP:
                        sock.sendto(payload, (LAPTOP_IP, UDP_PORT))
                    sock.sendto(payload, ("255.255.255.255", UDP_PORT))
                    sleep_ms(15)
        except Exception:
            pass


def is_any_button_pressed(buttons) -> bool:
    for btn in buttons:
        if btn.value() == 0:
            return True
    try:
        import rp2

        if hasattr(rp2, "bootsel_button") and rp2.bootsel_button() == 1:
            return True
    except Exception:
        pass
    return False


def check_incoming_serial_command(poller, led) -> None:
    """Non-blocking USB Serial command check (PING / AUDIO_START / BEEP)."""
    if poller is None:
        return
    if not poller.poll(0):
        return
    try:
        line = sys.stdin.readline()
        if not line:
            return
        cmd = line.strip()
        if cmd == "PING":
            sys.stdout.write("PICO_ALIVE\n")
        elif cmd.startswith("AUDIO_START:"):
            parts = cmd.split(":")
            rate = int(parts[2]) if len(parts) > 2 else AUDIO_SAMPLE_RATE
            repeats = int(parts[3]) if len(parts) > 3 else 1
            receive_and_play_pcm_stream(rate, repeats, led)
        elif cmd == "BEEP":
            play_i2s_ack_beep()
    except Exception:
        pass


def run_pico_firmware() -> None:
    if not RUNNING_ON_PICO:
        print("[Pico Firmware] This file is designed to run on Raspberry Pi Pico W (MicroPython).")
        return

    buttons = [Pin(pin_num, Pin.IN, Pin.PULL_UP) for pin_num in BUTTON_PINS]
    try:
        led = Pin("LED", Pin.OUT)
    except Exception:
        led = Pin(25, Pin.OUT)

    for _ in range(3):
        led.value(1)
        sleep_ms(90)
        led.value(0)
        sleep_ms(90)

    wlan, udp_sock = init_wifi_udp()
    tcp_srv = init_tcp_audio_server(TCP_AUDIO_PORT)
    send_wifi_heartbeat(wlan, udp_sock)

    poller = None
    try:
        poller = uselect.poll()
        poller.register(sys.stdin, uselect.POLLIN)
    except Exception:
        poller = None

    sys.stdout.write("PICO_READY\n")
    last_press_ticks = 0
    last_heartbeat_ticks = ticks_ms()
    press_count = 0

    while True:
        try:
            # 1. Check incoming Wi-Fi TCP speaker stream (port 4243) & USB Serial
            check_incoming_wifi_tcp(tcp_srv, led)
            check_incoming_serial_command(poller, led)

            # 2. Check physical push button (GP15 / GP22 / BOOTSEL)
            if is_any_button_pressed(buttons):
                now_ticks = ticks_ms()
                if ticks_diff(now_ticks, last_press_ticks) > DEBOUNCE_MS:
                    last_press_ticks = now_ticks
                    press_count += 1
                    led.value(1)

                    send_trigger_all_transports(wlan, udp_sock, press_count)

                    while is_any_button_pressed(buttons):
                        sleep_ms(20)
                    led.value(0)

            # 3. Send Wi-Fi UDP heartbeat + gentle LED blink every 2 seconds
            now_ticks = ticks_ms()
            if ticks_diff(now_ticks, last_heartbeat_ticks) >= 2000:
                last_heartbeat_ticks = now_ticks
                send_wifi_heartbeat(wlan, udp_sock)
                led.value(1)
                sleep_ms(25)
                led.value(0)

            sleep_ms(10)
        except Exception:
            sleep_ms(20)


if __name__ == "__main__":
    run_pico_firmware()
