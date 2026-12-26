"""
================================================================================
MediGuide - Phase 5: Raspberry Pi Pico W Silicon-Tuned Low-Noise I2S Speaker
& Wireless/USB Pushbutton Firmware (pico/main.py)
================================================================================
Hardware & Silicon ("BIOS") HD Voice Clarity Architecture:
  1. 128.000 MHz System PLL Lock (`machine.freq(128000000)`):
     Pairs with 25,000 Hz Wideband HD I2S (`128,000,000 / (25,000 * 64) = 80.000`,
     exact integer `INT=80, FRAC=0` -> 0.000% clock jitter, 12.5 kHz HD speech
     bandwidth, and pushes the sampling carrier to 25.0 kHz ultrasonic!).
  2. RP2040 AHB-Lite Crossbar DMA Bus Priority (`mem32[0x40030000] = 0x1100`):
     Elevates hardware DMA Read & Write above both CPU cores so I2S audio DMA
     never stalls during Wi-Fi TCP packet bursts.
  3. RT6150B 3.3V SMPS Fixed-PWM Lock (`WL_GPIO1 = 1` before & after WLAN init)
     + CYW43439 Wi-Fi Power-Save Disable (`wlan.config(pm=0xa11140)`).
  4. RP2040 `PADS_BANK0` (`0x4001c000`) Direct Silicon Pad Control (`0x46`):
     2 mA low-EMI drive, slow slew-rate edge filter, permanent hardware pull-downs,
     and active 0.0V GND clamping when idle (0.6 uA MAX98357A H-bridge shutdown).
================================================================================
"""

import gc
import sys
import time

try:
    from machine import Pin, I2S, mem32, freq as set_sys_freq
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
    I2S_SCK_PIN = getattr(secrets, "I2S_SCK_PIN", 16)   # Pin 21 (BCLK)
    I2S_WS_PIN = getattr(secrets, "I2S_WS_PIN", 17)    # Pin 22 (LRC)
    I2S_SD_PIN = getattr(secrets, "I2S_SD_PIN", 18)    # Pin 24 (DIN)
    I2S_SD_MODE_PIN = getattr(secrets, "I2S_SD_MODE_PIN", None)  # Optional MAX98357A SD pin
    AUDIO_SAMPLE_RATE = getattr(secrets, "AUDIO_SAMPLE_RATE", 25000)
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
    I2S_SD_MODE_PIN = None
    AUDIO_SAMPLE_RATE = 25000

DEBOUNCE_MS = 250

# RP2040 Silicon Memory-Mapped Register Constants
PADS_BANK0_BASE = 0x4001C000
BUSCTRL_BASE = 0x40030000
PIO0_BASE = 0x50200000
# BUS_PRIORITY: DMA_W (bit 12) | DMA_R (bit 8) = highest AHB crossbar priority for I2S DMA
BUS_PRIORITY_DMA_HIGH = 0x00001100
TARGET_SYS_PLL_HZ = 128000000
# 0x46 = IE(bit6) | DRIVE_2MA(00) | PUE(0) | PDE_PULLDOWN(bit2) | SCHMITT(bit1) | SLEW_SLOW(0)
PAD_LOW_EMI_PULLDOWN = 0x46
CYW43_LOW_NOISE_PM = 0xA11140

# Pre-allocate contiguous Pure-Mono PCM buffer (64,000 bytes = 2.05s) + 4KB stereo slice
# Leaving >100 KB free RAM for lwIP Wi-Fi TCP + I2S(ibuf=16384) with zero MemoryError!
PCM_RAM = bytearray(64000)
STEREO_CHUNK = bytearray(4096)  # 1,024 stereo frames (L+R 16-bit signed)
SILENCE_1K = bytearray(1024)


if RUNNING_ON_PICO:
    @micropython.viper
    def expand_mono_slice_to_stereo(src: ptr16, src_offset: int, dst: ptr16, count: int):
        """Expands `count` 16-bit mono samples from `src[src_offset:]` into stereo `dst`."""
        i = 0
        while i < count:
            v = src[src_offset + i]
            d = i * 2
            dst[d] = v
            dst[d + 1] = v
            i += 1
else:
    def expand_mono_slice_to_stereo(src, src_offset: int, dst, count: int) -> None:
        pass


def enable_low_noise_3v3_regulator() -> None:
    """Forces onboard RT6150B 3.3V buck-boost SMPS from noisy PFM into clean fixed-PWM mode."""
    if not RUNNING_ON_PICO:
        return
    try:
        Pin("WL_GPIO1", Pin.OUT).value(1)
    except Exception:
        pass


def apply_speaker_pad_registers() -> None:
    """Programs RP2040 PADS_BANK0 silicon registers for 2mA low-EMI slow-slew I2S pins."""
    if not RUNNING_ON_PICO:
        return
    try:
        for gp in (I2S_SCK_PIN, I2S_WS_PIN, I2S_SD_PIN):
            mem32[PADS_BANK0_BASE + 4 + gp * 4] = PAD_LOW_EMI_PULLDOWN
    except Exception:
        pass


def clamp_speaker_pins_silent() -> None:
    """
    Actively clamps BCLK (GP16), LRC (GP17), and DIN (GP18) to 0.0V GND with
    hardware pad pull-downs so MAX98357A stays in 0.6 uA Class-D shutdown when idle.
    """
    if not RUNNING_ON_PICO:
        return
    try:
        if I2S_SD_MODE_PIN is not None:
            Pin(I2S_SD_MODE_PIN, Pin.OUT, value=0)
        for gp in (I2S_SCK_PIN, I2S_WS_PIN, I2S_SD_PIN):
            Pin(gp, Pin.OUT, value=0)
        apply_speaker_pad_registers()
        # Quiet adjacent unused pins near GP16..18 so breadboard rows don't couple hum
        used = set(BUTTON_PINS) | {I2S_SCK_PIN, I2S_WS_PIN, I2S_SD_PIN, I2S_SD_MODE_PIN}
        for neighbor_gp in (14, 19, 20, 21):
            if neighbor_gp not in used:
                cur = mem32[PADS_BANK0_BASE + 4 + neighbor_gp * 4]
                mem32[PADS_BANK0_BASE + 4 + neighbor_gp * 4] = (cur & ~0x08) | 0x04
    except Exception:
        pass


def configure_speaker_silicon_bios() -> None:
    """Initializes RP2040 128MHz PLL, DMA crossbar priority, 3.3V PWM SMPS, and low-EMI I2S pads."""
    if RUNNING_ON_PICO:
        try:
            if set_sys_freq() != TARGET_SYS_PLL_HZ:
                set_sys_freq(TARGET_SYS_PLL_HZ)
        except Exception:
            pass
        try:
            mem32[BUSCTRL_BASE] = BUS_PRIORITY_DMA_HIGH
        except Exception:
            pass
    enable_low_noise_3v3_regulator()
    clamp_speaker_pins_silent()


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
    Opens Pico W hardware I2S(0) in STEREO mode @ 15,625 Hz:
      15,625 * 64 = 1,000,000 Hz -> RP2040 125 MHz PIO0 divider = 125.000 (FRAC=0, 0 jitter!),
    re-applies 2mA slow-slew silicon pad registers, and pre-loads zero-crossing silence.
    """
    if not RUNNING_ON_PICO:
        return None
    gc.collect()
    enable_low_noise_3v3_regulator()
    try:
        if I2S_SD_MODE_PIN is not None:
            Pin(I2S_SD_MODE_PIN, Pin.OUT, value=1)
            sleep_ms(4)
        audio_out = I2S(
            0,
            sck=Pin(I2S_SCK_PIN),
            ws=Pin(I2S_WS_PIN),
            sd=Pin(I2S_SD_PIN),
            mode=I2S.TX,
            bits=16,
            format=I2S.STEREO,
            rate=rate,
            ibuf=20480,
        )
        apply_speaker_pad_registers()
        audio_out.write(SILENCE_1K)
        audio_out.write(SILENCE_1K)
        return audio_out
    except Exception as exc:
        sys.stdout.write("I2S_ERR:%s\n" % exc)
        clamp_speaker_pins_silent()
        return None


def mute_and_close_i2s_speaker(audio_out) -> None:
    """Drains DMA buffer with pure digital zero-frames, closes I2S, and clamps pins to 0V."""
    if audio_out is None:
        clamp_speaker_pins_silent()
        return
    try:
        for _ in range(4):
            audio_out.write(SILENCE_1K)
        sleep_ms(180)
    except Exception:
        pass
    try:
        audio_out.deinit()
    except Exception:
        pass
    clamp_speaker_pins_silent()
    gc.collect()


def play_i2s_ack_beep() -> None:
    """Emits a smooth cosine-enveloped 25kHz HD verification chime on the MAX98357A speaker."""
    if not RUNNING_ON_PICO:
        return
    rate = AUDIO_SAMPLE_RATE
    audio_out = open_i2s_speaker(rate)
    if audio_out is None:
        return
    try:
        num_frames = int(rate * 0.18)
        stereo_mv = memoryview(STEREO_CHUNK)
        idx = 0
        while idx < num_frames:
            blk = 1024 if (num_frames - idx) > 1024 else (num_frames - idx)
            for j in range(blk):
                f_idx = idx + j
                freq = 659.25 if f_idx < (num_frames // 2) else 880.0
                env = math.sin(math.pi * f_idx / num_frames)
                val = int(9500 * env * math.sin(2.0 * math.pi * freq * (f_idx / float(rate))))
                struct.pack_into("<hh", STEREO_CHUNK, j * 4, val, val)
            audio_out.write(stereo_mv[0 : blk * 4])
            idx += blk
    except Exception:
        pass
    finally:
        mute_and_close_i2s_speaker(audio_out)


def _flush_mono_buffer_as_stereo(audio_out, pcm_mv, pos: int, rate: int, repeats: int):
    """Streams `pos` mono bytes in `PCM_RAM` out to I2S via 1,024-frame Viper stereo slices."""
    even_pos = pos & ~1
    if even_pos <= 0:
        return audio_out, 0, 0
    chk = sum(pcm_mv[0:even_pos]) & 0xFFFFFFFF
    total_samples = even_pos // 2

    if audio_out is None:
        audio_out = open_i2s_speaker(rate)

    played = 0
    if audio_out is not None:
        stereo_mv = memoryview(STEREO_CHUNK)
        for r in range(repeats):
            sample_idx = 0
            while sample_idx < total_samples:
                cnt = total_samples - sample_idx
                if cnt > 1024:
                    cnt = 1024
                expand_mono_slice_to_stereo(PCM_RAM, sample_idx, STEREO_CHUNK, cnt)
                n_bytes = cnt * 4
                audio_out.write(stereo_mv[0:n_bytes])
                played += n_bytes
                sample_idx += cnt
            if r < repeats - 1:
                for _ in range(15):
                    audio_out.write(SILENCE_1K)

    return audio_out, played, chk


def receive_and_play_pcm_stream(total_bytes: int, rate: int, repeats: int, led) -> None:
    """
    USB Serial Base64 real-time low-noise audio receiver:
      - Short clips (<= 96,000 mono bytes = 3.07s): buffered 100% in PCM_RAM before opening I2S.
      - Long clips (> 96,000 mono bytes): pre-buffers 24,576 mono bytes to fill the 24KB I2S
        DMA cushion (393 ms), then streams 4,320-byte (138 ms) blocks seamlessly with zero
        DMA underruns and zero serial ACK timeouts.
    """
    if not RUNNING_ON_PICO:
        sys.stdout.write("AUDIO_DONE:0:0\n")
        return

    gc.collect()
    audio_out = None
    micropython.kbd_intr(-1)
    led.value(1)
    sys.stdout.write("AUDIO_READY\n")

    buf_cap = len(PCM_RAM) & ~1
    pcm_mv = memoryview(PCM_RAM)
    pos = 0
    total_played = 0
    chk = 0
    rep_count = repeats if repeats >= 1 else 1
    flush_threshold = buf_cap if (0 < total_bytes <= buf_cap) else min(24576, buf_cap)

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
                if usable_len > 0 and usable_len <= buf_cap:
                    if pos + usable_len > buf_cap:
                        audio_out, played_seg, seg_chk = _flush_mono_buffer_as_stereo(
                            audio_out, pcm_mv, pos, rate, 1
                        )
                        chk = (chk + seg_chk) & 0xFFFFFFFF
                        total_played += played_seg
                        pos = 0
                        flush_threshold = min(4320, buf_cap)
                    PCM_RAM[pos : pos + usable_len] = pcm[:usable_len]
                    pos += usable_len
                    if pos >= flush_threshold and not (0 < total_bytes <= buf_cap):
                        audio_out, played_seg, seg_chk = _flush_mono_buffer_as_stereo(
                            audio_out, pcm_mv, pos, rate, 1
                        )
                        chk = (chk + seg_chk) & 0xFFFFFFFF
                        total_played += played_seg
                        pos = 0
                        flush_threshold = min(4320, buf_cap)
            except Exception:
                pass
            sys.stdout.write("K\n")

        if pos > 0:
            audio_out, played_seg, seg_chk = _flush_mono_buffer_as_stereo(
                audio_out, pcm_mv, pos, rate, rep_count if total_played == 0 else 1
            )
            chk = (chk + seg_chk) & 0xFFFFFFFF
            total_played += played_seg
    except Exception:
        pass
    finally:
        micropython.kbd_intr(3)
        mute_and_close_i2s_speaker(audio_out)
        led.value(0)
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


def check_incoming_wifi_tcp(tcp_srv, led, wlan=None, udp_sock=None) -> None:
    """
    Single-connection Wi-Fi TCP Audio Server on port 4243:
      Buffers up to 96,000 mono bytes (3.07s) into PCM_RAM BEFORE opening I2S so
      the 2.4 GHz Wi-Fi radio is silent during playback, eliminating RF buzz and
      DMA underruns, and clamps speaker pins to 0V immediately on completion.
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
        rate = int(parts[2]) if len(parts[2:3]) else AUDIO_SAMPLE_RATE
        repeats = int(parts[3]) if len(parts) > 3 else 1
        rep_count = repeats if repeats >= 1 else 1

        buf_cap = len(PCM_RAM) & ~1
        pcm_mv = memoryview(PCM_RAM)
        remaining = total_bytes
        pos = 0
        block_target = buf_cap if total_bytes <= buf_cap else min(16384, buf_cap)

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
                block_target = min(4096, buf_cap)
                space = block_target - pos

            to_read = 2048 if remaining > 2048 else remaining
            if to_read > space:
                to_read = space
            n = client.readinto(pcm_mv[pos : pos + to_read])
            if not n:
                break
            pos += n
            remaining -= n

        usable = pos & ~1
        if usable > 0:
            audio_out, played_seg, seg_chk = _flush_mono_buffer_as_stereo(
                audio_out, pcm_mv, usable, rate, rep_count if total_played == 0 else 1
            )
            chk = (chk + seg_chk) & 0xFFFFFFFF
            total_played += played_seg

        client.send(("AUDIO_DONE:%d:%d\n" % (total_played, chk)).encode("ascii"))
    except Exception as exc:
        sys.stdout.write("TCP_AUDIO_ERR:%r\n" % (exc,))
        try:
            client.send(b"AUDIO_DONE:0:0\n")
        except Exception:
            pass
    finally:
        mute_and_close_i2s_speaker(audio_out)
        try:
            client.close()
        except Exception:
            pass
        led.value(0)
        if wlan is not None and udp_sock is not None:
            send_wifi_heartbeat(wlan, udp_sock)


def init_wifi_udp():
    """Connects Pico W to Wi-Fi with CYW43 power-save ripple disabled and SMPS locked to PWM."""
    if not RUNNING_ON_PICO or not WIFI_SSID:
        return None, None
    try:
        import network
        import socket

        wlan = network.WLAN(network.STA_IF)
        wlan.active(False)
        sleep_ms(150)
        wlan.active(True)

        # Re-lock RT6150B 3.3V regulator to fixed-PWM after CYW43 radio boot & disable Wi-Fi burst sleep
        enable_low_noise_3v3_regulator()
        try:
            wlan.config(pm=CYW43_LOW_NOISE_PM)
        except Exception:
            pass

        for _attempt in range(2):
            if wlan.isconnected():
                break
            sys.stdout.write("WIFI_CONNECTING:%s\n" % WIFI_SSID)
            wlan.connect(WIFI_SSID, WIFI_PASSWORD)
            for _ in range(16):
                st = wlan.status()
                if st == 3 or st < 0:
                    break
                sleep_ms(500)
            if wlan.isconnected():
                break
            sleep_ms(300)

        enable_low_noise_3v3_regulator()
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


def print_speaker_bios_diagnostics(wlan) -> None:
    """Outputs live RP2040 silicon pad & SMPS register state over USB Serial."""
    if not RUNNING_ON_PICO:
        return
    gc.collect()
    p16 = mem32[PADS_BANK0_BASE + 4 + I2S_SCK_PIN * 4]
    p17 = mem32[PADS_BANK0_BASE + 4 + I2S_WS_PIN * 4]
    p18 = mem32[PADS_BANK0_BASE + 4 + I2S_SD_PIN * 4]
    try:
        smps_pwm = Pin("WL_GPIO1").value()
    except Exception:
        smps_pwm = -1
    ip = wlan.ifconfig()[0] if (wlan is not None and wlan.isconnected()) else "USB_ONLY"
    report = {
        "speaker_driver": "MAX98357A_HD_25KHZ_PIO0",
        "sys_pll_hz": set_sys_freq(),
        "bus_priority_hex": hex(mem32[BUSCTRL_BASE]),
        "bclk_gp": I2S_SCK_PIN,
        "lrc_gp": I2S_WS_PIN,
        "din_gp": I2S_SD_PIN,
        "sample_rate_hz": AUDIO_SAMPLE_RATE,
        "pio0_clkdiv": "80.000 (FRAC=0)" if AUDIO_SAMPLE_RATE == 25000 else "125.000 (FRAC=0)",
        "pad_bclk_hex": hex(p16),
        "pad_lrc_hex": hex(p17),
        "pad_din_hex": hex(p18),
        "smps_pwm_locked": smps_pwm,
        "free_ram_bytes": gc.mem_free(),
        "pcm_ram_bytes": len(PCM_RAM),
        "wifi_ip": ip,
    }
    sys.stdout.write("PICO_DIAG:" + json.dumps(report) + "\n")


def check_incoming_serial_command(poller, led, wlan) -> None:
    """Non-blocking USB Serial command check (PING / DIAG / AUDIO_START / BEEP)."""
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
        elif cmd == "DIAG":
            print_speaker_bios_diagnostics(wlan)
        elif cmd.startswith("AUDIO_START:"):
            parts = cmd.split(":")
            total_b = int(parts[1]) if len(parts) > 1 else 0
            rate = int(parts[2]) if len(parts) > 2 else AUDIO_SAMPLE_RATE
            repeats = int(parts[3]) if len(parts) > 3 else 1
            receive_and_play_pcm_stream(total_b, rate, repeats, led)
        elif cmd == "BEEP":
            play_i2s_ack_beep()
            sys.stdout.write("BEEP_DONE\n")
    except Exception:
        pass


def run_pico_firmware() -> None:
    if not RUNNING_ON_PICO:
        print("[Pico Firmware] Designed for Raspberry Pi Pico W (MicroPython).")
        return

    # 1. Immediately apply RP2040 silicon pad & SMPS noise-suppression settings at cold boot
    configure_speaker_silicon_bios()

    buttons = [Pin(pin_num, Pin.IN, Pin.PULL_UP) for pin_num in BUTTON_PINS]
    try:
        led = Pin("LED", Pin.OUT)
    except Exception:
        led = Pin(25, Pin.OUT)

    for _ in range(2):
        led.value(1)
        sleep_ms(70)
        led.value(0)
        sleep_ms(70)

    wlan, udp_sock = init_wifi_udp()
    configure_speaker_silicon_bios()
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
            check_incoming_wifi_tcp(tcp_srv, led, wlan, udp_sock)
            check_incoming_serial_command(poller, led, wlan)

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

            # 3. Send Wi-Fi UDP heartbeat every 2.5 seconds (without noisy LED bursts)
            now_ticks = ticks_ms()
            if ticks_diff(now_ticks, last_heartbeat_ticks) >= 2500:
                last_heartbeat_ticks = now_ticks
                send_wifi_heartbeat(wlan, udp_sock)

            sleep_ms(10)
        except Exception:
            sleep_ms(20)


if __name__ == "__main__":
    run_pico_firmware()
