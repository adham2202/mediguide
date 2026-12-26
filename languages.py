"""
================================================================================
MediGuide - Multi-Language Voice Templates (languages.py)
================================================================================
Purpose:
    Defines every language MediGuide can speak. Each language has:
      - label / native        : names shown in the Caregiver Web App
      - edge_voice            : Microsoft Neural TTS voice (edge-tts)
      - gtts                  : Google TTS language code (fallback engine)
      - use_arabic_name       : True -> speak the caregiver's Arabic name,
                                False -> speak the printed box name
      - fmt_time(h, m)        : how a 24h time is spoken in that language
      - duration(h, m)        : "3 hours and 4 minutes" in that language
      - remaining(duration)   : "... remaining until the scheduled time"
      - passed_recent(dur)    : "It passed X minutes ago, take it now." (<= 30 min)
      - due_now()             : "It is now the registered time ..."
      - recognized(name, time, remaining)
      - retry()
      - reminder(name, time)

SAFETY: Every template only repeats caregiver-registered information
(medication name + scheduled time + time remaining / recently due window).
================================================================================
"""

from datetime import datetime, timedelta
from typing import Any, Dict, Optional, Tuple

# Window (in minutes) after a scheduled time during which the voice says:
# "It passed X minutes ago, take it now" instead of wrapping around to 23+ hours.
RECENT_PASSED_WINDOW_MINUTES = 30


# ------------------------------------------------------------------------------
# Shared helpers
# ------------------------------------------------------------------------------
def parse_hhmm(scheduled_time: str) -> Optional[Tuple[int, int]]:
    """'14:22' -> (14, 22). Returns None if the format is invalid."""
    try:
        parts = scheduled_time.strip().split(":")
        return int(parts[0]), int(parts[1])
    except (ValueError, IndexError, AttributeError):
        return None


def compute_time_status(
    scheduled_time: str, reference_dt: Optional[datetime] = None
) -> Optional[Tuple[int, int, str]]:
    """
    Computes how far `scheduled_time` is from `reference_dt` (or now) and
    returns (hours, minutes, state) where state is one of:
      - "due_now"       : within +-1 minute of scheduled_time
      - "passed_recent" : scheduled_time passed between 1 and 30 minutes ago
                          (e.g., scheduled 23:30, now 23:45 -> (0, 15, "passed_recent"))
      - "remaining"     : scheduled_time is in the future (or passed > 30 min ago,
                          so we count down to the next occurrence tomorrow)
    """
    hm = parse_hhmm(scheduled_time)
    if hm is None:
        return None
    now = reference_dt or datetime.now()
    target = now.replace(hour=hm[0], minute=hm[1], second=0, microsecond=0)

    # Check closest occurrence (handles midnight wrap-around, e.g. scheduled 23:50, now 00:05)
    candidates = [
        target - timedelta(days=1),
        target,
        target + timedelta(days=1),
    ]
    closest = min(candidates, key=lambda dt: abs((dt - now).total_seconds()))
    closest_diff_sec = (closest - now).total_seconds()

    # 1. Within +-1 minute -> due right now
    if abs(closest_diff_sec) <= 60:
        return 0, 0, "due_now"

    # 2. Passed within the last 30 minutes -> "passed X minutes ago, take it now"
    elapsed_sec = -closest_diff_sec
    if 60 < elapsed_sec <= RECENT_PASSED_WINDOW_MINUTES * 60:
        passed_minutes = int(round(elapsed_sec / 60.0))
        return passed_minutes // 60, passed_minutes % 60, "passed_recent"

    # 3. Otherwise -> time remaining until next upcoming occurrence
    next_target = target if (target - now).total_seconds() > 0 else target + timedelta(days=1)
    rem_sec = (next_target - now).total_seconds()
    total_minutes = int(round(rem_sec / 60.0))
    return total_minutes // 60, total_minutes % 60, "remaining"


def compute_remaining(
    scheduled_time: str, reference_dt: Optional[datetime] = None
) -> Optional[Tuple[int, int, bool]]:
    """
    Backwards-compatible helper returning (hours, minutes, due_now).
    """
    status = compute_time_status(scheduled_time, reference_dt)
    if status is None:
        return None
    hours, minutes, state = status
    return hours, minutes, (state == "due_now")


def _plural(n: int, singular: str, plural: str) -> str:
    return f"{n} {singular if n == 1 else plural}"


def _join(parts, conj: str) -> str:
    parts = [p for p in parts if p]
    return f" {conj} ".join(parts) if conj else " ".join(parts)


# ------------------------------------------------------------------------------
# Arabic helpers (natural Arabic grammar for hours / minutes)
# ------------------------------------------------------------------------------
_AR_HOURS = {
    1: "الواحدة", 2: "الثانية", 3: "الثالثة", 4: "الرابعة", 5: "الخامسة",
    6: "السادسة", 7: "السابعة", 8: "الثامنة", 9: "التاسعة", 10: "العاشرة",
    11: "الحادية عشرة", 12: "الثانية عشرة",
}


def ar_fmt_time(h: int, m: int) -> str:
    period = "صباحاً" if h < 12 else "مساءً"
    h12 = h % 12 or 12
    word = _AR_HOURS.get(h12, str(h12))
    if m == 0:
        return f"الساعة {word} تماماً {period}"
    if m == 15:
        return f"الساعة {word} والربع {period}"
    if m == 30:
        return f"الساعة {word} والنصف {period}"
    return f"الساعة {word} و {m} دقيقة {period}"


def ar_duration(h: int, m: int) -> str:
    def hours(n):
        if n == 0:
            return ""
        if n == 1:
            return "ساعة واحدة"
        if n == 2:
            return "ساعتان"
        return f"{n} ساعات" if n <= 10 else f"{n} ساعة"

    def minutes(n):
        if n == 0:
            return ""
        if n == 1:
            return "دقيقة واحدة"
        if n == 2:
            return "دقيقتان"
        return f"{n} دقائق" if n <= 10 else f"{n} دقيقة"

    return _join([hours(h), minutes(m)], "و") or "أقل من دقيقة"


def en_fmt_time(h: int, m: int) -> str:
    period = "AM" if h < 12 else "PM"
    return f"{h % 12 or 12}:{m:02d} {period}"


# ------------------------------------------------------------------------------
# Language registry
# ------------------------------------------------------------------------------
LANGUAGES: Dict[str, Dict[str, Any]] = {
    "ar": {
        "label": "Arabic",
        "native": "العربية",
        "edge_voice": "ar-EG-SalmaNeural",
        "gtts": "ar",
        "use_arabic_name": True,
        "fmt_time": ar_fmt_time,
        "duration": ar_duration,
        "remaining": lambda d: f"ويتبقى على الموعد {d}.",
        "passed_recent": lambda d: f"وقد مر على موعده {d}، خذه الآن.",
        "due_now": lambda: "وحان الآن موعد الدواء، خذه الآن.",
        "recognized": lambda n, t, r: (
            f"تم التعرف على الدواء المسجل: {n}. موعد الدواء المسجل هو {t}، {r}"
        ),
        "retry": lambda: (
            "عذراً، لم أتمكن من التعرف على الدواء بدقة كافية. "
            "يرجى توجيه علبة الدواء نحو الكاميرا والضغط على الزر للمحاولة مرة أخرى."
        ),
        "reminder": lambda n, t: (
            f"تنبيه من نظام ميدي جايد. حان الآن الموعد المسجل لدواء {n}، "
            f"والمحدد في {t}. يرجى الضغط على الزر وتوجيه علبة الدواء نحو الكاميرا للتحقق."
        ),
        "wrong_medication": lambda scanned, expected: (
            f"تنبيه، هذا دواء خاطئ وليس الدواء المطلوب الآن. "
            f"هذا دواء {scanned}، وحان الآن موعد دواء {expected}. "
            f"يرجى مسح علبة الدواء الصحيح مرة أخرى."
        ),
        "unregistered_medication": lambda n: (
            f"هذا دواء {n}، لكنه غير مسجل في قاعدة البيانات. "
            f"إذا كان هذا هو دواءك، يرجى الطلب من المرافق إضافته إلى التطبيق، أو مسح علبة الدواء المسجل مرة أخرى."
        ),
    },
    "en": {
        "label": "English",
        "native": "English",
        "edge_voice": "en-US-JennyNeural",
        "gtts": "en",
        "use_arabic_name": False,
        "fmt_time": en_fmt_time,
        "duration": lambda h, m: _join(
            [_plural(h, "hour", "hours") if h else "",
             _plural(m, "minute", "minutes") if m else ""], "and"
        ) or "less than a minute",
        "remaining": lambda d: f"{d} remaining until the scheduled time.",
        "passed_recent": lambda d: f"It passed {d} ago, take it now.",
        "due_now": lambda: "It is now the registered time for this medication, take it now.",
        "recognized": lambda n, t, r: (
            f"Registered medication identified: {n}. The registered time is {t}. {r}"
        ),
        "retry": lambda: (
            "Sorry, I could not identify the medication clearly. "
            "Please point the box toward the camera and press the button to try again."
        ),
        "reminder": lambda n, t: (
            f"MediGuide reminder. It is now the registered time for {n}, scheduled at {t}. "
            "Please press the button and show the box to the camera to verify."
        ),
        "wrong_medication": lambda scanned, expected: (
            f"Warning, wrong medication. This is {scanned}, but it is now time for {expected}. "
            "Please scan the correct medication box again."
        ),
        "unregistered_medication": lambda n: (
            f"This is {n}, but it is not registered in the database. "
            "If this is your medication, please ask your caregiver to add it, or scan your registered medication again."
        ),
    },
    "fr": {
        "label": "French",
        "native": "Français",
        "edge_voice": "fr-FR-DeniseNeural",
        "gtts": "fr",
        "use_arabic_name": False,
        "fmt_time": lambda h, m: f"{h} heures" if m == 0 else f"{h} h {m:02d}",
        "duration": lambda h, m: _join(
            [_plural(h, "heure", "heures") if h else "",
             _plural(m, "minute", "minutes") if m else ""], "et"
        ) or "moins d'une minute",
        "remaining": lambda d: f"Il reste {d} avant l'heure prévue.",
        "passed_recent": lambda d: f"L'heure est passée il y a {d}, prenez-le maintenant.",
        "due_now": lambda: "C'est maintenant l'heure enregistrée pour ce médicament, prenez-le maintenant.",
        "recognized": lambda n, t, r: (
            f"Médicament enregistré identifié : {n}. L'heure enregistrée est {t}. {r}"
        ),
        "retry": lambda: (
            "Désolé, je n'ai pas pu identifier le médicament avec certitude. "
            "Veuillez orienter la boîte vers la caméra et appuyer sur le bouton pour réessayer."
        ),
        "reminder": lambda n, t: (
            f"Rappel MediGuide. C'est maintenant l'heure enregistrée pour {n}, prévue à {t}. "
            "Veuillez appuyer sur le bouton et présenter la boîte à la caméra pour vérification."
        ),
        "wrong_medication": lambda scanned, expected: (
            f"Attention, mauvais médicament. Ceci est {scanned}, mais c'est l'heure de {expected}. "
            "Veuillez scanner le bon médicament à nouveau."
        ),
        "unregistered_medication": lambda n: (
            f"Ceci est {n}, mais il n'est pas enregistré dans la base de données. "
            "Si c'est votre médicament, demandez à votre aidant de l'ajouter, ou scannez à nouveau votre médicament enregistré."
        ),
    },
    "es": {
        "label": "Spanish",
        "native": "Español",
        "edge_voice": "es-ES-ElviraNeural",
        "gtts": "es",
        "use_arabic_name": False,
        "fmt_time": lambda h, m: f"{h}:{m:02d}",
        "duration": lambda h, m: _join(
            [_plural(h, "hora", "horas") if h else "",
             _plural(m, "minuto", "minutos") if m else ""], "y"
        ) or "menos de un minuto",
        "remaining": lambda d: f"Tiempo restante hasta la hora programada: {d}.",
        "passed_recent": lambda d: f"Pasó hace {d}, tómelo ahora.",
        "due_now": lambda: "Ahora es la hora registrada de este medicamento, tómelo ahora.",
        "recognized": lambda n, t, r: (
            f"Medicamento registrado identificado: {n}. La hora registrada es {t}. {r}"
        ),
        "retry": lambda: (
            "Lo siento, no pude identificar el medicamento con claridad. "
            "Por favor, oriente la caja hacia la cámara y pulse el botón para intentarlo de nuevo."
        ),
        "reminder": lambda n, t: (
            f"Recordatorio de MediGuide. Ahora es la hora registrada de {n}, programada a las {t}. "
            "Por favor, pulse el botón y muestre la caja a la cámara para verificar."
        ),
        "wrong_medication": lambda scanned, expected: (
            f"Atención, medicamento incorrecto. Este es {scanned}, pero ahora es la hora de {expected}. "
            "Por favor, escanee el medicamento correcto de nuevo."
        ),
        "unregistered_medication": lambda n: (
            f"Este es {n}, pero no está registrado en la base de datos. "
            "Si es su medicamento, pídale a su cuidador que lo agregue o escanee de nuevo su medicamento registrado."
        ),
    },
    "de": {
        "label": "German",
        "native": "Deutsch",
        "edge_voice": "de-DE-KatjaNeural",
        "gtts": "de",
        "use_arabic_name": False,
        "fmt_time": lambda h, m: f"{h}:{m:02d} Uhr",
        "duration": lambda h, m: _join(
            [_plural(h, "Stunde", "Stunden") if h else "",
             _plural(m, "Minute", "Minuten") if m else ""], "und"
        ) or "weniger als eine Minute",
        "remaining": lambda d: f"Verbleibende Zeit bis zum geplanten Termin: {d}.",
        "passed_recent": lambda d: f"Es ist vor {d} vergangen, nehmen Sie es jetzt ein.",
        "due_now": lambda: "Jetzt ist die registrierte Zeit für dieses Medikament, nehmen Sie es jetzt ein.",
        "recognized": lambda n, t, r: (
            f"Registriertes Medikament erkannt: {n}. Die registrierte Uhrzeit ist {t}. {r}"
        ),
        "retry": lambda: (
            "Entschuldigung, das Medikament konnte nicht sicher erkannt werden. "
            "Bitte halten Sie die Packung vor die Kamera und drücken Sie die Taste erneut."
        ),
        "reminder": lambda n, t: (
            f"MediGuide Erinnerung. Jetzt ist die registrierte Zeit für {n}, geplant um {t}. "
            "Bitte drücken Sie die Taste und halten Sie die Packung zur Überprüfung vor die Kamera."
        ),
        "wrong_medication": lambda scanned, expected: (
            f"Achtung, falsches Medikament. Dies ist {scanned}, aber jetzt ist die Zeit für {expected}. "
            "Bitte scannen Sie das richtige Medikament erneut."
        ),
        "unregistered_medication": lambda n: (
            f"Dies ist {n}, aber es ist nicht in der Datenbank registriert. "
            "Wenn dies Ihr Medikament ist, bitten Sie Ihre Pflegeperson, es hinzuzufügen, oder scannen Sie erneut."
        ),
    },
    "tr": {
        "label": "Turkish",
        "native": "Türkçe",
        "edge_voice": "tr-TR-EmelNeural",
        "gtts": "tr",
        "use_arabic_name": False,
        "fmt_time": lambda h, m: f"{h}:{m:02d}",
        "duration": lambda h, m: _join(
            [f"{h} saat" if h else "", f"{m} dakika" if m else ""], ""
        ) or "bir dakikadan az",
        "remaining": lambda d: f"Planlanan saate kalan süre: {d}.",
        "passed_recent": lambda d: f"Saati {d} önce geçti, şimdi alın.",
        "due_now": lambda: "Şu anda bu ilacın kayıtlı saati, şimdi alın.",
        "recognized": lambda n, t, r: (
            f"Kayıtlı ilaç tanındı: {n}. Kayıtlı saat {t}. {r}"
        ),
        "retry": lambda: (
            "Üzgünüm, ilaç net olarak tanınamadı. "
            "Lütfen kutuyu kameraya doğru tutun ve tekrar denemek için düğmeye basın."
        ),
        "reminder": lambda n, t: (
            f"MediGuide hatırlatması. {n} için kayıtlı saat geldi, planlanan saat {t}. "
            "Doğrulamak için lütfen düğmeye basın ve kutuyu kameraya gösterin."
        ),
        "wrong_medication": lambda scanned, expected: (
            f"Uyarı, yanlış ilaç. Bu {scanned}, ancak şu an {expected} zamanı. "
            "Lütfen doğru ilacı tekrar tarayın."
        ),
        "unregistered_medication": lambda n: (
            f"Bu {n} ilacıdır, ancak veritabanında kayıtlı değildir. "
            "Bu sizin ilacınızsa lütfen bakıcınızdan eklemesini isteyin veya kayıtlı ilacınızı tekrar tarayın."
        ),
    },
    "it": {
        "label": "Italian",
        "native": "Italiano",
        "edge_voice": "it-IT-ElsaNeural",
        "gtts": "it",
        "use_arabic_name": False,
        "fmt_time": lambda h, m: f"{h}:{m:02d}",
        "duration": lambda h, m: _join(
            [_plural(h, "ora", "ore") if h else "",
             _plural(m, "minuto", "minuti") if m else ""], "e"
        ) or "meno di un minuto",
        "remaining": lambda d: f"Tempo rimanente all'orario previsto: {d}.",
        "passed_recent": lambda d: f"È passato {d} fa, prendilo ora.",
        "due_now": lambda: "È ora l'orario registrato per questo farmaco, prendilo ora.",
        "recognized": lambda n, t, r: (
            f"Farmaco registrato riconosciuto: {n}. L'orario registrato è {t}. {r}"
        ),
        "retry": lambda: (
            "Mi dispiace, non sono riuscito a riconoscere il farmaco con certezza. "
            "Per favore, rivolgi la scatola verso la fotocamera e premi il pulsante per riprovare."
        ),
        "reminder": lambda n, t: (
            f"Promemoria MediGuide. È l'orario registrato per {n}, previsto alle {t}. "
            "Per favore, premi il pulsante e mostra la scatola alla fotocamera per la verifica."
        ),
        "wrong_medication": lambda scanned, expected: (
            f"Attenzione, farmaco sbagliato. Questo è {scanned}, ma ora è l'orario di {expected}. "
            "Per favore, scansiona di nuovo il farmaco corretto."
        ),
        "unregistered_medication": lambda n: (
            f"Questo è {n}, ma non è registrato nel database. "
            "Se è il tuo farmaco, chiedi al caregiver di aggiungerlo oppure scansiona di nuovo il farmaco registrato."
        ),
    },
}

DEFAULT_LANGUAGES = ["ar"]


def remaining_phrase(
    code: str, scheduled_time: str, reference_dt: Optional[datetime] = None
) -> str:
    """
    Builds the time status sentence for one language:
      - due_now       : "It is now the registered time..."
      - passed_recent : "It passed 15 minutes ago, take it now." (within 30 min after schedule)
      - remaining     : "X hours and Y minutes remaining until the scheduled time."
    """
    spec = LANGUAGES[code]
    status = compute_time_status(scheduled_time, reference_dt)
    if status is None:
        return ""
    hours, minutes, state = status
    if state == "due_now":
        return spec["due_now"]()
    if state == "passed_recent":
        return spec["passed_recent"](spec["duration"](hours, minutes))
    return spec["remaining"](spec["duration"](hours, minutes))


def find_due_medication_conflict(
    scanned_med: Dict[str, Any],
    all_medications: list,
    reference_dt: Optional[datetime] = None,
) -> Optional[Dict[str, Any]]:
    """
    Checks whether ANOTHER registered medication is currently due ('due_now' or
    'passed_recent' within RECENT_PASSED_WINDOW_MINUTES) while the scanned
    medication itself is NOT due right now.

    Returns the due medication dict if there is a wrong-medication conflict,
    or None if the scanned medication is valid for the current time.
    """
    if not scanned_med or not all_medications:
        return None

    scanned_name_norm = str(scanned_med.get("name", "")).strip().lower()
    scanned_id = scanned_med.get("id")

    # If the scanned medication (or any dose entry with the same name) IS due now, no conflict!
    for m in all_medications:
        if not m.get("active", True):
            continue
        same_med = (
            (scanned_id is not None and m.get("id") == scanned_id)
            or (scanned_name_norm and str(m.get("name", "")).strip().lower() == scanned_name_norm)
        )
        if same_med:
            st = compute_time_status(str(m.get("scheduled_time", "")), reference_dt)
            if st is not None and st[2] in ("due_now", "passed_recent"):
                return None

    # Otherwise, check if any OTHER registered medication is currently due
    best_due: Optional[Dict[str, Any]] = None
    best_rank: Tuple[int, int] = (99, 999999)
    for m in all_medications:
        if not m.get("active", True):
            continue
        if scanned_id is not None and m.get("id") == scanned_id:
            continue
        if scanned_name_norm and str(m.get("name", "")).strip().lower() == scanned_name_norm:
            continue
        st = compute_time_status(str(m.get("scheduled_time", "")), reference_dt)
        if st is not None and st[2] in ("due_now", "passed_recent"):
            rank = (0 if st[2] == "due_now" else 1, st[0] * 60 + st[1])
            if rank < best_rank:
                best_rank = rank
                best_due = m

    return best_due


def build_message(
    code: str,
    kind: str,
    medication: Optional[Dict[str, Any]] = None,
    reference_dt: Optional[datetime] = None,
    expected_medication: Optional[Dict[str, Any]] = None,
) -> str:
    """
    Builds one announcement in language `code`.
    kind: "recognized" | "reminder" | "retry" | "wrong_medication"
    """
    spec = LANGUAGES[code]
    if kind == "retry":
        return spec["retry"]()

    if medication is None:
        raise ValueError("medication is required for recognized/reminder/wrong_medication messages")

    name = medication.get("name", "")
    if spec["use_arabic_name"] and medication.get("arabic_name"):
        name = medication["arabic_name"]

    if kind == "wrong_medication":
        exp_med = expected_medication or {}
        exp_name = exp_med.get("name", "")
        if spec["use_arabic_name"] and exp_med.get("arabic_name"):
            exp_name = exp_med["arabic_name"]
        return spec["wrong_medication"](name, exp_name)

    if kind == "unregistered_medication":
        return spec["unregistered_medication"](name)

    sched = str(medication.get("scheduled_time", ""))
    hm = parse_hhmm(sched)
    spoken_time = spec["fmt_time"](*hm) if hm else sched

    if kind == "reminder":
        return spec["reminder"](name, spoken_time)
    if kind == "recognized":
        return spec["recognized"](
            name, spoken_time, remaining_phrase(code, sched, reference_dt)
        )
    raise ValueError(f"Unknown message kind: {kind}")
