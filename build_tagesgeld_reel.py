"""Reel: "Zwei Zinswelten" — Tagesgeld Bestandskunden vs. Neukunden (Stand Ende August 2026).

Format B (Vergleich/Thema): eigene PIL-Frames + render_reel.

Quellen (FMH-Finanzberatung, Stand Ende August 2026):
  Bestandskunden-Mittelwert 0,82 % (vor 12 Monaten 0,74 %)
  Neukunden-Mittelwert      2,88 % (August 2025: 2,18 %)
  EZB-Einlagenzins          2,25 %  -> der Neukunden-SCHNITT liegt darüber
  Beste Angebote            bis 4,25 %
  Inflation Juli 2026       2,8 %   (von 2,3 % gestiegen)

Lauf auf dem Server:
    cd /opt/reel-autopilot && venv/bin/python build_tagesgeld_reel.py

Nur die Frames prüfen (ohne ElevenLabs-Kosten, ohne Rendering):
    venv/bin/python -c "import build_tagesgeld_reel as b; b.build_frames(verify=True)"

Opener-Clip VOR dem Bau abtasten (Pflicht, das Poster zeigt nicht was der Clip tut):
    for t in 0 1 2 3 4 5; do ffmpeg -y -ss $t -i <clip> -frames:v 1 /tmp/o_$t.jpg; done
"""
from __future__ import annotations

import dataclasses
import json
import re
from datetime import datetime, timezone
from pathlib import Path

from PIL import Image, ImageDraw

import config

# ── Stimme: bestaetigte Werte (Reel #78) — nicht variieren ────────────────────
config.ELEVENLABS_STABILITY = 0.35
config.ELEVENLABS_SIMILARITY = 0.80
config.ELEVENLABS_STYLE = 0.05
config.ELEVENLABS_SPEED = 0.98

from src import branding as B  # noqa: E402  (nach dem config-Setzen)
from src.models import ReelScript, ScriptSegment, Word  # noqa: E402
from src.render.renderer import pick_music, render_reel  # noqa: E402
from src.storage.database import ReelRow, session_scope  # noqa: E402

W, H = 1080, 1920
TOP = 290           # Safe-Zone oben (IG-Profilname)
SAFE_BOTTOM = 1250  # Safe-Zone unten (eingebrannte Untertitel)

# Pexels-Clips: bewaehrte helle IDs. Opener ggf. tauschen (siehe Kopf).
OPENER_ID = 34336248   # warme Farbwellen (hell/bunt, bewaehrt)
CTA_ID = 9668305       # buntes Paint (bewaehrt als CTA)

TITLE = "Tagesgeld: 0,82 % oder 2,88 % — dieselbe Bank"

# ── Voiceover ────────────────────────────────────────────────────────────────
# Regeln: Zahlen als Wörter, jede Zahl mit Einheit, kein "ein Komma ...",
# keine verblosen Fragmentketten, höchstens ein Gedankenstrich im ganzen Skript.
TEXTS = [
    # 1 Hook — Betroffenheit + Widerspruch, erster Satz unter zwölf Wörtern
    "Dein Tagesgeld bringt null Komma acht Prozent. "
    "Der Neukunde bei derselben Bank bekommt fast das Vierfache. "
    "Und niemand sagt dir Bescheid.",
    # 2 Die zwei Zinswelten
    "Die Zahlen sind von Ende August. "
    "Bestandskunden bekommen im Schnitt null Komma acht Prozent. "
    "Neukunden bekommen im Schnitt knapp drei Prozent. "
    "Das ist dieselbe Bank, dasselbe Geld, derselbe Tag.",
    # 3 Warum
    "Der Grund ist simpel. "
    "Banken zahlen für neues Geld, nicht für treues Geld. "
    "Wer bleibt, wird nicht belohnt, sondern vergessen.",
    # 4 Der Hammer: real ein Minus
    "Und jetzt kommt der eigentliche Hammer. "
    "Die Inflation lag im Juli bei zwei Komma acht Prozent. "
    "Mit null Komma acht Prozent verlierst du also real Geld. "
    "Jeden einzelnen Monat.",
    # 5 Frisches Aha
    "Noch verrückter ist das hier. "
    "Der Schnitt der Angebote für Neukunden liegt inzwischen über dem Leitzins der Eh Zet Beh. "
    "Die Banken zahlen also mehr, als sie selbst bekommen. "
    "Nur eben nicht dir.",
    # 6 CTA
    "Am zehnten September entscheidet die Eh Zet Beh neu. "
    "Ein guter Moment, den eigenen Zins einmal nachzuschauen. "
    "Folge für mehr davon.",
]

DISPLAY_MAP = {"Eh Zet Beh": "EZB"}

# Hook-Overlay für stumme Zuschauer (max. 6-8 Wörter)
OVERLAY_LINES = ["0,82 % oder 2,88 %?", "Dieselbe Bank."]

CAPTION = (
    "Zwei Zinswelten bei ein und derselben Bank: Bestandskunden bekamen Ende August "
    "im Schnitt 0,82 % aufs Tagesgeld, Neukunden 2,88 % — die besten Angebote bis 4,25 %. "
    "Bei 2,8 % Inflation ist der Bestandszins real ein Minus.\n\n"
    "Kurios: Der Neukunden-Schnitt liegt inzwischen über dem EZB-Einlagenzins von 2,25 %. "
    "Am 10. September entscheidet die EZB neu.\n\n"
    "Quelle: FMH-Finanzberatung, Stand Ende August 2026.\n\n"
    "Keine Anlageberatung."
)

HASHTAGS = ["#tagesgeld", "#zinsen", "#sparen", "#finanzen", "#inflation",
            "#ezb", "#geldanlage", "#finanzwissen", "#renditeradar"]


# ── Zeichen-Helfer ───────────────────────────────────────────────────────────
def _canvas() -> tuple[Image.Image, ImageDraw.ImageDraw]:
    im = Image.new("RGB", (W, H), B.BG)
    return im, ImageDraw.Draw(im)


def _headline(d: ImageDraw.ImageDraw, text: str, y: int = TOP) -> int:
    """Überschrift + blaue Unterstreichung. Gibt das y darunter zurück."""
    f = B.load_weighted_font(62, 800)
    lines = B.wrap_lines(text, 24)
    y = B.draw_lines(d, lines, 80, y, f, B.FG, 74)
    d.rounded_rectangle((80, y + 14, 260, y + 22), radius=4, fill=B.BLUE)
    return y + 60


def _bar(d: ImageDraw.ImageDraw, y: int, label: str, value: float, vmax: float,
         color, note: str = "") -> int:
    """Balken mit Label darüber und Wert AUSSERHALB des Balkens in FG
    (dunkles Blau auf dunklem Grund ist am Video nicht lesbar)."""
    d.text((80, y), label, font=B.load_weighted_font(38, 600), fill=B.MUTED)
    y += 52
    bw = int(700 * (value / vmax))
    d.rounded_rectangle((80, y, 80 + max(bw, 12), y + 68), radius=10, fill=color)
    d.text((80 + max(bw, 12) + 24, y + 12),
           f"{value:.2f}".replace(".", ",") + " %",
           font=B.load_weighted_font(46, 800), fill=B.FG)
    y += 84
    if note:
        y = B.wrap(d, note, B.load_weighted_font(32, 400), 80, y, 46, B.MUTED, 42)
        y += 8
    return y + 20


def _box(d: ImageDraw.ImageDraw, y: int, text: str, wrap_at: int = 34,
         accent=None) -> int:
    """Hinweiskasten, der seine Höhe SELBST rechnet (sonst läuft der Text
    unten heraus, sobald eine Zeile mehr umbricht)."""
    lines = B.wrap_lines(text, wrap_at)
    h = 44 + len(lines) * 56 + 30
    d.rounded_rectangle((80, y, W - 80, y + h), radius=18, fill=B.CARD)
    d.rounded_rectangle((80, y, 90, y + h), radius=4, fill=accent or B.BLUE)
    B.draw_lines(d, lines, 118, y + 30, B.load_weighted_font(42, 600), B.FG, 56)
    return y + h + 28


def _measure(path: str) -> int:
    """Pflichtcheck: unterste bedruckte Zeile. Muss <= SAFE_BOTTOM liegen."""
    im = Image.open(path).convert("L")
    rows = [y for y in range(TOP - 40, H - 200)
            if im.crop((0, y, W, y + 1)).getextrema()[1] > 60]
    return max(rows) if rows else 0


# ── Frames ───────────────────────────────────────────────────────────────────
def frame_zinswelten(path: str) -> str:
    im, d = _canvas()
    y = _headline(d, "Zwei Zinswelten, eine Bank")
    y = _bar(d, y, "Bestandskunden (Schnitt)", 0.82, 4.25, B.RED)
    y = _bar(d, y, "Neukunden (Schnitt)", 2.88, 4.25, B.BLUE)
    y = _bar(d, y, "Beste Angebote", 4.25, 4.25, B.BLUE_LIGHT)
    d.text((80, y), "Stand: Ende August 2026 · FMH",
           font=B.load_weighted_font(30, 400), fill=B.MUTED)
    im.save(path, quality=95)
    return path


def frame_warum(path: str) -> str:
    im, d = _canvas()
    y = _headline(d, "Warum eigentlich?")
    y = _box(d, y, "Banken zahlen für NEUES Geld, nicht für treues Geld.")
    y = _box(d, y, "Der Bestandszins zieht nur träge nach: in zwölf Monaten "
                   "von 0,74 % auf 0,82 %.")
    y = _box(d, y, "Neukunden-Angebote im selben Zeitraum: von 2,18 % auf 2,88 %.",
             accent=B.BLUE_LIGHT)
    im.save(path, quality=95)
    return path


def frame_inflation(path: str) -> str:
    im, d = _canvas()
    y = _headline(d, "Real ist das ein Minus")
    y = _bar(d, y, "Inflation (Juli 2026)", 2.80, 2.80, B.AMBER)
    y = _bar(d, y, "Dein Bestandszins", 0.82, 2.80, B.RED)
    y = _box(d, y, "Macht rund 2 % Kaufkraft pro Jahr — jeden Monat ein Stück.",
             accent=B.RED)
    d.text((80, y), "Quellen: FMH · Statistisches Bundesamt",
           font=B.load_weighted_font(30, 400), fill=B.MUTED)
    im.save(path, quality=95)
    return path


def frame_ezb(path: str) -> str:
    im, d = _canvas()
    y = _headline(d, "Der kuriose Teil")
    y = _bar(d, y, "EZB-Einlagenzins", 2.25, 2.88, B.MUTED)
    y = _bar(d, y, "Neukunden-Schnitt", 2.88, 2.88, B.BLUE)
    y = _box(d, y, "Banken zahlen im Schnitt mehr, als sie bei der EZB bekommen. "
                   "Nur eben nicht den eigenen Bestandskunden.")
    d.text((80, y), "EZB-Entscheid: 10. September 2026",
           font=B.load_weighted_font(32, 600), fill=B.BLUE_LIGHT)
    im.save(path, quality=95)
    return path


def overlay_png(path: str) -> str:
    """Hook-Overlay für stumme Zuschauer — transparent, wird per ffmpeg
    auf die ersten Sekunden des Openers gelegt."""
    im = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)
    f = B.load_weighted_font(88, 900)
    y = 470
    for line in OVERLAY_LINES:
        w = d.textlength(line, font=f)
        x = (W - w) / 2
        for dx in (-4, -2, 0, 2, 4):          # kraeftige Kontur
            for dy in (-4, -2, 0, 2, 4):
                d.text((x + dx, y + dy), line, font=f, fill=(0, 0, 0, 235))
        d.text((x, y), line, font=f, fill=(255, 255, 255, 255))
        y += 112
    im.save(path)
    return path


FRAMES = [("zinswelten", frame_zinswelten), ("warum", frame_warum),
          ("inflation", frame_inflation), ("ezb", frame_ezb)]


def build_frames(base: str = "/tmp/tagesgeld", verify: bool = False) -> list[str]:
    paths = []
    for name, fn in FRAMES:
        p = fn(f"{base}_{name}.jpg")
        paths.append(p)
        if verify:
            last = _measure(p)
            flag = "OK " if last <= SAFE_BOTTOM else "!! SAFE-ZONE GERISSEN"
            print(f"{flag} {name}: unterste Zeile y={last} (max {SAFE_BOTTOM})")
    if verify:
        overlay_png(f"{base}_overlay.png")
        print(f"Overlay: {base}_overlay.png")
    return paths


# ── Sprechtext != Anzeigetext ────────────────────────────────────────────────
def apply_display_map(tts, mapping: dict[str, str]):
    def norm(t: str) -> str:
        return re.sub(r"[^0-9A-Za-zÄÖÜäöüß]", "", t).lower()

    words = list(tts.words)
    for spoken, shown in mapping.items():
        parts = [norm(x) for x in spoken.split()]
        n = len(parts)
        out, i = [], 0
        while i < len(words):
            if [norm(w.text) for w in words[i:i + n]] == parts:
                tail = re.sub(r"^[0-9A-Za-zÄÖÜäöüß]*", "", words[i + n - 1].text)
                out.append(Word(text=shown + tail,
                                start=words[i].start, end=words[i + n - 1].end))
                i += n
            else:
                out.append(words[i])
                i += 1
        words = out
    return dataclasses.replace(tts, words=words)


# ── Pexels-Clips per ID forcieren ────────────────────────────────────────────
def _force_clips(ids: list[int]) -> None:
    import httpx

    from src.render import broll as broll_mod
    from src.render.broll import _pick_file

    def ensure(vid: int) -> str | None:
        r = httpx.get(f"https://api.pexels.com/videos/videos/{vid}",
                      headers={"Authorization": config.PEXELS_API_KEY}, timeout=30)
        r.raise_for_status()
        return _pick_file(r.json())

    queue = [ensure(v) for v in ids]
    broll_mod.PexelsBroll.fetch = lambda self, q, s: (queue.pop(0) if queue else None)


def _burn_overlay(video: Path, overlay: str) -> Path:
    import subprocess

    out = video.with_name(video.stem + "_hook.mp4")
    subprocess.run(
        [config.FFMPEG_BIN, "-y", "-i", str(video), "-i", overlay,
         "-filter_complex",
         "[0:v][1:v]overlay=0:0:enable='between(t,0.4,5.0)'[v]",
         "-map", "[v]", "-map", "0:a", "-c:v", "libx264", "-preset", "medium",
         "-crf", "20", "-pix_fmt", "yuv420p", "-c:a", "copy", str(out)],
        check=True)
    return out


# ── Build ────────────────────────────────────────────────────────────────────
def main() -> int | None:
    from src.tts.base import get_tts

    segments = [ScriptSegment(text=t, broll_query="") for t in TEXTS]
    script = ReelScript(hook=TEXTS[0], segments=segments,
                        caption=CAPTION, hashtags=HASHTAGS, title=TITLE)

    with session_scope() as session:
        reel = ReelRow(trend_id=0,
                       script_json=json.dumps({"texts": TEXTS, "title": TITLE},
                                              ensure_ascii=False),
                       caption=f"{CAPTION}\n\n{' '.join(HASHTAGS)}".strip(),
                       status="draft")
        session.add(reel)
        session.flush()
        reel_id = reel.id

    stamp = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
    base = Path(config.OUTPUT_DIR) / f"reel_{reel_id}_{stamp}"

    frames = build_frames(str(base), verify=True)
    overlay = overlay_png(f"{base}_overlay.png")

    _force_clips([OPENER_ID, CTA_ID])
    from src.render.broll import PexelsBroll
    broll = PexelsBroll()

    tts = get_tts().synthesize(script.full_text, base.with_suffix(".mp3"))
    tts = apply_display_map(tts, DISPLAY_MAP)

    paths = [broll.fetch("", 2.0)] + frames + [broll.fetch("", 2.0)]
    video = render_reel(script, tts, paths, base.with_suffix(".mp4"), pick_music())
    video = _burn_overlay(Path(video), overlay)

    with session_scope() as session:
        row = session.get(ReelRow, reel_id)
        row.audio_path = tts.audio_path
        row.video_path = str(video)
        row.status = "pending_review"

    print(f"Reel #{reel_id} fertig: {video}")

    from src.review.telegram_bot import send_for_review
    send_for_review(reel_id, str(video), f"{CAPTION}\n\n{' '.join(HASHTAGS)}")
    print(f"Reel #{reel_id} zur Freigabe nach Telegram geschickt.")
    return reel_id


if __name__ == "__main__":
    main()
