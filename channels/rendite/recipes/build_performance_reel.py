"""Rückblick-REEL: Was wurde aus den Aktien, die wir vor einem Monat vorgestellt haben?

Datengetrieben statt von Hand betextet: Die Aktien kommen aus der Story-DB (veröffentlichte
Analyse-Karten `kind in (candidate, trend)` rund um HEUTE − 30 Tage), der Einstiegskurs ist
der Kurs auf der damaligen Karte (`analysis_json.metrics.price`), der aktuelle Kurs und die
Vergleichsindizes (DAX, S&P 500) kommen frisch von yfinance. Daraus entstehen Voiceover
(Zahlen als Wörter, konkrete Daten) und vier Frames:

    Opener (Pexels, Hook-Overlay) → Ranking → Top → Flop → Bilanz vs. Index → CTA

Compliance: reine Rückschau auf veröffentlichte Analysen, Gewinner UND Verlierer, kein
Kauf-/Verkaufsaufruf, „vergangene Entwicklung ist keine Garantie" im Bild und in der Caption.

Aufruf auf dem Server (/opt/reel-autopilot):
    DRY_RUN=1 venv/bin/python build_performance_reel.py   # nur Frames + Skript + Queue-Check
    SEND_REVIEW=1 venv/bin/python build_performance_reel.py   # TTS, Render, Telegram-Freigabe
Optionale Umgebungsvariablen:
    FROM=2026-08-22 TO=2026-08-29   Zeitraum der Karten (Vorgabe: heute−30 ± 4 Tage)
    MAX_ROWS=8                      Zeilen im Ranking (bei mehr: stärkste + schwächste Hälfte)
    OPENER_ID / CTA_ID              Pexels-IDs (Vorgabe: NYSE+Flagge / buntes Paint)
    NAME_OVERRIDES='{"ASML.AS": "Ah Es Em El"}'  gesprochener Name je Ticker
    DEMO=1                          erfundene Beispieldaten, nur für Layout-Tests (kein TTS/DB)
"""
import asyncio
import json
import os
import re
import statistics
import subprocess
import textwrap
from dataclasses import dataclass, field, replace
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

import httpx
from PIL import Image, ImageDraw

import config
from src import branding
from src.models import ReelScript, ScriptSegment, Word
from src.render.broll import _pick_file
from src.render.renderer import pick_music, render_reel, segment_times
from src.stocks.stock_reel import _spoken_name
from src.storage.database import ReelRow, StoryRow, session_scope

# ── Stimme: vom User bestätigte Werte (voiceover.md, Reel #78) — nicht variieren ──
config.ELEVENLABS_STABILITY = 0.35
config.ELEVENLABS_SIMILARITY = 0.80
config.ELEVENLABS_STYLE = 0.05
config.ELEVENLABS_SPEED = 0.98

_OPENER_ID = int(os.getenv("OPENER_ID", "5635831"))  # NYSE + Flagge (bewährt)
_CTA_ID = int(os.getenv("CTA_ID", "9668305"))        # buntes Paint (bewährt)
DRY_RUN = os.getenv("DRY_RUN") == "1"
DEMO = os.getenv("DEMO") == "1"
MAX_ROWS = int(os.getenv("MAX_ROWS", "8"))

W, H = 1080, 1920
F = branding.load_font
BG, CARD, BLUE, BLUEL, FG, MUTED = (branding.BG, branding.CARD, branding.BLUE,
                                    branding.BLUE_LIGHT, branding.FG, branding.MUTED)
RED, GREEN = branding.RED, branding.GREEN
WHITE = (255, 255, 255)
TOP = 290  # Safe-Band: Inhalt y 290–1250

# Aussprache (voiceover.md §5) → Anzeige im Untertitel via _display_map.
_PHONETIC = {
    "NVIDIA": "Enwidia", "Nvidia": "Enwidia", "Palantir": "Palantier", "Broadcom": "Brodkom",
    "ASML": "Ah Es Em El", "AMD": "Ej Em Dieh", "PayPal": "Pei Pal", "CoreWeave": "Kor Wief",
    "Robinhood": "Robin Hud", "AppLovin": "App Lovin",
}
_MONTHS = ["Januar", "Februar", "März", "April", "Mai", "Juni", "Juli", "August",
           "September", "Oktober", "November", "Dezember"]


# ── Zahlen & Daten als gesprochene Wörter ─────────────────────────────────
_ONES = ["null", "eins", "zwei", "drei", "vier", "fünf", "sechs", "sieben", "acht", "neun",
         "zehn", "elf", "zwölf", "dreizehn", "vierzehn", "fünfzehn", "sechzehn", "siebzehn",
         "achtzehn", "neunzehn"]
_TENS = {2: "zwanzig", 3: "dreißig", 4: "vierzig", 5: "fünfzig", 6: "sechzig",
         7: "siebzig", 8: "achtzig", 9: "neunzig"}


def num_de(n: int) -> str:
    """Kardinalzahl 0–999 999 als Wort. Endet sie auf 1 und folgt ein Nomen, nimmt der
    Aufrufer `num_de(n)[:-1]` bzw. sagt es anders („ein Prozent")."""
    def lt100(k):
        if k < 20:
            return _ONES[k]
        t, u = divmod(k, 10)
        return _TENS[t] if u == 0 else ("ein" if u == 1 else _ONES[u]) + "und" + _TENS[t]

    def lt1000(k):
        h, r = divmod(k, 100)
        s = (("ein" if h == 1 else _ONES[h]) + "hundert") if h else ""
        return s + (lt100(r) if r else "")

    if n == 0:
        return "null"
    th, r = divmod(n, 1000)
    s = (("ein" if th == 1 else lt1000(th)) + "tausend") if th else ""
    return s + (lt1000(r) if r else "")


def _count(n: int) -> str:
    """Zahl vor einem Nomen: 1 → „ein", sonst Kardinalzahl."""
    return "ein" if n == 1 else num_de(n)


def day_de(d: date) -> str:
    """Datum im Dativ: „sechsundzwanzigsten August"."""
    special = {1: "ersten", 3: "dritten", 7: "siebten", 8: "achten"}
    day = special.get(d.day) or (num_de(d.day) + ("sten" if d.day >= 20 else "ten"))
    return f"{day} {_MONTHS[d.month - 1]}"


def pct_amount(x: float) -> str:
    """|x| gerundet als „zwölf Prozent" (ohne Vorzeichen)."""
    r = round(abs(x))
    return "knapp einem Prozent" if r == 0 else f"{_count(r)} Prozent"


def pct_noun(x: float) -> str:
    """„ein Plus von zwölf Prozent" / „ein Minus von drei Prozent"."""
    if round(abs(x)) == 0:
        return "praktisch keine Veränderung"
    return f"ein {'Plus' if x > 0 else 'Minus'} von {pct_amount(x)}"


def pct_fig(x: float) -> str:
    """Frame-Anzeige: „+12,3 %" / „−4,1 %" (echtes Minuszeichen)."""
    s = f"{abs(x):.1f}".replace(".", ",")
    return f"+{s} %" if x >= 0 else f"−{s} %"


def price_fig(p: float, cur: str) -> str:
    sym = {"USD": "$", "EUR": "€"}.get(cur, cur)
    s = f"{p:,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")
    return f"{s} {sym}"


def _dmy(d: date) -> str:
    return d.strftime("%d.%m.%Y")


# ── Daten ──────────────────────────────────────────────────────────────────
@dataclass
class Pick:
    ticker: str
    name: str
    market: str
    currency: str
    card_date: date
    entry: float
    now: float = 0.0
    now_date: date | None = None
    closes: list[float] = field(default_factory=list)

    @property
    def pct(self) -> float:
        return (self.now / self.entry - 1) * 100


def _today() -> date:
    return datetime.now(ZoneInfo(config.TIMEZONE)).date()


def _window() -> tuple[str, str]:
    ref = _today() - timedelta(days=30)
    lo = os.getenv("FROM") or (ref - timedelta(days=4)).isoformat()
    hi = os.getenv("TO") or (ref + timedelta(days=4)).isoformat()
    return lo, hi


def load_picks(lo: str, hi: str) -> list[Pick]:
    """Veröffentlichte Analyse-Karten im Zeitraum, je Ticker die früheste."""
    from sqlalchemy import select

    picks: dict[str, Pick] = {}
    with session_scope() as s:
        rows = s.execute(
            select(StoryRow).where(
                StoryRow.kind.in_(("candidate", "trend")),
                StoryRow.ticker != "",
                StoryRow.status == "published",
                StoryRow.trade_date >= lo, StoryRow.trade_date <= hi,
            ).order_by(StoryRow.trade_date, StoryRow.id)
        ).scalars().all()
        for r in rows:
            if r.ticker in picks:
                continue
            try:
                m = (json.loads(r.analysis_json or "{}") or {}).get("metrics") or {}
            except ValueError:
                m = {}
            if not m.get("price"):
                print(f"  ! {r.ticker} ({r.trade_date}): kein Kartenkurs in analysis_json — übersprungen")
                continue
            picks[r.ticker] = Pick(ticker=r.ticker, name=m.get("name") or r.ticker,
                                   market=r.market or m.get("market", "US"),
                                   currency=m.get("currency", "USD"),
                                   card_date=date.fromisoformat(r.trade_date),
                                   entry=float(m["price"]))
    return list(picks.values())


def _closes_since(ticker: str, start: date) -> list[tuple[date, float]]:
    import math

    import yfinance as yf

    hist = yf.Ticker(ticker).history(start=start.isoformat(), interval="1d")
    out = []
    for ts, c in zip(hist.index, hist["Close"].tolist()):
        if math.isfinite(float(c)):
            out.append((ts.date(), float(c)))
    return out


def attach_prices(picks: list[Pick]) -> list[Pick]:
    done = []
    for p in picks:
        bars = _closes_since(p.ticker, p.card_date)
        if not bars:
            print(f"  ! {p.ticker}: keine Kurse seit {p.card_date} — übersprungen")
            continue
        p.now_date, p.now = bars[-1]
        p.closes = [p.entry] + [c for _, c in bars]
        done.append(p)
    return done


def index_perf(symbol: str, start: date) -> tuple[float, date] | None:
    """Indexentwicklung vom letzten Schluss VOR `start` (wie der Kartenkurs) bis heute."""
    bars = _closes_since(symbol, start - timedelta(days=7))
    before = [c for d, c in bars if d < start]
    if not before or not bars:
        return None
    return (bars[-1][1] / before[-1] - 1) * 100, bars[-1][0]


def demo_data() -> tuple[list[Pick], dict]:
    import random

    rnd = random.Random(7)
    raw = [("SAP.DE", "SAP SE", "EU", "EUR", 241.3, 1.071), ("NVDA", "NVIDIA Corporation", "US", "USD", 178.2, 1.186),
           ("RHM.DE", "Rheinmetall AG", "EU", "EUR", 1720.0, 0.914), ("AAPL", "Apple Inc.", "US", "USD", 226.0, 1.032),
           ("ASML.AS", "ASML Holding N.V.", "EU", "EUR", 690.5, 1.121), ("PYPL", "PayPal Holdings, Inc.", "US", "USD", 69.4, 0.862)]
    picks = []
    for i, (t, n, mk, cur, e, f) in enumerate(raw):
        closes = [e]
        for k in range(1, 22):
            closes.append(closes[-1] * (1 + (f - 1) / 21 + rnd.uniform(-0.012, 0.012)))
        closes[-1] = e * f
        picks.append(Pick(t, n, mk, cur, date(2026, 8, 24 + i % 4), e, e * f,
                          date(2026, 9, 25), closes))
    return picks, {"DAX": (1.8, date(2026, 9, 25)), "S&P 500": (2.6, date(2026, 9, 25))}


# ── Namen: gesprochen vs. angezeigt ────────────────────────────────────────
def _names(picks: list[Pick]) -> tuple[dict[str, str], dict[str, str]]:
    """ticker → gesprochener Name, plus Anzeige-Map {gesprochen: angezeigt}."""
    overrides = json.loads(os.getenv("NAME_OVERRIDES") or "{}")
    spoken, display = {}, {}
    for p in picks:
        shown = _spoken_name(p.name)
        said = overrides.get(p.ticker) or _PHONETIC.get(shown) or _PHONETIC.get(shown.upper()) or shown
        spoken[p.ticker] = said
        if said != shown:
            display[said] = shown
    return spoken, display


# ── Voiceover (Zahlen als Wörter, konkrete Daten, max. ein Gedankenstrich) ───
def build_texts(picks: list[Pick], idx: dict, spoken: dict) -> tuple[list[str], str]:
    ranked = sorted(picks, key=lambda p: p.pct, reverse=True)
    top, flop = ranked[0], ranked[-1]
    n, k = len(picks), sum(1 for p in picks if p.pct > 0)
    avg = statistics.mean(p.pct for p in picks)
    stand = max(p.now_date for p in picks)
    first = min(p.card_date for p in picks)
    phase = "Anfang" if first.day < 10 else "Mitte" if first.day < 20 else "Ende"

    if top.pct > 0 > flop.pct:
        hook = (f"Plus {pct_amount(top.pct)} in nur einem Monat. "
                f"Und direkt daneben minus {pct_amount(flop.pct)}.")
        overlay = [(pct_fig(top.pct), GREEN), ("vs. " + pct_fig(flop.pct), RED), ("in nur 1 Monat", WHITE)]
    elif flop.pct >= 0:
        hook = f"Alle {num_de(n)} Aktien liegen im Plus, und das nach nur einem Monat."
        overlay = [(f"Alle {n} im Plus", GREEN), ("nach nur 1 Monat", WHITE)]
    else:
        hook = (f"Minus {pct_amount(flop.pct)} in nur einem Monat. "
                f"Und das war nicht die einzige Aktie im Minus.")
        overlay = [(pct_fig(flop.pct), RED), ("in nur 1 Monat", WHITE)]

    davon = "keine" if k == 0 else ("eine" if k == 1 else num_de(k))
    minus = n - k
    rest = "keine" if minus == 0 else ("eine" if minus == 1 else num_de(minus))
    t_rank = (f"{phase} {_MONTHS[first.month - 1]} haben wir dir {num_de(n)} Aktien vorgestellt, "
              f"mit Charttechnik und Fundamentaldaten. Bis zum {day_de(stand)} liegen "
              f"{davon} davon im Plus und {rest} im Minus.")

    if top.pct > 0:
        t_top = (f"Am stärksten lief {spoken[top.ticker]}. Seit unserer Analyse am "
                 f"{day_de(top.card_date)} ist die Aktie um {pct_amount(top.pct)} gestiegen.")
    else:
        t_top = (f"Am besten hielt sich noch {spoken[top.ticker]}, mit "
                 f"{pct_noun(top.pct)} seit dem {day_de(top.card_date)}.")
    if flop.pct < 0:
        t_flop = (f"Am schwächsten lief {spoken[flop.ticker]}. Seit dem "
                  f"{day_de(flop.card_date)} ging es um {pct_amount(flop.pct)} nach unten.")
    else:
        t_flop = (f"Selbst das Schlusslicht, {spoken[flop.ticker]}, liegt seit dem "
                  f"{day_de(flop.card_date)} noch {pct_amount(flop.pct)} im Plus.")

    t_score = f"Im Schnitt kommen alle {num_de(n)} Aktien auf {pct_noun(avg)}."
    if "DAX" in idx:
        t_score += f" Der Dax kam im selben Zeitraum auf {pct_noun(idx['DAX'][0])}."
    if "S&P 500" in idx:
        t_score += f" Der Es und Peh fünfhundert kam auf {pct_noun(idx['S&P 500'][0])}."
    if idx:
        # Vergleich auf den GESPROCHENEN (gerundeten) Werten, sonst hört man
        # „drei gegen drei" und bekommt „vorne" erzählt.
        a, marks = round(avg), [round(v[0]) for v in idx.values()]
        if a > max(marks):
            t_score += " Damit lagen unsere Aktien im Schnitt vorne."
        elif a < min(marks):
            t_score += " Damit lagen unsere Aktien im Schnitt hinten."
        else:
            t_score += " Damit lagen unsere Aktien ungefähr gleichauf mit dem Markt."
    t_score += (" Und ja, wir zeigen dir bewusst auch die Verlierer. Denn eine Analyse ist keine "
                "Garantie, sondern eine Momentaufnahme.")
    t_cta = "Folg uns, dann zeigen wir dir auch nächsten Monat ehrlich, was aus unseren Analysen geworden ist."
    return [hook, t_rank, t_top, t_flop, t_score, t_cta], overlay


def _display_texts(texts: list[str], mapping: dict[str, str]) -> list[str]:
    """Segmenttexte in Anzeigeform, damit die Wortzahl pro Segment zu den
    zusammengezogenen Untertitel-Wörtern passt (render_reel zählt Wörter)."""
    out = []
    for t in texts:
        for said, shown in mapping.items():
            t = t.replace(said, shown)
        out.append(t)
    return out


def apply_display_map(tts, mapping: dict[str, str]):
    """Rezept aus build-recipes.md: gesprochen bleibt, Untertitel zeigt die Anzeigeform."""
    def norm(t: str) -> str:
        return re.sub(r"[^0-9A-Za-zÄÖÜäöüß]", "", t).lower()

    words = list(tts.words)
    for said, shown in mapping.items():
        parts = [norm(x) for x in said.split()]
        n = len(parts)
        out, i = [], 0
        while i < len(words):
            if [norm(w.text) for w in words[i:i + n]] == parts:
                tail = re.sub(r"^[0-9A-Za-zÄÖÜäöüß]*", "", words[i + n - 1].text)
                out.append(Word(text=shown + tail, start=words[i].start, end=words[i + n - 1].end))
                i += n
            else:
                out.append(words[i]); i += 1
        words = out
    return replace(tts, words=words)


# ── Frames ────────────────────────────────────────────────────────────────
def _canvas():
    img = Image.new("RGB", (W, H), BG)
    return img, ImageDraw.Draw(img)


def _kicker(d, text, color=BLUE):
    f = F(34, bold=True)
    tw = d.textlength(text, font=f)
    d.rounded_rectangle((60, TOP, 60 + tw + 46, TOP + 62), radius=16, fill=color)
    d.text((60 + 23, TOP + 12), text, font=f, fill=WHITE)


def _footer(d):
    d.line((60, H - 118, W - 60, H - 118), fill=MUTED, width=2)
    d.text((60, H - 102), "Keine Anlageberatung · keine Kauf-/Verkaufsempfehlung · Werbung",
           font=F(23), fill=MUTED)


def _rtext(d, right_x, y, text, font, fill):
    d.text((right_x - d.textlength(text, font=font), y), text, font=font, fill=fill)


def _fit(d, text, size, max_w, bold=True):
    """Text auf max_w kürzen (mit …), damit lange Firmennamen nicht in Zahlen laufen."""
    f = F(size, bold=bold)
    if d.textlength(text, font=f) <= max_w:
        return text
    while text and d.textlength(text + "…", font=f) > max_w:
        text = text[:-1]
    return text.rstrip() + "…"


def _note(d, y, head, text, head_col, bg, wrap_at=44):
    """Hinweiskasten, der seine Höhe selbst rechnet (build-recipes.md, #115)."""
    lines = textwrap.wrap(text, wrap_at)
    h = 70 + len(lines) * 44 + 26
    d.rounded_rectangle((60, y, W - 60, y + h), radius=20, fill=bg)
    d.text((92, y + 20), head, font=F(30, bold=True), fill=head_col)
    branding.wrap(d, text, F(31), 92, y + 70, wrap_at, FG, 44)
    return y + h


def _save(img, name) -> str:
    out = Path(config.OUTPUT_DIR) / name
    img.save(out, quality=92)
    return str(out)


def _short(p: Pick) -> str:
    return re.sub(r"\s*(,?\s*(Inc\.?|Corporation|Corp\.?|Holdings?|N\.V\.|SE|AG|plc|Ltd\.?|S\.A\.))+$",
                  "", p.name).strip() or p.ticker


def _rows_for_ranking(picks: list[Pick]) -> tuple[list[Pick], bool]:
    ranked = sorted(picks, key=lambda p: p.pct, reverse=True)
    if len(ranked) <= MAX_ROWS:
        return ranked, False
    half = MAX_ROWS // 2
    return ranked[:half] + ranked[-half:], True


def frame_ranking(picks: list[Pick]) -> str:
    img, d = _canvas()
    _kicker(d, "WATCHLIST-CHECK · 1 MONAT")
    d.text((60, TOP + 84), "Was wurde aus", font=F(56, bold=True), fill=FG)
    d.text((60, TOP + 150), "unseren Aktien?", font=F(56, bold=True), fill=FG)
    first, last = min(p.card_date for p in picks), max(p.card_date for p in picks)
    stand = max(p.now_date for p in picks)
    span = _dmy(first) if first == last else f"{first:%d.%m.}–{_dmy(last)}"
    d.text((60, TOP + 226), f"vorgestellt {span} · Stand {_dmy(stand)}", font=F(28), fill=MUTED)
    rows, cut = _rows_for_ranking(picks)
    maxabs = max(abs(p.pct) for p in rows) or 1
    y0 = TOP + 290
    rh = min(112, (1235 - y0 - (40 if cut else 0)) // len(rows))
    for i, p in enumerate(rows):
        y = y0 + i * rh
        col = GREEN if p.pct >= 0 else RED
        pf = F(40, bold=True)
        val = pct_fig(p.pct)
        vw = d.textlength(val, font=pf)
        d.text((60, y + 4), _fit(d, _short(p), 34, W - 120 - vw - 30), font=F(34, bold=True), fill=FG)
        _rtext(d, W - 60, y, val, pf, col)
        d.rounded_rectangle((60, y + 52, W - 60, y + 64), radius=6, fill=CARD)
        bw = max(12, int((W - 120) * abs(p.pct) / maxabs))
        d.rounded_rectangle((60, y + 52, 60 + bw, y + 64), radius=6, fill=col)
    if cut:
        d.text((60, y0 + len(rows) * rh + 4),
               f"Auswahl: stärkste & schwächste {MAX_ROWS // 2} von {len(picks)}", font=F(26), fill=MUTED)
    _footer(d)
    return _save(img, "perf_frame_ranking.jpg")


def _sparkline(d, box, closes, col):
    x0, y0, x1, y1 = box
    lo, hi = min(closes), max(closes)
    pad = (hi - lo) * 0.08 or 1
    lo, hi = lo - pad, hi + pad

    def pt(i, v):
        return (x0 + (x1 - x0) * i / max(len(closes) - 1, 1), y1 - (y1 - y0) * (v - lo) / (hi - lo))

    ey = pt(0, closes[0])[1]
    for x in range(int(x0), int(x1), 24):  # gestrichelte Linie = Kurs auf der Karte
        d.line((x, ey, min(x + 12, x1), ey), fill=MUTED, width=3)
    d.line([pt(i, v) for i, v in enumerate(closes)], fill=col, width=7, joint="curve")
    ex, ey2 = pt(len(closes) - 1, closes[-1])
    d.ellipse((ex - 12, ey2 - 12, ex + 12, ey2 + 12), fill=col)
    sx, sy = pt(0, closes[0])
    d.ellipse((sx - 10, sy - 10, sx + 10, sy + 10), fill=MUTED)


def _frame_single(p: Pick, kicker: str, kcol, name: str) -> str:
    img, d = _canvas()
    _kicker(d, kicker, kcol)
    d.text((60, TOP + 84), _fit(d, _short(p), 60, W - 120), font=F(60, bold=True), fill=FG)
    x = branding.market_badge(d, 60, TOP + 172, p.market)
    d.text((x, TOP + 172), p.ticker, font=F(36, bold=True), fill=MUTED)
    col = GREEN if p.pct >= 0 else RED
    d.text((60, TOP + 240), pct_fig(p.pct), font=F(132, bold=True), fill=col)
    d.text((60, TOP + 400), f"seit unserer Analyse am {_dmy(p.card_date)}", font=F(30), fill=MUTED)
    y = TOP + 470
    d.rounded_rectangle((60, y, W - 60, y + 180), radius=20, fill=CARD)
    d.text((92, y + 22), f"Kurs auf der Karte ({p.card_date:%d.%m.})", font=F(29), fill=MUTED)
    _rtext(d, W - 92, y + 18, price_fig(p.entry, p.currency), F(38, bold=True), FG)
    d.text((92, y + 106), f"Schlusskurs {_dmy(p.now_date)}", font=F(29), fill=MUTED)
    _rtext(d, W - 92, y + 102, price_fig(p.now, p.currency), F(38, bold=True), col)
    _sparkline(d, (80, y + 230, W - 80, 1225), p.closes, col)
    _footer(d)
    return _save(img, name)


def frame_top(picks):
    p = max(picks, key=lambda p: p.pct)
    return _frame_single(p, "STÄRKSTE AKTIE", GREEN if p.pct >= 0 else BLUE, "perf_frame_top.jpg")


def frame_flop(picks):
    p = min(picks, key=lambda p: p.pct)
    return _frame_single(p, "SCHWÄCHSTE AKTIE", RED if p.pct < 0 else BLUE, "perf_frame_flop.jpg")


def frame_score(picks, idx) -> str:
    img, d = _canvas()
    n, k = len(picks), sum(1 for p in picks if p.pct > 0)
    _kicker(d, "DIE BILANZ")
    d.text((60, TOP + 84), f"{k} von {n}", font=F(96, bold=True), fill=GREEN if k * 2 >= n else RED)
    d.text((60, TOP + 196), "Aktien liegen im Plus", font=F(46, bold=True), fill=FG)
    rows = [("Ø unsere Aktien", statistics.mean(p.pct for p in picks), BLUEL)]
    rows += [(name, v[0], MUTED) for name, v in idx.items()]
    maxabs = max(abs(v) for _, v, _ in rows) or 1
    y = TOP + 300
    for label, v, lcol in rows:
        col = GREEN if v >= 0 else RED
        d.rounded_rectangle((60, y, W - 60, y + 104), radius=20, fill=CARD)
        d.text((92, y + 16), label, font=F(34, bold=True), fill=FG if lcol is BLUEL else FG)
        _rtext(d, W - 92, y + 12, pct_fig(v), F(44, bold=True), col)
        bw = max(12, int((W - 184) * abs(v) / maxabs))
        d.rounded_rectangle((92, y + 70, 92 + bw, y + 82), radius=6, fill=col)
        y += 104 + 14
    first = min(p.card_date for p in picks)
    _note(d, y + 12, "Ehrlich bleibt ehrlich",
          f"Gleich gewichtet, Kurs der Karte bis Schlusskurs. Indizes ab {_dmy(first)}. "
          "Vergangene Entwicklung ist keine Garantie für die Zukunft.", BLUEL, (24, 32, 44))
    _footer(d)
    return _save(img, "perf_frame_score.jpg")


def hook_overlay(lines) -> str:
    """Transparentes PNG mit dem Hook (max. 6–8 Wörter), wirkt auch ohne Ton."""
    img = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    sizes = [112, 112, 64] if len(lines) == 3 else [104, 64]
    y = 640
    for (text, col), size in zip(lines, sizes):
        f = F(size, bold=True)
        x = (W - d.textlength(text, font=f)) / 2
        ow = 7 if size > 80 else 5
        for dx in range(-ow, ow + 1, 2):
            for dy in range(-ow, ow + 1, 2):
                if dx or dy:
                    d.text((x + dx, y + dy), text, font=f, fill=(0, 0, 0, 255))
        d.text((x, y), text, font=f, fill=col + (255,) if len(col) == 3 else col)
        y += size + 22
    out = Path(config.OUTPUT_DIR) / "perf_hook_overlay.png"
    img.save(out)
    return str(out)


def _lowest_ink(path: str) -> int:
    """Pflichtcheck (build-recipes.md): letzte helle Zeile oberhalb des Footers ≤ 1250."""
    im = Image.open(path).convert("L")
    return max((y for y in range(400, H - 140)
                if im.crop((0, y, W, y + 1)).getextrema()[1] > 60), default=0)


# ── Pexels ────────────────────────────────────────────────────────────────
def _ensure_clip(vid: int) -> str:
    cache = Path(config.BROLL_CACHE_DIR)
    for p in cache.glob(f"pexels_{vid}_*.mp4"):
        return str(p)
    r = httpx.get(f"https://api.pexels.com/videos/videos/{vid}",
                  headers={"Authorization": config.PEXELS_API_KEY}, timeout=30)
    r.raise_for_status()
    fl = _pick_file(r.json())
    if not fl:
        raise SystemExit(f"kein Portrait-File für {vid}")
    target = cache / f"pexels_{vid}_{fl['height']}.mp4"
    data = httpx.get(fl["link"], timeout=120, follow_redirects=True)
    data.raise_for_status()
    cache.mkdir(parents=True, exist_ok=True)
    target.write_bytes(data.content)
    return str(target)


def _caption(picks, idx) -> str:
    ranked = sorted(picks, key=lambda p: p.pct, reverse=True)
    first = min(p.card_date for p in picks)
    stand = max(p.now_date for p in picks)
    k = sum(1 for p in picks if p.pct > 0)
    lines = [f"📊 Watchlist-Check: Was wurde aus den Aktien, die wir ab dem {_dmy(first)} "
             f"vorgestellt haben? Stand {_dmy(stand)}: {k} von {len(picks)} im Plus.", ""]
    lines += [f"{'🟢' if p.pct >= 0 else '🔴'} {_short(p)}: {pct_fig(p.pct)}  "
              f"({price_fig(p.entry, p.currency)} → {price_fig(p.now, p.currency)})" for p in ranked]
    lines.append("")
    lines.append(f"Ø gleich gewichtet: {pct_fig(statistics.mean(p.pct for p in picks))}"
                 + "".join(f" · {n}: {pct_fig(v[0])}" for n, v in idx.items()))
    lines += ["", "Wir zeigen Gewinner UND Verlierer — eine Analyse ist eine Momentaufnahme, "
              "keine Garantie. Vergangene Entwicklung ist kein verlässlicher Indikator für die Zukunft.",
              "", f"Folge {config.BRAND_HANDLE} für den nächsten Monats-Check 📈", "",
              "⚠️ Keine Anlageberatung — nur Bildung & Unterhaltung. Kein Kauf-/Verkaufsaufruf.",
              "#aktien #börse #watchlist #investieren #aktienanalyse #charttechnik "
              "#fundamentalanalyse #dax #sp500 #finanzwissen"]
    return "\n".join(lines)


def _queue_check() -> None:
    """build-recipes.md: vor jedem Bau die Reel-Queue lesen (Duplikate/Themenmüdigkeit)."""
    with session_scope() as s:
        from sqlalchemy import select
        rows = s.execute(select(ReelRow).order_by(ReelRow.id.desc()).limit(6)).scalars().all()
        print("\nLetzte Reels:")
        for r in rows:
            try:
                title = json.loads(r.script_json or "{}").get("title", "")
            except ValueError:
                title = ""
            print(f"  #{r.id:<4} {r.status:<15} {r.created_at[:16]}  {title[:60]}")


async def _main() -> None:
    if DEMO:
        picks, idx = demo_data()
        print("DEMO-Daten (erfunden) — nur Layout-Test, kein TTS, keine DB.")
    else:
        lo, hi = _window()
        picks = attach_prices(load_picks(lo, hi))
        print(f"Karten {lo} … {hi}: {len(picks)} Aktien mit Kursen")
        if len(picks) < 3:
            raise SystemExit("Zu wenige Aktien für ein Rückblick-Reel — FROM/TO weiter fassen.")
        first = min(p.card_date for p in picks)
        idx = {}
        for name, sym in (("DAX", "^GDAXI"), ("S&P 500", "^GSPC")):
            r = index_perf(sym, first)
            if r:
                idx[name] = r

    for p in sorted(picks, key=lambda p: p.pct, reverse=True):
        print(f"  {p.ticker:<9} {p.card_date}  {p.entry:>10.2f} → {p.now:>10.2f} {p.currency}  {pct_fig(p.pct)}")
    for n, (v, d) in idx.items():
        print(f"  {n:<9} bis {d}: {pct_fig(v)}")

    spoken, display = _names(picks)
    texts, overlay_lines = build_texts(picks, idx, spoken)
    frames = [frame_ranking(picks), frame_top(picks), frame_flop(picks), frame_score(picks, idx)]
    overlay = hook_overlay(overlay_lines)
    for f in frames:
        ink = _lowest_ink(f)
        print(f"  Frame {Path(f).name}: letzte Zeile y={ink} {'OK' if ink <= 1250 else '⛔ ÜBER SAFE-ZONE'}")
    print("\nVoiceover:")
    for i, t in enumerate(texts):
        print(f"  [{i}] {t}")
    print(f"\nAnzeige-Map: {display}")
    caption = _caption(picks, idx)
    print("\nCaption:\n" + caption)

    if DEMO or DRY_RUN:
        if not DEMO:
            _queue_check()
        print(f"\nFrames + Overlay liegen in {config.OUTPUT_DIR} — DRY_RUN, kein TTS/Render.")
        return

    opener, cta = _ensure_clip(_OPENER_ID), _ensure_clip(_CTA_ID)
    broll_paths = [opener, *frames, cta]
    stand = max(p.now_date for p in picks)
    title = f"Watchlist-Check: Was wurde aus unseren Aktien? (Stand {_dmy(stand)})"

    with session_scope() as s:
        reel = ReelRow(trend_id=0,
                       script_json=json.dumps({"topic": "watchlist performance review", "title": title,
                                               "texts": texts,
                                               "picks": [{"ticker": p.ticker, "card_date": str(p.card_date),
                                                          "entry": p.entry, "now": p.now,
                                                          "pct": round(p.pct, 2)} for p in picks]},
                                              ensure_ascii=False),
                       caption=caption, status="draft")
        s.add(reel); s.flush(); rid = reel.id

    stamp = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
    base = Path(config.OUTPUT_DIR) / f"reel_{rid}_{stamp}"
    from src.tts.base import get_tts
    spoken_script = ReelScript(hook=texts[0], segments=[ScriptSegment(t, "") for t in texts],
                               caption=caption, hashtags=[], title=title)
    tts = get_tts().synthesize(spoken_script.full_text, base.with_suffix(".mp3"))
    tts = apply_display_map(tts, display)
    shown = _display_texts(texts, display)
    script = ReelScript(hook=shown[0], segments=[ScriptSegment(t, "") for t in shown],
                        caption=caption, hashtags=[], title=title)
    video = render_reel(script, tts, broll_paths, base.with_suffix(".mp4"), pick_music())

    # Hook-Overlay auf den Opener brennen (render_reel bindet nur die B-Roll ein)
    hook_end = segment_times(script, tts)[0][1]
    hooked = base.parent / f"{base.name}_hook.mp4"
    res = subprocess.run([config.FFMPEG_BIN, "-y", "-hide_banner", "-loglevel", "error",
                          "-i", str(video), "-i", overlay, "-filter_complex",
                          f"[0:v][1:v]overlay=0:0:enable='between(t,0.3,{hook_end:.2f})'[v]",
                          "-map", "[v]", "-map", "0:a", "-c:v", "libx264", "-preset", "medium",
                          "-crf", "20", "-pix_fmt", "yuv420p", "-c:a", "copy",
                          "-movflags", "+faststart", str(hooked)], capture_output=True, text=True)
    if res.returncode == 0:
        video = hooked
    else:
        print(f"⚠️ Hook-Overlay fehlgeschlagen, Fassung ohne Overlay: {res.stderr[-500:]}")

    with session_scope() as s:
        r = s.get(ReelRow, rid)
        r.audio_path = tts.audio_path
        r.video_path = str(video)
        r.status = "pending_review"
    print(f"Performance-Reel #{rid} fertig: {video}")
    print(f"Prüfen: for t in 2 {int(hook_end) + 3} 20 30 40; do ffmpeg -y -ss $t -i {video} "
          f"-frames:v 1 /tmp/perf_$t.jpg; done")

    if os.getenv("SEND_REVIEW") == "1":
        from src.review.telegram_bot import review_configured, send_for_review
        if review_configured():
            await send_for_review(rid, str(video), caption)
            print("An Telegram-Review gesendet.")


if __name__ == "__main__":
    asyncio.run(_main())
