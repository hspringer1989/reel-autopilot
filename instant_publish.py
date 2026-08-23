"""Nachzügler-Veröffentlichung für freigegebene Reels (eigener Dienst).

Der Hauptdienst prüft die POSTING_SLOTS minutengenau (`now.strftime("%H:%M") in
POSTING_SLOTS`) und merkt sich pro Tag in `done_slots`, dass der Slot erledigt ist —
auch dann, wenn zu diesem Zeitpunkt gar kein freigegebenes Reel in der Queue lag.
Kommt die Telegram-Freigabe also eine Minute nach dem Slot, bleibt das Reel den
ganzen Tag liegen und muss von Hand nachgeschoben werden (zuletzt Reel #114 am
23.08.2026, freigegeben um 09:10 bei Slot 09:00).

Dieser Dienst schließt genau diese Lücke, ohne den Rhythmus zu verändern:

    Freigabe VOR dem Slot      → der Hauptdienst postet zur Slot-Zeit wie bisher.
    Freigabe NACH dem Slot     → hier, sofort, aber nur innerhalb des Nachhol-Fensters.
    Zweites Reel am selben Tag → wartet auf morgen.

Das Fenster beginnt INSTANT_PUBLISH_GRACE_MIN nach dem ersten Slot des Tages — solange
kann der Upload des Hauptdienstes noch laufen (er setzt den Status erst nach dem Upload
auf "published"). Es endet um INSTANT_PUBLISH_UNTIL, damit eine späte Abend-Freigabe
nicht nachts rausgeht, sondern den nächsten regulären Slot nimmt.

Gegen doppeltes Posten greifen drei Sperren:
  1. das Karenz-Fenster (kein Überlappen mit dem laufenden Slot-Upload),
  2. `_posted_today()` — heute schon ein Reel veröffentlicht? Dann Ruhe,
  3. der Claim `approved` → `publishing` in derselben DB-Session, bevor der Upload
     startet. `publish_next_approved()` des Hauptdienstes sucht nur nach "approved"
     und findet das Reel damit nicht mehr.

Bei mehreren POSTING_SLOTS heilt der Dienst nur den ERSTEN Slot des Tages; danach
greift Sperre 2. Konfiguriert wird alles über die .env (Default: aus).
"""
from __future__ import annotations

import asyncio
import sys
from datetime import datetime, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

sys.path.insert(0, str(Path(__file__).resolve().parent))

from loguru import logger  # noqa: E402
from sqlalchemy import select  # noqa: E402

import config  # noqa: E402
from src.storage.database import ReelRow, init_db, session_scope  # noqa: E402


def _to_minutes(hhmm: str) -> int:
    hours, minutes = hhmm.split(":")
    return int(hours) * 60 + int(minutes)


def _fmt_minutes(total: int) -> str:
    return f"{total // 60:02d}:{total % 60:02d}"


def _start_hhmm(slots: list[str] | None = None, grace: int | None = None) -> str | None:
    """Ab wann der Nachzügler übernimmt: erster Slot des Tages + Karenz.

    None, wenn keine Slots konfiguriert sind — dann gibt es auch nichts nachzuholen.
    """
    slots = config.POSTING_SLOTS if slots is None else slots
    if not slots:
        return None
    grace = config.INSTANT_PUBLISH_GRACE_MIN if grace is None else grace
    return _fmt_minutes(min(_to_minutes(s) for s in slots) + grace)


def _window_open(now_hhmm: str, start: str, until: str) -> bool:
    """Liegt `now_hhmm` im Nachhol-Fenster [start, until)?"""
    return _to_minutes(start) <= _to_minutes(now_hhmm) < _to_minutes(until)


def _local_day(iso_ts: str) -> str:
    """Lokaler Kalendertag eines gespeicherten Zeitstempels (die DB hält UTC-ISO)."""
    stamp = datetime.fromisoformat(iso_ts)
    if stamp.tzinfo is None:
        stamp = stamp.replace(tzinfo=timezone.utc)
    return stamp.astimezone(ZoneInfo(config.TIMEZONE)).strftime("%Y-%m-%d")


def _posted_today(day: str) -> bool:
    """Ging heute (lokal) schon ein Reel raus — egal ob per Slot oder von Hand?"""
    with session_scope() as session:
        stamps = session.execute(
            select(ReelRow.published_at).where(
                ReelRow.status == "published", ReelRow.published_at != ""
            )
        ).scalars().all()
    return any(_local_day(s) == day for s in stamps if s)


def _claim_oldest_approved() -> tuple[int, str, str] | None:
    """Ältestes freigegebenes Reel auf "publishing" setzen und zurückgeben.

    Der Statuswechsel passiert in derselben Session wie die Auswahl, damit der
    Hauptdienst das Reel nicht parallel greifen kann.
    """
    with session_scope() as session:
        reel = session.execute(
            select(ReelRow).where(ReelRow.status == "approved").order_by(ReelRow.id)
        ).scalars().first()
        if reel is None:
            return None
        reel.status = "publishing"
        return reel.id, reel.video_path, reel.caption


async def _publish(reel_id: int, video: str, caption: str) -> None:
    from src.pipeline import announce_new_reel
    from src.publish.instagram import publish_reel
    from src.review.telegram_bot import review_configured, send_text

    logger.info(f"Nachzügler: poste Reel #{reel_id}")
    try:
        media_id = await publish_reel(video, caption)
    except Exception as exc:  # noqa: BLE001
        logger.error(f"Publish von Reel #{reel_id} fehlgeschlagen: {exc}")
        with session_scope() as session:
            row = session.get(ReelRow, reel_id)
            # Zurück in die Queue statt "failed": der nächste reguläre Slot soll es
            # erneut versuchen dürfen.
            row.status = "approved"
            row.error = str(exc)[:2000]
        if review_configured():
            await send_text(f"⚠️ Reel #{reel_id} konnte nicht gepostet werden: {exc}")
        return

    with session_scope() as session:
        row = session.get(ReelRow, reel_id)
        row.status = "published"
        row.ig_media_id = media_id
        row.published_at = datetime.now(timezone.utc).isoformat()
        row.error = ""

    # Erst nach bestätigter Medien-ID ankündigen (keine Geister-Stories).
    await announce_new_reel(reel_id)
    if review_configured():
        await send_text(f"📤 Reel #{reel_id} wurde gepostet (nachgeholt, Slot war vorbei).")
    logger.info(f"Reel #{reel_id} gepostet, IG media id {media_id}")


async def _warn_stuck() -> None:
    """Reste eines abgestürzten Laufs melden — aber NICHT automatisch freigeben.

    Ein Reel auf "publishing" kann bereits hochgeladen worden sein (Absturz zwischen
    Upload und DB-Update). Automatisch auf "approved" zurückzusetzen hieße, einen
    möglichen Doppelpost zu riskieren; das entscheidet der User.
    """
    from src.review.telegram_bot import review_configured, send_text

    with session_scope() as session:
        ids = session.execute(
            select(ReelRow.id).where(ReelRow.status == "publishing")
        ).scalars().all()
    if not ids:
        return
    liste = ", ".join(f"#{i}" for i in ids)
    logger.warning(f"Reels hängen auf 'publishing': {liste}")
    if review_configured():
        await send_text(
            f"⚠️ Reel {liste} hängt auf Status 'publishing' — ein Publish-Lauf wurde "
            f"unterbrochen. Bitte auf Instagram prüfen: ist es NICHT online, sag "
            f"Bescheid, dann setze ich es auf 'approved' zurück."
        )


async def _tick() -> None:
    from src.publish.instagram import publishing_configured

    if not publishing_configured():
        return
    start = _start_hhmm()
    if start is None:
        return
    now = datetime.now(ZoneInfo(config.TIMEZONE))
    if not _window_open(now.strftime("%H:%M"), start, config.INSTANT_PUBLISH_UNTIL):
        return
    if _posted_today(now.strftime("%Y-%m-%d")):
        return
    claim = _claim_oldest_approved()
    if claim is None:
        return
    await _publish(*claim)


async def _main() -> None:
    init_db()
    if not config.INSTANT_PUBLISH:
        logger.info("INSTANT_PUBLISH=false — Nachzügler-Dienst bleibt untätig")
        return
    start = _start_hhmm()
    logger.info(
        f"Nachzügler-Dienst aktiv: Fenster {start}–{config.INSTANT_PUBLISH_UNTIL} "
        f"({config.TIMEZONE}), Slots {config.POSTING_SLOTS}, "
        f"Poll {config.INSTANT_PUBLISH_POLL_S}s"
    )
    await _warn_stuck()
    while True:
        try:
            await _tick()
        except Exception as exc:  # noqa: BLE001
            logger.exception(f"Nachzügler-Tick fehlgeschlagen: {exc}")
        await asyncio.sleep(config.INSTANT_PUBLISH_POLL_S)


if __name__ == "__main__":
    asyncio.run(_main())
