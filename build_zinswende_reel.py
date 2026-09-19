"""Reel „Neun Tage, drei Zinserhöhungen" (19.09.2026) — Format B (eigene Frames + render_reel).

Aufhänger (abgeschlossene Ereignisse, per WebSearch verifiziert am 19.09.2026):
  • 10.09.2026  EZB  +25 Bp → Einlagesatz 2,50 % (Hauptrefi 2,65 %), wirksam ab 16.09.
  • 16.09.2026  Fed  +25 Bp → 3,75–4,00 %; erste Erhöhung seit Juli 2023, Votum 12:0,
                     erste unter Chairman Kevin Warsh; Dow am Entscheidungstag −631 Punkte
  • 18.09.2026  BoJ  +25 Bp → 1,25 %; höchster Stand seit 1995, Votum 7:2
  Inflation: Euroraum 3,3 % (Aug.), Deutschland 2,9 % (Aug., Energie +10,5 % ggü. Vorjahr)
  Deutschland: Baugeld 10 J. rund 4,2 % (Interhyp, Sept. 2026); Tagesgeld Ø 1,99 %,
  beste Anbieter 3,65 % (Stand 01.09.2026)

Aufruf auf dem Server:
    venv/bin/python build_zinswende_reel.py --frames-only   # nur Frames zeichnen + messen
    venv/bin/python build_zinswende_reel.py                 # voller Bau + Telegram-Freigabe

⚠️ VOR DEM VOLLEN LAUF: OPENER_ID/CTA_ID prüfen (Poster sichten + Clip über die ganze
Länge abtasten, playbook: „das Poster zeigt nicht, was der Clip tut"). Steht eine ID auf
None, rendert render_reel an der Stelle einen Farbverlauf — das Reel läuft also auch ohne.
"""
from __future__ import annotations

import argparse
import asyncio
import dataclasses
import json
import re
import subprocess
import textwrap
from datetime import datetime, timezone
from pathlib import Path

from PIL import Image, ImageDraw

import config
from src import branding as B
from src.models import ReelScript, ScriptSegment, Word

# ── Redaktion ──────────────────────────────────────────────────────────────
TITLE = "Zinswende zurück: Drei Notenbanken in neun Tagen"
STAND = "19.09.2026"

# Voiceover: Zahlen als Wörter, keine Dezimal-/zweistelligen Prozent-Zahlwörter
# (Längenhebel #124), max. ein „—" (hier: keins), ein Doppelpunkt-Einstieg.
# 111 Wörter ⇒ rund 45 s bei 2,45–2,5 W/s.
TEXTS = [
    # Hook: Betroffenheit + Widerspruch, erster Satz 6 Wörter, schlechte Seite zuerst
    "Baugeld kostet wieder über vier Prozent. Dein Tagesgeld bringt nicht einmal zwei Prozent. "
    "In nur neun Tagen haben drei Notenbanken die Zinsen erhöht.",
    "Am zehnten September hob die Eh Zet Beh an. Am sechzehnten folgte die Fed, "
    "zum ersten Mal seit drei Jahren. Zwei Tage später zog Japan nach.",
    "Der Grund ist überall derselbe. Die Inflation ist zurück. "
    "Für dich heißt das: Kredite werden teurer, die Sparzinsen ziehen nur langsam nach.",
    "Die meisten übersehen dabei Japan. Von dort kommt seit Jahren das billige Geld für die Börsen. "
    "Es wird jetzt teurer, und vor zwei Jahren löste genau das einen Kursrutsch aus.",
    "Mehr Einordnung gibt es hier jeden Tag. Keine Anlageberatung.",
]

# Gesprochen → im Untertitel angezeigt (voiceover.md §5b)
DISPLAY_MAP = {"Eh Zet Beh": "EZB"}

# Hook-Overlay für stumme Zuschauer (max. 6–8 Wörter, im Safe-Band)
OVERLAY_LINES = ["Kredit: 4,2 %", "Sparzins: 1,99 %"]

CAPTION = (
    "Neun Tage, drei Zinserhöhungen — die Zinswende läuft wieder nach oben.\n\n"
    "• EZB, 10.09.2026: Einlagesatz 2,25 → 2,50 % (Hauptrefi 2,65 %)\n"
    "• Fed, 16.09.2026: 3,50–3,75 → 3,75–4,00 % — erste Erhöhung seit Juli 2023, Votum 12:0\n"
    "• Bank of Japan, 18.09.2026: 1,00 → 1,25 % — höchster Stand seit 1995\n\n"
    "Warum: Die Inflation zieht wieder an. Euroraum 3,3 %, Deutschland 2,9 % (August 2026), "
    "Energie +10,5 % gegenüber dem Vorjahr.\n\n"
    "Was das hier bedeutet: Baugeld mit zehn Jahren Zinsbindung liegt bei rund 4,2 % "
    "(Interhyp, September 2026). Tagesgeld bringt im Schnitt 1,99 %, die besten Anbieter 3,65 % — "
    "bei 2,9 % Inflation ist der Durchschnitt real weiter im Minus.\n\n"
    "Und der Punkt, den viele übersehen: Japan ist seit Jahren die Quelle für billiges Geld an den "
    "Börsen. Wird es dort teurer, verteuert sich weltweit geliehenes Geld — im August 2024 fiel der "
    "Nikkei nach einer BoJ-Erhöhung an einem Tag um rund 12 %.\n\n"
    f"Stand: {STAND} · Quellen: EZB, Fed, Bank of Japan, Destatis, Interhyp\n"
    "⚠️ Keine Anlageberatung — nur Bildung & Unterhaltung."
)
HASHTAGS = ["#zinsen", "#ezb", "#fed", "#notenbank", "#inflation", "#tagesgeld", "#bauzinsen",
            "#geldanlage", "#aktien", "#börse", "#investieren", "#finanzbildung"]

# Pexels-Opener/CTA: helle, bunte Hero-Motive, NIE eine verbrauchte Motivklasse
# (playbook: NYSE · Sparschwein · Baukräne · Kletterwand · Tauziehen · Papagei · … ).
# ⚠️ IDs erst nach Postersichtung eintragen; None = Farbverlauf.
OPENER_ID: int | None = None
CTA_ID: int | None = None

# ── Layout / Safe-Zone ─────────────────────────────────────────────────────
W, H = 1080, 1920
TOP = 290           # oben bleibt Platz für den IG-Profilnamen
SAFE_BOTTOM = 1250  # darunter laufen die eingebrannten Untertitel (MarginV=500)
MARGIN = 72
FOOTER = f"Keine Anlageberatung · Stand {STAND}"


def _pill(d, x: int, y: int, text: str) -> int:
    f = B.load_weighted_font(28, 700)
    tw = d.textlength(text, font=f)
    d.rounded_rectangle([x, y, x + tw + 40, y + 50], radius=25, fill=B.BLUE)
    d.text((x + 20, y + 11), text, font=f, fill=(255, 255, 255))
    return y + 50


def _title(d, y: int, text: str) -> int:
    """Titel mit Auto-Fit: verkleinert, bis jede Zeile in den Satzspiegel passt.
    (branding.wrap bricht nach ZEICHENZAHL, nicht nach Pixeln — deshalb hier messen.)"""
    avail = W - 2 * MARGIN
    for size in (58, 54, 50, 46, 42):
        f = B.load_weighted_font(size, 800)
        lines = textwrap.wrap(text, 30)
        if all(d.textlength(ln, font=f) <= avail for ln in lines):
            break
    for line in lines:
        d.text((MARGIN, y), line, font=f, fill=B.FG)
        y += int(size * 1.2)
    return y


def _footer(d, y: int) -> None:
    """Footer wandert mit dem Inhalt — sonst schreibt er in den letzten Kasten (Frame 3)."""
    d.text((MARGIN, max(1150, y + 26)), FOOTER, font=B.load_weighted_font(26, 500), fill=B.MUTED)


def _box(d, y: int, text: str, *, wrap_at: int = 46, label: str = "") -> int:
    """Hinweiskasten, der seine Höhe SELBST rechnet (build-recipes, Reel #115)."""
    lines = textwrap.wrap(text, wrap_at)
    head = 46 if label else 0
    h = 34 + head + len(lines) * 44 + 30
    d.rounded_rectangle([MARGIN, y, W - MARGIN, y + h], radius=22, fill=B.CARD)
    ty = y + 28
    if label:
        d.text((MARGIN + 28, ty), label, font=B.load_weighted_font(28, 800), fill=B.BLUE_LIGHT)
        ty += head
    f = B.load_weighted_font(32, 500)
    for line in lines:
        d.text((MARGIN + 28, ty), line, font=f, fill=B.FG)
        ty += 44
    return y + h


def _row(d, y: int, label: str, value: str, *, sub: str = "") -> int:
    """Label links, Wert rechts — Kollision vermeiden (Reel #106)."""
    h = 118 if sub else 92
    d.rounded_rectangle([MARGIN, y, W - MARGIN, y + h], radius=20, fill=B.CARD)
    d.text((MARGIN + 26, y + 22), label, font=B.load_weighted_font(34, 600), fill=B.FG)
    if sub:
        d.text((MARGIN + 26, y + 66), sub, font=B.load_weighted_font(26, 400), fill=B.MUTED)
    vf = B.load_weighted_font(40, 800)
    vw = d.textlength(value, font=vf)
    d.text((W - MARGIN - 26 - vw, y + 24), value, font=vf, fill=B.BLUE_LIGHT)
    return y + h


def _canvas():
    im = Image.new("RGB", (W, H), B.BG)
    return im, ImageDraw.Draw(im)


def frame_notenbanken(path: str) -> str:
    """S2 — die drei Entscheidungen + Balkenvergleich der Leitzinsen (gezeichnete Grafik)."""
    im, d = _canvas()
    y = _pill(d, MARGIN, TOP, "ZINSWENDE · 10.–18.09.2026") + 26
    y = _title(d, y, "Neun Tage, drei Zinserhöhungen") + 18

    banks = [("EZB · 10.09.", "Einlagesatz", 2.25, 2.50),
             ("Fed · 16.09.", "erste Erhöhung seit Juli 2023", 3.75, 4.00),
             ("BoJ · 18.09.", "höchster Stand seit 1995", 1.00, 1.25)]
    bar_x, bar_w, scale = MARGIN + 26, 520, 4.00
    for name, note, old, new in banks:
        d.rounded_rectangle([MARGIN, y, W - MARGIN, y + 184], radius=20, fill=B.CARD)
        d.text((MARGIN + 26, y + 20), name, font=B.load_weighted_font(36, 800), fill=B.FG)
        d.text((MARGIN + 26, y + 66), note, font=B.load_weighted_font(25, 400), fill=B.MUTED)
        # Balken = neues Niveau, Wert außerhalb in FG (nicht in Balkenfarbe, 12.08.)
        by = y + 118
        d.rounded_rectangle([bar_x, by, bar_x + bar_w, by + 38], radius=12, fill=B.BLUE_DEEP)
        d.rounded_rectangle([bar_x, by, bar_x + int(bar_w * new / scale), by + 38],
                            radius=12, fill=B.BLUE)
        val = f"{new:.2f}".replace(".", ",") + " %"
        d.text((bar_x + bar_w + 24, by + 2), val, font=B.load_weighted_font(36, 800), fill=B.FG)
        d.text((W - MARGIN - 26 - d.textlength("+0,25 Pp.", font=B.load_weighted_font(26, 700)),
                y + 24), "+0,25 Pp.", font=B.load_weighted_font(26, 700), fill=B.BLUE_LIGHT)
        old_s = f"von {old:.2f}".replace(".", ",") + " %"
        d.text((bar_x, by + 44), old_s, font=B.load_weighted_font(24, 400), fill=B.MUTED)
        y += 208
    _footer(d, y - 24)
    im.save(path, quality=95)
    return path


def frame_warum(path: str) -> str:
    """S3 — warum erhöht wird und was es hier kostet."""
    im, d = _canvas()
    y = _pill(d, MARGIN, TOP, "WARUM JETZT? · AUGUST 2026") + 26
    y = _title(d, y, "Die Inflation ist zurück") + 14
    y = _row(d, y, "Euroraum", "3,3 %", sub="Verbraucherpreise, August 2026") + 16
    y = _row(d, y, "Deutschland", "2,9 %", sub="Juli 2,8 % · Juni 2,3 %") + 16
    y = _row(d, y, "davon Energie", "+10,5 %", sub="gegenüber dem Vorjahr") + 26
    y = _box(d, y, "Kredite werden teurer, die Sparzinsen ziehen langsamer nach: "
                   "Baugeld (10 Jahre) rund 4,2 %, Tagesgeld im Schnitt 1,99 %.",
             label="WAS DAS HIER HEISST")
    _footer(d, y)
    im.save(path, quality=95)
    return path


def frame_japan(path: str) -> str:
    """S4 — das frische Aha: Japan als Quelle des billigen Geldes."""
    im, d = _canvas()
    y = _pill(d, MARGIN, TOP, "DER ÜBERSEHENE TEIL · TOKIO") + 26
    y = _title(d, y, "Billiges Geld aus Japan") + 14
    y = _row(d, y, "Leitzins Japan", "1,25 %", sub="18.09.2026 · höchster Stand seit 1995") + 24
    y = _box(d, y, "Jahrelang war Geld in Japan fast gratis. Es wurde dort geliehen "
                   "und weltweit in Aktien angelegt.", label="WARUM DAS ZÄHLT") + 20
    y = _box(d, y, "August 2024: Nach einer Erhöhung der Bank of Japan fiel der Nikkei "
                   "an einem Tag um rund 12 Prozent.", label="SCHON EINMAL PASSIERT")
    _footer(d, y)
    im.save(path, quality=95)
    return path


def hook_overlay(path: str) -> str:
    """Hook-Text als Overlay-PNG (wird nach render_reel per ffmpeg aufgebrannt)."""
    im = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)
    f = B.load_weighted_font(86, 900)
    y = 900
    for line in OVERLAY_LINES:
        tw = d.textlength(line, font=f)
        x = (W - tw) / 2
        for dx in (-4, 0, 4):
            for dy in (-4, 0, 4):
                if dx or dy:
                    d.text((x + dx, y + dy), line, font=f, fill=(6, 12, 24, 235))
        d.text((x, y), line, font=f, fill=(255, 255, 255, 255))
        y += 108
    im.save(path)
    return path


def measure(path: str) -> int:
    """Unterste bedruckte Zeile — muss <= SAFE_BOTTOM sein (build-recipes Pflichtcheck)."""
    im = Image.open(path).convert("L")
    rows = [y for y in range(400, 1500) if im.crop((0, y, W, y + 1)).getextrema()[1] > 60]
    return max(rows) if rows else 0


def apply_display_map(tts, mapping: dict[str, str]):
    """{"Eh Zet Beh": "EZB"} → gesprochen bleibt, Untertitel zeigt die Anzeigeform."""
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
                out.append(Word(text=shown + tail, start=words[i].start, end=words[i + n - 1].end))
                i += n
            else:
                out.append(words[i])
                i += 1
        words = out
    return dataclasses.replace(tts, words=words)


def _ensure_clip(vid: int | None) -> str | None:
    """Pexels-Clip per fester ID in den Cache holen (Suche ist unzuverlässig)."""
    if not vid:
        return None
    import httpx
    from src.render.broll import _pick_file
    r = httpx.get(f"https://api.pexels.com/videos/videos/{vid}",
                  headers={"Authorization": config.PEXELS_API_KEY}, timeout=30.0)
    r.raise_for_status()
    video = r.json()
    file = _pick_file(video)
    if not file:
        print(f"⚠️  Pexels {vid}: kein Portrait-File ≥1280 — Farbverlauf")
        return None
    target = Path(config.BROLL_CACHE_DIR) / f"pexels_{vid}_{file['height']}.mp4"
    if not target.exists():
        data = httpx.get(file["link"], timeout=180.0, follow_redirects=True)
        data.raise_for_status()
        target.write_bytes(data.content)
    return str(target)


def build_frames(base: Path) -> list[str]:
    frames = [frame_notenbanken(f"{base}_f1.jpg"),
              frame_warum(f"{base}_f2.jpg"),
              frame_japan(f"{base}_f3.jpg")]
    bad = False
    for f in frames:
        low = measure(f)
        flag = "OK " if low <= SAFE_BOTTOM else "REISST"
        print(f"  {flag} {Path(f).name}: unterste Zeile y={low} (Grenze {SAFE_BOTTOM})")
        bad |= low > SAFE_BOTTOM
    if bad:
        raise SystemExit("Safe-Zone verletzt — Layout kürzen, nicht rendern.")
    return frames


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--frames-only", action="store_true",
                    help="nur Frames zeichnen + Safe-Zone messen (kein TTS, kein Rendern)")
    ap.add_argument("--no-review", action="store_true", help="nicht nach Telegram senden")
    ap.add_argument("--opener-id", type=int, help="Pexels-ID fuer den Opener (Poster vorher sichten!)")
    ap.add_argument("--cta-id", type=int, help="Pexels-ID fuer das Schlussbild")
    args = ap.parse_args()

    global OPENER_ID, CTA_ID
    OPENER_ID = args.opener_id or OPENER_ID
    CTA_ID = args.cta_id or CTA_ID

    words = sum(len(t.split()) for t in TEXTS)
    print(f"Sprechtext: {words} Wörter ⇒ erwartet rund {words / 2.47:.0f} s")

    stamp = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
    if args.frames_only:
        base = Path(config.OUTPUT_DIR) / f"zinswende_preview_{stamp}"
        build_frames(base)
        hook_overlay(f"{base}_overlay.png")
        print(f"Frames + Overlay: {base}_f*.jpg / {base}_overlay.png")
        return

    # Stimme: voiceover.md §1 — fix, nicht variieren
    config.ELEVENLABS_STABILITY = 0.35
    config.ELEVENLABS_SIMILARITY = 0.80
    config.ELEVENLABS_STYLE = 0.05
    config.ELEVENLABS_SPEED = 0.98

    from src.render.renderer import pick_music, render_reel
    from src.storage.database import ReelRow, session_scope
    from src.tts.base import get_tts

    segments = [ScriptSegment(text=t, broll_query="") for t in TEXTS]
    script = ReelScript(hook=TEXTS[0], segments=segments,
                        caption=CAPTION, hashtags=HASHTAGS, title=TITLE)

    with session_scope() as session:
        reel = ReelRow(trend_id=0, status="draft",
                       script_json=json.dumps({"title": TITLE, "texts": TEXTS,
                                               "stand": STAND}, ensure_ascii=False),
                       caption=f"{CAPTION}\n\n{' '.join(HASHTAGS)}".strip())
        session.add(reel)
        session.flush()
        reel_id = reel.id

    base = Path(config.OUTPUT_DIR) / f"reel_{reel_id}_{stamp}"
    try:
        frames = build_frames(base)
        overlay = hook_overlay(f"{base}_overlay.png")
        tts = get_tts().synthesize(script.full_text, base.with_suffix(".mp3"))
        tts = apply_display_map(tts, DISPLAY_MAP)
        print(f"Audio: {tts.duration:.1f} s")
        if tts.duration > 48:
            print("⚠️  über 48 s — Texte straffen (Playbook-Band 35–45 s)")
        paths = [_ensure_clip(OPENER_ID), *frames, _ensure_clip(CTA_ID)]
        video = render_reel(script, tts, paths, base.with_suffix(".mp4"), pick_music())

        # Hook-Overlay aufbrennen; video_path MUSS auf die _hook.mp4 zeigen
        hooked = Path(str(base) + "_hook.mp4")
        subprocess.run([config.FFMPEG_BIN, "-y", "-hide_banner", "-loglevel", "error",
                        "-i", str(video), "-i", overlay, "-filter_complex",
                        "[0:v][1:v]overlay=0:0:enable='between(t,0.4,5.0)'[v]",
                        "-map", "[v]", "-map", "0:a", "-c:v", "libx264", "-preset", "medium",
                        "-crf", "20", "-pix_fmt", "yuv420p", "-c:a", "copy", str(hooked)],
                       check=True)
    except Exception as exc:
        with session_scope() as session:
            row = session.get(ReelRow, reel_id)
            row.status, row.error = "failed", str(exc)[:2000]
        raise

    with session_scope() as session:
        row = session.get(ReelRow, reel_id)
        row.audio_path = tts.audio_path
        row.video_path = str(hooked)
        row.status = "pending_review"
    print(f"Reel #{reel_id} fertig (pending_review): {hooked}")

    print("Frames am ECHTEN Video prüfen:")
    print(f"  for t in 3 14 26 38; do ffmpeg -y -ss $t -i {hooked} -frames:v 1 /tmp/f_$t.jpg; done")

    if not args.no_review:
        from src.review.telegram_bot import send_for_review
        asyncio.run(send_for_review(reel_id, str(hooked), row.caption))
        print("→ Telegram-Freigabe gesendet.")


if __name__ == "__main__":
    main()
