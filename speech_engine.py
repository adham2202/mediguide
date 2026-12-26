"""
================================================================================
MediGuide - Phase 3: Multi-Language Speech & Audio Feedback Engine
(speech_engine.py)
================================================================================
Purpose:
    Generates clear voice announcements in the languages the caregiver chose
    (Arabic by default) and plays them through the speaker / I2S amplifier.

Key Features:
    1. Multi-language: the caregiver selects one or more languages in the web
       app; announcements are spoken in that order (e.g. Arabic, then English).
       Language templates live in `languages.py`.
    2. Neural TTS via `edge-tts` with fallback to Google TTS (`gTTS`) and an
       offline chime.
    3. SHA-256 audio cache in `audio_cache/`.
    4. Single-channel player: sounds never overlap. A new capture immediately
       stops the previous capture's audio.
    5. Low latency: the first language starts playing while the next languages
       are still being generated.
    6. Safety: only caregiver-registered name, time and time remaining are
       spoken. If OCR confidence < 80%, the user is asked to try again.
================================================================================
"""

import asyncio
import ctypes
import hashlib
import json
import math
import struct
import threading
import time
import wave
from collections import deque
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional

import config
import languages as lang

try:
    import edge_tts

    HAS_EDGE_TTS = True
except ImportError:
    HAS_EDGE_TTS = False

try:
    from gtts import gTTS

    HAS_GTTS = True
except ImportError:
    HAS_GTTS = False

try:
    import miniaudio

    HAS_MINIAUDIO = True
except ImportError:
    HAS_MINIAUDIO = False


class ArabicSpeechEngine:
    """
    Voice engine for MediGuide (name kept for compatibility; it now supports
    every language defined in languages.py).
    """

    def __init__(
        self,
        cache_dir: Optional[Path] = None,
        voice: str = config.ARABIC_TTS_VOICE,
        enable_audio_playback: bool = True,
        settings_path: Optional[Path] = None,
    ) -> None:
        self.cache_dir = cache_dir or config.AUDIO_CACHE_DIR
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        self.voice = voice
        self.enable_audio_playback = enable_audio_playback
        self.settings_path = settings_path or config.VOICE_SETTINGS_PATH
        self.pico_serial_handler: Optional[Any] = None
        self._edge_backoff_until: float = 0.0

        # Single-channel audio player state
        self._play_lock = threading.Lock()
        self._queue: "deque[Path]" = deque()
        self._generation = 0          # increases every time playback is stopped
        self._wake = threading.Event()  # set when the queue has new audio
        self._idle = threading.Event()  # set when nothing is playing
        self._idle.set()
        self._worker = threading.Thread(target=self._audio_worker, daemon=True)
        self._worker.start()

    # --------------------------------------------------------------------------
    # 1. Language selection (saved to voice_settings.json)
    # --------------------------------------------------------------------------
    @staticmethod
    def available_languages() -> List[Dict[str, str]]:
        return [
            {"code": code, "label": spec["label"], "native": spec["native"]}
            for code, spec in lang.LANGUAGES.items()
        ]

    def get_languages(self) -> List[str]:
        """Returns the selected language codes in speaking order."""
        try:
            data = json.loads(self.settings_path.read_text(encoding="utf-8"))
            codes = [c for c in data.get("languages", []) if c in lang.LANGUAGES]
            if codes:
                return codes
        except (OSError, ValueError):
            pass
        return list(lang.DEFAULT_LANGUAGES)

    def set_languages(self, codes: List[str]) -> List[str]:
        """Validates and saves the selected languages (order is preserved)."""
        clean: List[str] = []
        for c in codes:
            if c in lang.LANGUAGES and c not in clean:
                clean.append(c)
        if not clean:
            raise ValueError("Select at least one supported language.")
        self.settings_path.write_text(
            json.dumps({"languages": clean}, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        return clean

    # --------------------------------------------------------------------------
    # 2. Message builders
    # --------------------------------------------------------------------------
    def build_announcements(
        self,
        kind: str,
        medication: Optional[Dict[str, Any]] = None,
        reference_dt: Optional[datetime] = None,
        expected_medication: Optional[Dict[str, Any]] = None,
    ) -> List[Dict[str, str]]:
        """
        Builds one announcement per selected language.
        kind: "recognized" | "reminder" | "retry" | "wrong_medication"
        """
        result = []
        for code in self.get_languages():
            spec = lang.LANGUAGES[code]
            result.append(
                {
                    "lang": code,
                    "label": spec["label"],
                    "text": lang.build_message(
                        code,
                        kind,
                        medication,
                        reference_dt,
                        expected_medication=expected_medication,
                    ),
                    "edge_voice": spec["edge_voice"],
                    "gtts": spec["gtts"],
                }
            )
        return result

    # Arabic-only helpers (kept so older code and tests keep working)
    @staticmethod
    def format_time_arabic(scheduled_time: str) -> str:
        hm = lang.parse_hhmm(scheduled_time)
        return lang.ar_fmt_time(*hm) if hm else scheduled_time

    @classmethod
    def format_time_remaining_arabic(
        cls, scheduled_time: str, reference_dt: Optional[datetime] = None
    ) -> str:
        return lang.remaining_phrase("ar", scheduled_time, reference_dt)

    def build_recognized_message(
        self, arabic_name: str, scheduled_time: str,
        reference_dt: Optional[datetime] = None,
    ) -> str:
        med = {"name": arabic_name, "arabic_name": arabic_name,
               "scheduled_time": scheduled_time}
        return lang.build_message("ar", "recognized", med, reference_dt)

    def build_retry_message(self) -> str:
        return lang.build_message("ar", "retry")

    def build_reminder_message(self, arabic_name: str, scheduled_time: str) -> str:
        med = {"name": arabic_name, "arabic_name": arabic_name,
               "scheduled_time": scheduled_time}
        return lang.build_message("ar", "reminder", med)

    # --------------------------------------------------------------------------
    # 3. TTS audio generation & caching
    # --------------------------------------------------------------------------
    def _get_cache_path(self, text: str, voice: str, ext: str = "mp3") -> Path:
        digest = hashlib.sha256(f"{voice}|{text}".encode("utf-8")).hexdigest()[:16]
        return self.cache_dir / f"tts_{digest}.{ext}"

    @staticmethod
    def _generate_offline_alert_wav(wav_path: Path) -> Path:
        """Offline fallback chime if no internet TTS is reachable."""
        sample_rate, duration = 22050, 0.6
        with wave.open(str(wav_path), "w") as wf:
            wf.setnchannels(1)
            wf.setsampwidth(2)
            wf.setframerate(sample_rate)
            for i in range(int(sample_rate * duration)):
                t = i / sample_rate
                freq = 660.0 if t < 0.3 else 880.0
                env = math.sin(math.pi * t / duration)
                wf.writeframesraw(
                    struct.pack("<h", int(14000 * env * math.sin(2 * math.pi * freq * t)))
                )
        return wav_path

    def synthesize_to_file(
        self, text: str, voice: Optional[str] = None, gtts_lang: str = "ar"
    ) -> Path:
        """Turns `text` into an audio file (uses the cache when available)."""
        voice = voice or self.voice
        mp3_path = self._get_cache_path(text, voice, "mp3")
        if mp3_path.exists() and mp3_path.stat().st_size > 256:
            return mp3_path

        if HAS_EDGE_TTS and time.monotonic() >= self._edge_backoff_until:
            try:
                asyncio.run(edge_tts.Communicate(text=text, voice=voice).save(str(mp3_path)))
                if mp3_path.exists() and mp3_path.stat().st_size > 256:
                    return mp3_path
            except Exception:
                self._edge_backoff_until = time.monotonic() + 60.0

        if HAS_GTTS:
            try:
                gTTS(text=text, lang=gtts_lang, slow=False).save(str(mp3_path))
                if mp3_path.exists() and mp3_path.stat().st_size > 256:
                    return mp3_path
            except Exception:
                pass

        return self._generate_offline_alert_wav(self._get_cache_path(text, voice, "wav"))

    # --------------------------------------------------------------------------
    # 4. Single-channel audio player (no overlapping sounds)
    # --------------------------------------------------------------------------
    @staticmethod
    def _peaking_eq_sos(f0: float, gain_db: float, q: float, fs: float):
        """Audio EQ Cookbook biquad peaking equalizer section (returned as 1x6 SOS row)."""
        import numpy as np

        a_amp = 10.0 ** (gain_db / 40.0)
        w0 = 2.0 * math.pi * f0 / fs
        alpha = math.sin(w0) / (2.0 * q)
        cos_w0 = math.cos(w0)

        b0 = 1.0 + alpha * a_amp
        b1 = -2.0 * cos_w0
        b2 = 1.0 - alpha * a_amp
        a0 = 1.0 + alpha / a_amp
        a1 = -2.0 * cos_w0
        a2 = 1.0 - alpha / a_amp
        return np.array([[b0 / a0, b1 / a0, b2 / a0, 1.0, a1 / a0, a2 / a0]], dtype=np.float64)

    def _stream_audio_file_to_pico(self, path: Path, gen: int, repeats: int = 1) -> bool:
        """
        7-Stage Modern Wideband HD Speech Mastering Pipeline for MAX98357A + Mini Speaker:
          1. Native 24,000 Hz decode & DC-offset elimination.
          2. Exact 25/24 polyphase upsampling to 25,000 Hz Wideband HD (matches RP2040
             128 MHz PLL / (25,000 * 64) = 80.000 exact integer PIO divider, FRAC=0,
             pushing the sampling carrier to 25 kHz ultrasonic with 12.5 kHz Nyquist!).
          3. Psychoacoustic Missing-Fundamental Bass Exciter (synthesizes 2nd-harmonic
             200-380 Hz vocal warmth from 100-185 Hz fundamentals before sub-bass cut).
          4. Zero-phase 4th-order 185-10,600 Hz Linkwitz-style SOS bandpass (eliminates
             <185 Hz cone-excursion intermodulation distortion while preserving crisp HD
             consonants up to 10.6 kHz).
          5. Zero-phase Parametric Small-Speaker Clarity EQ:
             - -4.0 dB anti-boxiness cut @ 420 Hz (Q=1.3)
             - +5.5 dB ITU speech intelligibility presence boost @ 3,300 Hz (Q=0.85)
             - +3.5 dB consonant articulation air boost @ 6,800 Hz (Q=1.0)
          6. Lookahead noise gate + smooth optical-style 2.8:1 broadcast speech leveler
             (lifts quiet syllables for effortless clarity across a noisy room).
          7. True-peak soft-knee mastering limiter (-6.2 dBFS) + 1st-order high-pass
             noise-shaped TPDF dither (zero quantization buzz on decay tails).
        """
        handler = self.pico_serial_handler
        if handler is None or not HAS_MINIAUDIO:
            return False
        try:
            import numpy as np
            from scipy.signal import butter, resample_poly, sosfiltfilt

            native_rate = 24000
            target_rate = 25000  # 128,000,000 / (25000 * 64) = 80.000 (FRAC=0 ultrasonic carrier!)
            decoded = miniaudio.decode_file(
                str(path),
                output_format=miniaudio.SampleFormat.SIGNED16,
                nchannels=1,
                sample_rate=native_rate,
            )
            raw_arr = np.frombuffer(decoded.samples, dtype=np.int16).astype(np.float32)
            if raw_arr.size < 64:
                return False

            # Stage 1: Remove DC offset & exact 25/24 polyphase upsample to 25,000 Hz
            raw_arr -= float(np.mean(raw_arr))
            arr = resample_poly(raw_arr, 25, 24).astype(np.float64)

            # Stage 2: Psychoacoustic "Missing Fundamental" 2nd-harmonic vocal warmth exciter
            sos_sub_in = butter(2, [95.0, 185.0], btype="bandpass", fs=target_rate, output="sos")
            sub_fund = sosfiltfilt(sos_sub_in, arr)
            harmonic_raw = np.maximum(0.0, sub_fund) - 0.35 * np.abs(sub_fund)
            sos_sub_out = butter(2, [195.0, 380.0], btype="bandpass", fs=target_rate, output="sos")
            psycho_warmth = sosfiltfilt(sos_sub_out, harmonic_raw)

            # Stage 3: Steep 4th-order zero-phase 185 - 10,600 Hz speaker cone excursion filter
            sos_bp = butter(4, [185.0, 10600.0], btype="bandpass", fs=target_rate, output="sos")
            clean = sosfiltfilt(sos_bp, arr) + 0.14 * psycho_warmth

            # Stage 4: Zero-phase 3-band Parametric Speech Intelligibility EQ
            eq_sos = np.vstack(
                [
                    self._peaking_eq_sos(420.0, -4.0, 1.30, target_rate),   # Remove boxy mud
                    self._peaking_eq_sos(3300.0, 5.5, 0.85, target_rate),   # Presence & clarity
                    self._peaking_eq_sos(6800.0, 3.5, 1.00, target_rate),   # Crisp sibilant air
                ]
            )
            eq_out = sosfiltfilt(eq_sos, clean).astype(np.float32)

            # Stage 5: Smooth envelope noise gate (silences inter-word pauses < 2.2% to pure 0)
            gate_win = 450  # 18 ms @ 25,000 Hz
            abs_env = np.convolve(np.abs(eq_out), np.ones(gate_win, dtype=np.float32) / gate_win, mode="same")
            env_peak = float(np.max(abs_env)) or 1.0
            gate = np.clip((abs_env - 0.015 * env_peak) / (0.028 * env_peak), 0.0, 1.0)
            gated = eq_out * gate

            # Stage 6: Optical-style Broadcast Speech Dynamic Range Leveler (2.8:1 soft compression)
            rms_win = 875  # 35 ms RMS window @ 25,000 Hz
            rms_env = np.sqrt(
                np.convolve(gated * gated, np.ones(rms_win, dtype=np.float32) / rms_win, mode="same") + 1e-6
            )
            rms_ref = float(np.percentile(rms_env[rms_env > 0.03 * env_peak], 82)) if np.any(rms_env > 0.03 * env_peak) else (float(np.max(rms_env)) or 1.0)
            norm_sig = gated / max(rms_ref, 1.0)
            norm_env = rms_env / max(rms_ref, 1.0)
            # Compress levels above threshold 0.55 with 2.8:1 ratio, capped at +5.5 dB makeup gain
            comp_gain = np.where(
                norm_env > 0.55,
                (0.55 + (norm_env - 0.55) / 2.8) / np.maximum(norm_env, 1e-4),
                1.0,
            )
            leveled = norm_sig * comp_gain * 1.45

            # Smooth 24 ms raised-cosine zero-click fade-in and fade-out
            fade_len = min(600, leveled.size // 4)
            if fade_len > 0:
                ramp = 0.5 * (1.0 - np.cos(np.pi * np.arange(fade_len, dtype=np.float32) / fade_len))
                leveled[:fade_len] *= ramp
                leveled[-fade_len:] *= ramp[::-1]

            # Stage 7: True-Peak Soft-Knee Mastering Limiter (15,800 peak) + High-Pass Noise-Shaped TPDF Dither
            peak = float(np.max(np.abs(leveled))) or 1.0
            ceiling_norm = leveled / max(peak, 1.0)
            mastered = (np.tanh(1.45 * ceiling_norm) / math.tanh(1.45)) * 15800.0

            rng = np.random.default_rng(42)
            tri = rng.random(mastered.shape[0] + 1, dtype=np.float32) - rng.random(mastered.shape[0] + 1, dtype=np.float32)
            hp_dither = (tri[1:] - tri[:-1]) * 0.5  # High-pass shaped dither pushes noise > 9 kHz
            active_mask = (gate > 0.01).astype(np.float32)
            scaled = np.clip(mastered + hp_dither * active_mask, -32767.0, 32767.0).astype("<i2")
            pcm_bytes = scaled.tobytes()

            if self._generation != gen:
                return False
            return bool(
                handler.stream_pcm_to_pico_speaker(
                    pcm_bytes,
                    sample_rate=target_rate,
                    cancel_check=lambda: self._generation != gen,
                    repeats=repeats,
                )
            )
        except Exception as exc:
            print(f"[Pico Speaker] Could not decode/stream {path.name}: {exc}")
            return False

    def _audio_worker(self) -> None:
        """
        Plays queued audio files one after another on ONE channel.
        When `config.PLAY_VOICE_ON_PICO_SPEAKER_ONLY` is True and the Pico W is
        connected over USB, voice plays exclusively on the Pico W I2S speaker
        (MAX98357A on GP16/GP17/GP18) and only falls back to the laptop speaker
        if the Pico W is unplugged.
        """
        if not hasattr(ctypes, "windll"):
            return
        mci = ctypes.windll.winmm.mciSendStringW
        status = ctypes.create_unicode_buffer(128)
        seq = 0

        while True:
            self._wake.wait()
            with self._play_lock:
                if not self._queue:
                    self._wake.clear()
                    self._idle.set()
                    continue
                path = self._queue.popleft()
                gen = self._generation
                self._idle.clear()

        # 1. Stream exclusively to Pico W MAX98357A I2S Speaker when connected
            #    (never leak cancelled clips or transient Pico hiccups to the laptop speaker)
            if self._generation != gen:
                continue

            if getattr(config, "PLAY_VOICE_ON_PICO_SPEAKER_ONLY", True) and self.pico_serial_handler is not None:
                pico_ok = False
                for _attempt in range(2):
                    if self._generation != gen:
                        break
                    if self._stream_audio_file_to_pico(path, gen):
                        pico_ok = True
                        break
                    time.sleep(0.35)
                if pico_ok or self._generation != gen:
                    continue
                # If Pico W is detected (Wi-Fi IP or USB port present), do NOT fall back to laptop speaker
                st = self.pico_serial_handler.get_status()
                if st.get("wifi_connected") or st.get("usb_connected") or st.get("wifi_ip") or st.get("usb_port"):
                    print("[Pico Speaker] Pico W is connected; suppressing laptop speaker fallback.")
                    continue

            # 2. Play directly from the Laptop Speaker (Windows MCI + winsound fallback)
            seq += 1
            alias = f"mg_voice_{seq}"
            dev = "waveaudio" if path.suffix.lower() == ".wav" else "mpegvideo"
            if mci(f'open "{path.resolve()}" type {dev} alias {alias}', None, 0, 0) == 0:
                mci(f"play {alias}", None, 0, 0)
                while True:
                    if self._generation != gen:  # a newer capture/reminder interrupted us
                        mci(f"stop {alias}", None, 0, 0)
                        break
                    mci(f"status {alias} mode", status, 128, 0)
                    if status.value.strip().lower() != "playing":
                        break
                    time.sleep(0.04)
                mci(f"close {alias}", None, 0, 0)
            elif HAS_MINIAUDIO:
                try:
                    import io
                    import winsound

                    dec = miniaudio.decode_file(
                        str(path),
                        output_format=miniaudio.SampleFormat.SIGNED16,
                        nchannels=1,
                        sample_rate=24000,
                    )
                    buf = io.BytesIO()
                    with wave.open(buf, "wb") as wf:
                        wf.setnchannels(1)
                        wf.setsampwidth(2)
                        wf.setframerate(24000)
                        wf.writeframes(bytes(dec.samples))
                    winsound.PlaySound(buf.getvalue(), winsound.SND_MEMORY)
                except Exception:
                    pass

    def stop_current_playback(self) -> None:
        """Stops whatever is playing now and clears the queue."""
        with self._play_lock:
            self._generation += 1
            self._queue.clear()
            self._wake.set()

    def _enqueue(self, path: Path, gen: int) -> None:
        with self._play_lock:
            if gen != self._generation:
                return  # this announcement was cancelled by a newer capture
            self._queue.append(path)
            self._idle.clear()
            self._wake.set()

    # --------------------------------------------------------------------------
    # 5. Speaking
    # --------------------------------------------------------------------------
    def speak_announcements(
        self,
        announcements: List[Dict[str, str]],
        blocking: bool = False,
        background: bool = False,
    ) -> Dict[str, Any]:
        """
        Speaks each announcement in order. The first one is generated and queued
        right away; if `background` is True, the remaining languages are
        generated in a background thread so the caller returns immediately.
        """
        t0 = time.perf_counter()
        with self._play_lock:
            gen = self._generation

        def _synth_and_queue(ann: Dict[str, str]) -> Path:
            path = self.synthesize_to_file(ann["text"], ann["edge_voice"], ann["gtts"])
            print(f"\n[Voice Output - {ann['label']}] 🔊 {ann['text']}")
            if self.enable_audio_playback:
                self._enqueue(path, gen)
            return path

        if not announcements:
            return {"audio_path": "", "generation_seconds": 0.0, "total_seconds": 0.0,
                    "meets_5s_requirement": True, "texts": []}

        first_path = _synth_and_queue(announcements[0])
        first_ready = time.perf_counter() - t0
        rest = announcements[1:]

        def _rest() -> None:
            for ann in rest:
                with self._play_lock:
                    if gen != self._generation:
                        return
                _synth_and_queue(ann)

        if background and rest:
            threading.Thread(target=_rest, daemon=True).start()
        else:
            _rest()

        if blocking and self.enable_audio_playback:
            self._idle.wait(timeout=90.0)

        print(
            f"[Voice Output] First audio ready in {first_ready:.2f}s "
            f"(Requirement: <= {config.MAX_AUDIO_RESPONSE_SECONDS}s)"
        )
        return {
            "audio_path": str(first_path),
            "generation_seconds": round(first_ready, 3),
            "total_seconds": round(time.perf_counter() - t0, 3),
            "meets_5s_requirement": first_ready <= config.MAX_AUDIO_RESPONSE_SECONDS,
            "texts": [a["text"] for a in announcements],
        }

    def speak_arabic(
        self, arabic_text: str, blocking_play: bool = True, background_play: bool = False
    ) -> Dict[str, Any]:
        """Speaks a single Arabic sentence (kept for compatibility)."""
        ann = {"lang": "ar", "label": "Arabic", "text": arabic_text,
               "edge_voice": self.voice, "gtts": "ar"}
        res = self.speak_announcements([ann], blocking=blocking_play and not background_play)
        res["text"] = arabic_text
        return res

    def precache_medication_announcements(self, medications: List[Dict[str, Any]]) -> None:
        """
        Pre-generates the retry and reminder audio in every selected language.
        (The 'recognized' message contains the live time remaining, so it is
        generated at scan time.)
        """
        for ann in self.build_announcements("retry"):
            self.synthesize_to_file(ann["text"], ann["edge_voice"], ann["gtts"])
        for med in medications:
            for ann in self.build_announcements("reminder", med):
                self.synthesize_to_file(ann["text"], ann["edge_voice"], ann["gtts"])


if __name__ == "__main__":
    engine = ArabicSpeechEngine(enable_audio_playback=False)
    med = {"name": "Panadol Advance 500mg", "arabic_name": "بانادول ادفانس",
           "scheduled_time": "14:22"}
    for code in lang.LANGUAGES:
        print(f"[{code}]", lang.build_message(code, "recognized", med))
