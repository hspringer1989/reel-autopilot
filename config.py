"""Central configuration, loaded from .env (same pattern as trading-bot)."""
import os
from pathlib import Path

from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent
load_dotenv(BASE_DIR / ".env")


def _get(name: str, default: str = "") -> str:
    return os.getenv(name, default).strip()


def _get_list(name: str, default: str = "") -> list[str]:
    raw = _get(name, default)
    return [x.strip() for x in raw.split(",") if x.strip()]


# ── Channel profile ───────────────────────────────────────────────────────
# One process = one channel. CHANNEL selects channels/<name>/profile.py, which holds
# everything channel-specific (prompts, palette, disclaimers, wordmark, topic seeds,
# module defaults). Engine code reads these via config.PROFILE.
CHANNEL = _get("CHANNEL", "rendite")
CHANNEL_DIR = BASE_DIR / "channels" / CHANNEL
import importlib  # noqa: E402

PROFILE = importlib.import_module(f"channels.{CHANNEL}.profile")

# Finance-only modules (stocks story pipeline, dividend posts): profile default,
# overridable per instance via .env.
ENABLE_STOCKS = _get("ENABLE_STOCKS", str(PROFILE.ENABLE_STOCKS)).lower() == "true"
ENABLE_DIVIDEND = _get("ENABLE_DIVIDEND", str(PROFILE.ENABLE_DIVIDEND)).lower() == "true"
# "Link in Bio" archive website + its weekly hint story. Off unless the profile opts
# in (getattr: a channel that never wants a site needs no SITE_* keys at all).
ENABLE_SITE = _get("ENABLE_SITE", str(getattr(PROFILE, "ENABLE_SITE", False))).lower() == "true"
ENABLE_BIO_HINT = _get(
    "ENABLE_BIO_HINT", str(getattr(PROFILE, "ENABLE_BIO_HINT", False))).lower() == "true"


# ── Claude ────────────────────────────────────────────────────────────────
ANTHROPIC_API_KEY = _get("ANTHROPIC_API_KEY")
CLAUDE_MODEL = _get("CLAUDE_MODEL", "claude-sonnet-4-6")
CLAUDE_MODEL_FAST = _get("CLAUDE_MODEL_FAST", "claude-haiku-4-5-20251001")
CLAUDE_DAILY_BUDGET_EUR = float(_get("CLAUDE_DAILY_BUDGET_EUR", "2.0"))
LLM_PROVIDER = _get("LLM_PROVIDER", "claude")  # claude | fake

# ── TTS ───────────────────────────────────────────────────────────────────
TTS_PROVIDER = _get("TTS_PROVIDER", "fake")  # elevenlabs | fake
ELEVENLABS_API_KEY = _get("ELEVENLABS_API_KEY")
ELEVENLABS_VOICE_ID = _get("ELEVENLABS_VOICE_ID")
ELEVENLABS_MODEL = _get("ELEVENLABS_MODEL", "eleven_multilingual_v2")
# Voice expressiveness: lower stability = livelier (less monotone/robotic); style adds emphasis.
ELEVENLABS_STABILITY = float(_get("ELEVENLABS_STABILITY", "0.42"))
ELEVENLABS_SIMILARITY = float(_get("ELEVENLABS_SIMILARITY", "0.8"))
ELEVENLABS_STYLE = float(_get("ELEVENLABS_STYLE", "0.35"))
ELEVENLABS_SPEED = float(_get("ELEVENLABS_SPEED", "1.0"))  # 0.7–1.2; >1 = faster, more fluent
TTS_DAILY_BUDGET_CHARS = int(_get("TTS_DAILY_BUDGET_CHARS", "15000"))

# ── Trend collectors ──────────────────────────────────────────────────────
REDDIT_CLIENT_ID = _get("REDDIT_CLIENT_ID")
REDDIT_CLIENT_SECRET = _get("REDDIT_CLIENT_SECRET")
REDDIT_USER_AGENT = _get("REDDIT_USER_AGENT", "reel-autopilot/0.1")
# Welche Quellen ein Kanal anzapft, ist Kanal-Identität und steht im Profil
# (PROFILE.SOURCES); die .env bleibt die Instanz-Schraube und übersteuert.
# Vorher standen hier feste Finanz-Defaults — ein Nicht-Finanz-Kanal, der die
# .env-Zeilen vergaß, sammelte dadurch stillschweigend Wirtschaftsnachrichten.
_SOURCES = PROFILE.SOURCES
REDDIT_SUBREDDITS = _get_list("REDDIT_SUBREDDITS", ",".join(_SOURCES.get("reddit", [])))
RSS_FEEDS = _get_list("RSS_FEEDS", ",".join(_SOURCES.get("rss", [])))
# Themenlose Tages-Charts: pro Kanal an-/abschaltbar.
GOOGLE_TRENDS_ENABLED = _get(
    "GOOGLE_TRENDS_ENABLED", str(bool(_SOURCES.get("google_trends", False)))
).lower() == "true"
GOOGLE_TRENDS_GEO = _get("GOOGLE_TRENDS_GEO", "DE")

# Gewichtung der Bewertungs-Kriterien (viral, fit, monetization) aus dem Profil,
# per .env als "0.5,0.4,0.1" übersteuerbar.
SCORER_WEIGHTS = tuple(
    float(x) for x in _get_list(
        "SCORER_WEIGHTS", ",".join(str(w) for w in PROFILE.SCORER_WEIGHTS)
    )
)

# ── B-roll footage ────────────────────────────────────────────────────────
PEXELS_API_KEY = _get("PEXELS_API_KEY")

# ── Rendering ─────────────────────────────────────────────────────────────
FFMPEG_BIN = _get("FFMPEG_BIN", "ffmpeg")
REEL_WIDTH = 1080
REEL_HEIGHT = 1920
REEL_TARGET_SECONDS = int(_get("REEL_TARGET_SECONDS", "45"))
# Abendliche Reel-Automatik: Rückschau auf das letzte Reel, dann ein neues Reel für den
# Folgetag in die Telegram-Freigabe. Veröffentlicht wird es am nächsten POSTING_SLOT.
# Leer = aus (dann füllt nur die alte, bedarfsgesteuerte Nachgenerierung die Queue).
REEL_AUTOGEN_TIME = _get("REEL_AUTOGEN_TIME", "")
# Wie beim Story-Build: Wenn der Prozess in genau dieser Minute nicht tickt (Neustart,
# langer Tick), bis zu diesem Cutoff nachholen statt den Tag auszulassen.
REEL_AUTOGEN_CATCHUP_UNTIL = _get("REEL_AUTOGEN_CATCHUP_UNTIL", "23:00")
# Ein Tages-Reel darf nur aus frischen Trends entstehen. Ohne diese Grenze zieht die
# Auswahl den bestbewerteten offenen Trend überhaupt, und der kann Tage alt sein.
REEL_AUTOGEN_MAX_TREND_AGE_H = int(_get("REEL_AUTOGEN_MAX_TREND_AGE_H", "36"))
MUSIC_DIR = BASE_DIR / "assets" / "music"
MUSIC_VOLUME_DB = float(_get("MUSIC_VOLUME_DB", "-18"))

# ── Review via Telegram ───────────────────────────────────────────────────
TELEGRAM_BOT_TOKEN = _get("TELEGRAM_BOT_TOKEN")
TELEGRAM_CHAT_ID = _get("TELEGRAM_CHAT_ID")

# ── Instagram publishing (Phase 2) ────────────────────────────────────────
IG_ACCESS_TOKEN = _get("IG_ACCESS_TOKEN")
IG_USER_ID = _get("IG_USER_ID")
FB_APP_ID = _get("FB_APP_ID")
FB_APP_SECRET = _get("FB_APP_SECRET")
GRAPH_API_VERSION = _get("GRAPH_API_VERSION", "v23.0")
# "Instagram API with Instagram Login" (creator account, no Facebook page):
#   https://graph.instagram.com — the default and recommended path.
# Classic Facebook-Login variant: https://graph.facebook.com
GRAPH_BASE_URL = _get("GRAPH_BASE_URL", "https://graph.instagram.com").rstrip("/")
PUBLIC_MEDIA_BASE_URL = _get("PUBLIC_MEDIA_BASE_URL").rstrip("/")
PUBLIC_MEDIA_DIR = _get("PUBLIC_MEDIA_DIR")
POSTING_SLOTS = _get_list("POSTING_SLOTS", "08:00,12:30,18:00")
TIMEZONE = _get("TIMEZONE", "Europe/Berlin")

# ── Nachzügler-Veröffentlichung (instant_publish.py) ──────────────────────
# Der Dienst prüft die POSTING_SLOTS minutengenau: kommt die Telegram-Freigabe auch nur
# eine Minute nach dem Slot, bleibt das Reel den ganzen Tag liegen. Ein separater Dienst
# (reel-instant-publish.service) schließt genau diese Lücke — er postet ein freigegebenes
# Reel sofort, aber NUR wenn der erste Slot des Tages bereits vorbei ist und heute noch
# kein Reel rausging. Freigaben VOR dem Slot laufen unverändert über den normalen Slot.
# Default aus: ein Kanal, der das nicht will, ändert damit sein Verhalten nicht.
INSTANT_PUBLISH = _get("INSTANT_PUBLISH", "false").lower() == "true"
# Karenz nach dem Slot, bevor der Nachzügler übernimmt. Instagram darf für die
# Videoverarbeitung bis zu ~10 Minuten brauchen (publish_reel pollt 60× à 10 s) und der
# Hauptdienst setzt den Status erst danach — vorher dürfen beide sich nicht begegnen.
# Zweite, genauere Sperre: instant_publish._upload_in_flight().
INSTANT_PUBLISH_GRACE_MIN = int(_get("INSTANT_PUBLISH_GRACE_MIN", "12"))
# Ende des Nachhol-Fensters (lokale TIMEZONE). Danach wartet die Freigabe auf den
# nächsten regulären Slot — ein abends freigegebenes Reel geht also nicht nachts raus.
INSTANT_PUBLISH_UNTIL = _get("INSTANT_PUBLISH_UNTIL", "20:00")
INSTANT_PUBLISH_POLL_S = int(_get("INSTANT_PUBLISH_POLL_S", "20"))

# ── Community (DM-/Kommentar-Automatisierung + Engagement-Digest) ──────────
# Kill-Switch (Default aus). SHADOW klassifiziert + meldet nur, postet nie (Phase 1).
COMMUNITY_ENABLED = _get("COMMUNITY_ENABLED", "false").lower() == "true"
COMMUNITY_SHADOW_MODE = _get("COMMUNITY_SHADOW_MODE", "true").lower() == "true"
COMMUNITY_POLL_MINUTES = int(_get("COMMUNITY_POLL_MINUTES", "3"))
# Obergrenze ausgehender Auto-Antworten (Kommentare + DMs zusammen) pro Stunde.
COMMUNITY_MAX_REPLIES_PER_HOUR = int(_get("COMMUNITY_MAX_REPLIES_PER_HOUR", "10"))
# Nur Kommentare auf Medien pollen, die innerhalb dieses Fensters veröffentlicht wurden.
COMMUNITY_COMMENT_LOOKBACK_DAYS = int(_get("COMMUNITY_COMMENT_LOOKBACK_DAYS", "14"))
# DMs sind ein separates Gate (Phase 3), da sie eine eigene Berechtigung brauchen.
COMMUNITY_DM_ENABLED = _get("COMMUNITY_DM_ENABLED", "false").lower() == "true"
# Instagram erlaubt Antworten nur im 24h-Fenster nach der letzten Nutzernachricht.
COMMUNITY_DM_WINDOW_HOURS = int(_get("COMMUNITY_DM_WINDOW_HOURS", "24"))
# Ab dieser Klassifikator-Konfidenz gilt eine Antwort als sicher genug für Auto-Versand.
COMMUNITY_MIN_CONFIDENCE = float(_get("COMMUNITY_MIN_CONFIDENCE", "0.75"))
# Engagement-Digest (Phase 4): tägliche Telegram-Liste relevanter fremder Posts/Profile.
COMMUNITY_DIGEST_ENABLED = _get("COMMUNITY_DIGEST_ENABLED", "false").lower() == "true"
COMMUNITY_DIGEST_SLOT = _get("COMMUNITY_DIGEST_SLOT", "08:30")
# ≤4/Tag aus dieser Liste rotieren (IG-Limit: 30 unique Hashtags / 7 Tage).
COMMUNITY_DIGEST_HASHTAGS = _get_list(
    "COMMUNITY_DIGEST_HASHTAGS", "finanzen,aktien,börse,investieren,etf"
)
COMMUNITY_DIGEST_HASHTAGS_PER_DAY = int(_get("COMMUNITY_DIGEST_HASHTAGS_PER_DAY", "4"))
# Handles inhaltsverwandter Profile, die als manuelle Check-Links im Digest erscheinen.
COMMUNITY_DIGEST_PROFILES = _get_list("COMMUNITY_DIGEST_PROFILES", "")

# ── Branding ──────────────────────────────────────────────────────────────
# Display name + IG handle of the actually connected account (@rendite.radar.official,
# verified via `main.py verify-ig`). Keep these aligned with the real account.
BRAND_NAME = _get("BRAND_NAME", "Renditeradar")
BRAND_HANDLE = _get("BRAND_HANDLE", "@rendite.radar.official")
# Round profile avatar baked into photo covers (top-left, like the IG profile picture)
BRAND_AVATAR = _get("BRAND_AVATAR", str(CHANNEL_DIR / "assets" / "templates" / "Rendite Radar Profilbild-selection.png"))

# ── Stocks / daily story pipeline ─────────────────────────────────────────
# yfinance | fake  (fake = offline testing without network)
STOCK_DATA_PROVIDER = _get("STOCK_DATA_PROVIDER", "yfinance")
# Ticker universe scanned for both the earnings card and the watchlist candidates.
# Mix US + EU (EU tickers carry an exchange suffix, e.g. SAP.DE).
STOCK_UNIVERSE = _get_list(
    "STOCK_UNIVERSE",
    # ⚠️ KAPAZITAETSREGEL: das Universum muss STOCK_CANDIDATES_COUNT x
    # STOCK_REPEAT_COOLDOWN_DAYS Ticker tragen, sonst laeuft der Cooldown leer und der
    # Notbetrieb in select_candidates() wiederholt Ticker. Bei 4/Tag und 30 Tagen sind
    # das 120 — plus Reserve fuer Doppel-Builds und Ticker ohne verwertbare Daten.
    # Faustregel: mindestens das Doppelte des Bedarfs.
    # Vorfall 18.-20.08.2026: 142 Ticker, 120 Bedarf, nur 22 Reserve. Drei Doppel-Builds
    # Ende Juli haben die Reserve aufgebraucht, danach stand LYFT drei Tage in Folge in
    # den Storys. Der Kanal Renditeradar faehrt seitdem 279 Ticker per .env.
    # US:
    "AAPL,MSFT,NVDA,AMZN,GOOGL,META,TSLA,BRK-B,JPM,V,MA,JNJ,WMT,PG,HD,XOM,CVX,"
    "KO,PEP,ABBV,MRK,PFE,LLY,BAC,WFC,GS,MS,C,AXP,DIS,NFLX,ADBE,CRM,ORCL,CSCO,"
    "INTC,AMD,QCOM,TXN,AVGO,IBM,GE,CAT,BA,HON,UNH,CVS,T,VZ,CMCSA,NKE,MCD,SBUX,"
    "COST,TGT,"
    # EU (yfinance exchange suffixes):
    "SAP.DE,SIE.DE,ALV.DE,DTE.DE,AIR.DE,BAS.DE,BAYN.DE,BMW.DE,MBG.DE,VOW3.DE,"
    "DBK.DE,IFX.DE,ADS.DE,MUV2.DE,RWE.DE,ASML.AS,HEIA.AS,PRX.AS,MC.PA,OR.PA,"
    "RMS.PA,AI.PA,SU.PA,TTE.PA,SAN.PA,BNP.PA,NESN.SW,NOVN.SW,ROG.SW,UBSG.SW,"
    "ISP.MI,ENI.MI,ENEL.MI,SHEL.L,AZN.L,HSBA.L,ULVR.L,BP.L",
)
STOCK_CANDIDATES_COUNT = int(_get("STOCK_CANDIDATES_COUNT", "4"))
# A ticker analysed as a candidate is not picked again for this many days.
# Nur wirksam, solange das Universum gross genug ist — siehe Kapazitaetsregel oben.
STOCK_REPEAT_COOLDOWN_DAYS = int(_get("STOCK_REPEAT_COOLDOWN_DAYS", "30"))
# Daily news-driven "Trend-Aktie" story (one stock most in the news, same cooldown pool).
STOCK_TREND_ENABLED = _get("STOCK_TREND_ENABLED", "true").lower() == "true"

# Curated monthly-dividend payers for the "Regelmäßige Dividende" feed post.
DIVIDEND_MONTHLY_TICKERS = _get_list(
    "DIVIDEND_MONTHLY_TICKERS",
    "O,MAIN,STAG,ADC,LTC,EPR,GOOD,GAIN,PECO,WSR,AGNC,APLE,PSEC,GWRS",
)
# Curated US Dividend Aristocrats (25+ consecutive years of dividend increases).
DIVIDEND_ARISTOCRAT_TICKERS = _get_list(
    "DIVIDEND_ARISTOCRAT_TICKERS",
    "PG,KO,JNJ,MMM,CL,PEP,MCD,WMT,LOW,TGT,CAT,ADP,MDT,EMR",
)
# Blended factor weights (no sentiment): tech + fund should sum to 1.0.
STOCK_W_TECH = float(_get("STOCK_W_TECH", "0.5"))
STOCK_W_FUND = float(_get("STOCK_W_FUND", "0.5"))
# Chart-derived risk marks (ATR multiples), same convention as the trading-bot.
STOCK_ATR_STOP_MULT = float(_get("STOCK_ATR_STOP_MULT", "2.0"))
STOCK_ATR_TP_MULT = float(_get("STOCK_ATR_TP_MULT", "4.0"))
# When to build the daily earnings + watchlist stories (local TIMEZONE).
STOCK_STORY_SLOT = _get("STOCK_STORY_SLOT", "09:00")
# Generic morning build tick (feed posts, milestone check) — decoupled from the
# stocks slot so channels with ENABLE_STOCKS=false still get their daily build.
DAILY_BUILD_SLOT = _get("DAILY_BUILD_SLOT", STOCK_STORY_SLOT)

# ── Feed posts (educational carousels, 2×/week) ────────────────────────────
# Posting slots as "<WEEKDAY> HH:MM" (MON..SUN, local TIMEZONE).
FEED_POST_SLOTS = _get_list("FEED_POST_SLOTS", "TUE 17:00,THU 17:00")
FEED_TEMPLATE_TITLE = CHANNEL_DIR / "assets" / "templates" / "feed_bg_title.png"
FEED_TEMPLATE_CONTENT = CHANNEL_DIR / "assets" / "templates" / "feed_bg_content.png"

# ── Weekly editorial workflow ──────────────────────────────────────────────
# Once a week we plan + create the coming week's posts together (Redaktionssitzung);
# they publish at one fixed daily slot across Mon–Sun.
FEED_EDITORIAL_DAY = _get("FEED_EDITORIAL_DAY", "SUN")     # MON..SUN
FEED_EDITORIAL_TIME = _get("FEED_EDITORIAL_TIME", "11:00")  # when the reminder+proposal is sent
FEED_DAILY_POST_TIME = _get("FEED_DAILY_POST_TIME", "17:00")  # daily posting slot
FEED_WEEKLY_POSTS = int(_get("FEED_WEEKLY_POSTS", "7"))       # posts per week (Mon–Sun = 7)
# Auto-post a "New Post" announcement story whenever a feed carousel is published.
FEED_ANNOUNCE_STORY = _get("FEED_ANNOUNCE_STORY", "true").lower() == "true"
# Story POSTING slots (local TIMEZONE). Earnings + watchlist-overview go out in the
# morning; candidate cards are spread over the day at their market's trading hours
# (US cash session ≈ 15:30–22:00 Berlin, EU ≈ 09:00–17:30 Berlin). One story per slot.
STORY_POST_EARNINGS_SLOT = _get("STORY_POST_EARNINGS_SLOT", "09:30")
STORY_SLOTS_EU = _get_list("STORY_SLOTS_EU", "10:30,13:00,15:00")
STORY_SLOTS_US = _get_list("STORY_SLOTS_US", "16:00,18:30,20:30")

# ── Follower milestones ────────────────────────────────────────────────────
# When the account crosses one of these follower marks, a milestone thank-you
# story (design: channels/<CHANNEL>/assets/templates/story-meilenstein.png) goes to Telegram review
# and is posted immediately after approval (src/milestones.py). Checked daily.
FOLLOWER_MILESTONES = sorted(int(x) for x in _get_list(
    "FOLLOWER_MILESTONES", "100,200,500,1000,2500,5000,10000,25000,50000,100000"))

# ── Pipeline ──────────────────────────────────────────────────────────────
MIN_TREND_SCORE = float(_get("MIN_TREND_SCORE", "0.65"))
DATA_DIR = BASE_DIR / "data"
OUTPUT_DIR = DATA_DIR / "reels"
STORY_DIR = DATA_DIR / "stories"
FEED_DIR = DATA_DIR / "feed"
BROLL_CACHE_DIR = DATA_DIR / "broll"
SITE_DIR = DATA_DIR / "site"          # static 'Link in Bio' website (renditeradar.eu)
DB_PATH = DATA_DIR / "reel_autopilot.db"

for _d in (DATA_DIR, OUTPUT_DIR, STORY_DIR, FEED_DIR, BROLL_CACHE_DIR, SITE_DIR):
    _d.mkdir(parents=True, exist_ok=True)
