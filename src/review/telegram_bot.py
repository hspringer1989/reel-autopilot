"""Review queue via Telegram: every rendered reel is sent with inline buttons.
Approval decisions update the reel status; the scheduler only publishes
status='approved'. (Same notification channel pattern as trading-bot.)

Two-stage editorial flow: a week PLAN (`plan:` callbacks) is approved first, which
generates the posts; every generated post then gets its own review (`feed:` callbacks).
Both can be adjusted by REPLYING to their Telegram message with a free-text wish."""
import asyncio
import subprocess
import tempfile
from pathlib import Path

from loguru import logger
from sqlalchemy import select
from telegram import Bot, InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.error import TelegramError
from telegram.ext import (
    Application,
    CallbackQueryHandler,
    ContextTypes,
    MessageHandler,
    filters,
)

import config
from src.storage.database import FeedPostRow, ReelRow, StoryRow, TrendRow, session_scope

_DECISIONS = {
    "approve": ("approved", "✅ Freigegeben — wird zum nächsten Slot gepostet"),
    "reject": ("rejected", "❌ Verworfen"),
    "regen": ("regenerate", "🔄 Wird neu generiert"),
}

_STORY_DECISIONS = {
    "approve": ("approved", "✅ Freigegeben — wird zur passenden Handelszeit gepostet"),
    "reject": ("rejected", "❌ Verworfen"),
}

_FEED_DECISIONS = {
    "approve": ("approved", "✅ Freigegeben — wird zum nächsten Feed-Slot gepostet"),
    "reject": ("rejected", "❌ Verworfen"),
}


def review_configured() -> bool:
    return bool(config.TELEGRAM_BOT_TOKEN and config.TELEGRAM_CHAT_ID)


def _keyboard(reel_id: int) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([[
        InlineKeyboardButton("✅ Posten", callback_data=f"approve:{reel_id}"),
        InlineKeyboardButton("🔄 Neu", callback_data=f"regen:{reel_id}"),
        InlineKeyboardButton("❌ Verwerfen", callback_data=f"reject:{reel_id}"),
    ]])


def _story_keyboard(story_id: int) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([[
        InlineKeyboardButton("✅ Posten", callback_data=f"story:approve:{story_id}"),
        InlineKeyboardButton("❌ Verwerfen", callback_data=f"story:reject:{story_id}"),
    ]])


def _provenance(reel_id: int) -> str:
    """Source link + fact-check block for a reel, assembled from the DB.

    Without the link a reviewer cannot check a claim without hunting for the article;
    the fact-check lines point at the segments the source does not cover. Returns ""
    when there is nothing to show."""
    with session_scope() as session:
        reel = session.get(ReelRow, reel_id)
        if reel is None:
            return ""
        trend = session.get(TrendRow, reel.trend_id) if reel.trend_id else None
        findings = reel.fact_check
        source = None
        if trend is not None:
            source = (trend.title, trend.url, trend.score_total,
                      trend.score_viral, trend.score_fit, trend.score_reasoning)

    lines: list[str] = []
    if source:
        title, url, total, viral, fit, reasoning = source
        lines.append("📄 Quelle")
        lines.append(title)
        if url:
            lines.append(url)
        if total:
            lines.append(f"Score {total:.2f}  (viral {viral:.2f} · fit {fit:.2f})")
        if reasoning:
            lines.append(f"„{reasoning[:200]}“")
    if findings:
        count = len(findings.splitlines())
        lines += ["", f"⚠️ Quellen-Abgleich: {count} Aussage(n) nicht durch die Quelle gedeckt"]
        lines += findings.splitlines()
        lines += ["", "Das ist ein Hinweis, kein Urteil — bitte im Artikel nachlesen."]
    return "\n".join(lines)


def _video_duration(path: str) -> int:
    """Sekunden des fertigen Reels. Ohne diesen Wert speichert Telegram `duration=0`:
    der Player kennt die Länge dann nicht, zeigt keine brauchbare Fortschrittsleiste
    und bricht gestreamte Videos vor dem Ende ab (Reel #120, 26.08.2026)."""
    try:
        probe = subprocess.run(
            ["ffprobe", "-v", "error", "-show_entries", "format=duration",
             "-of", "csv=p=0", path],
            capture_output=True, text=True, check=True)
        return int(round(float(probe.stdout.strip() or 0)))
    except Exception as exc:  # noqa: BLE001
        logger.warning(f"Videolänge nicht ermittelbar ({exc}) — sende ohne duration")
        return 0


def _video_thumbnail(path: str) -> str | None:
    """Standbild aus Sekunde 1 als Telegram-Vorschau (Telegram erzeugt für
    Bot-Uploads keine eigene). Max. 320px/200 kB laut Bot-API."""
    thumb = Path(tempfile.gettempdir()) / f"tg_thumb_{Path(path).stem}.jpg"
    try:
        subprocess.run(
            ["ffmpeg", "-hide_banner", "-v", "error", "-ss", "1", "-i", path,
             "-frames:v", "1", "-vf", "scale=320:-2", "-q:v", "5", str(thumb), "-y"],
            check=True)
        return str(thumb) if thumb.exists() else None
    except Exception as exc:  # noqa: BLE001
        logger.debug(f"Thumbnail für {path} fehlgeschlagen: {exc}")
        return None


async def send_for_review(reel_id: int, video_path: str, caption: str) -> None:
    """One-shot send (usable from the CLI without the polling loop running;
    the button callback is processed once `python main.py run` polls).

    The video carries caption + buttons; source and fact-check follow as a SEPARATE
    message: the video caption is capped at 1024 characters, and appending to it would
    truncate the very text the reviewer is meant to approve."""
    bot = Bot(token=config.TELEGRAM_BOT_TOKEN)
    text = f"🎬 Reel #{reel_id} wartet auf Freigabe\n\n{caption}"
    provenance = _provenance(reel_id)
    duration = _video_duration(video_path)
    thumb_path = _video_thumbnail(video_path)
    async with bot:
        with open(video_path, "rb") as video:
            thumb = open(thumb_path, "rb") if thumb_path else None
            try:
                await bot.send_video(
                    chat_id=config.TELEGRAM_CHAT_ID,
                    video=video,
                    caption=text[:1024],
                    reply_markup=_keyboard(reel_id),
                    width=config.REEL_WIDTH,
                    height=config.REEL_HEIGHT,
                    duration=duration or None,
                    thumbnail=thumb,
                    supports_streaming=True,
                    read_timeout=120,
                    write_timeout=300,
                )
            finally:
                if thumb:
                    thumb.close()
        if provenance:
            await bot.send_message(
                chat_id=config.TELEGRAM_CHAT_ID,
                text=provenance[:4096],
                disable_web_page_preview=True,
            )
    logger.info(f"Reel #{reel_id} zur Freigabe an Telegram gesendet")


async def send_photo_for_review(story_id: int, image_path: str, caption: str) -> None:
    """Send a rendered story card as a photo with ✅/❌ review buttons."""
    bot = Bot(token=config.TELEGRAM_BOT_TOKEN)
    text = f"🖼 Story #{story_id} wartet auf Freigabe\n\n{caption}"
    async with bot:
        with open(image_path, "rb") as photo:
            await bot.send_photo(
                chat_id=config.TELEGRAM_CHAT_ID,
                photo=photo,
                caption=text[:1024],
                reply_markup=_story_keyboard(story_id),
                read_timeout=120,
                write_timeout=300,
            )
    logger.info(f"Story #{story_id} zur Freigabe an Telegram gesendet")


def _feed_keyboard(post_id: int) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([[
        InlineKeyboardButton("✅ Posten", callback_data=f"feed:approve:{post_id}"),
        InlineKeyboardButton("✏️ Ändern", callback_data=f"feed:edit:{post_id}"),
        InlineKeyboardButton("❌ Verwerfen", callback_data=f"feed:reject:{post_id}"),
    ]])


async def send_feed_review_prompt(
    post_id: int, title: str, caption: str, scheduled_at: str = ""
) -> int | None:
    """After the slides, one text message with the caption and ✅/✏️/❌ buttons.
    Returns the Telegram message id (stored so a reply can drive the edit flow)."""
    bot = Bot(token=config.TELEGRAM_BOT_TOKEN)
    when = f"🕒 Geplant für {scheduled_at} Uhr\n" if scheduled_at else ""
    text = (
        f"📰 Feed-Beitrag #{post_id} wartet auf Freigabe\n{when}\n{title}\n\n{caption}\n\n"
        "↩️ Zum Anpassen auf diese Nachricht antworten (z. B. „kürzer, mehr Zahlen“)."
    )
    async with bot:
        msg = await bot.send_message(
            chat_id=config.TELEGRAM_CHAT_ID, text=text[:4096],
            reply_markup=_feed_keyboard(post_id),
        )
    logger.info(f"Feed-Post #{post_id} zur Freigabe an Telegram gesendet")
    return msg.message_id


# ── Editorial week plan (Redaktionssitzung) ────────────────────────────────
def _plan_keyboard(plan_id: int) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([[
        InlineKeyboardButton("✅ Beiträge erstellen", callback_data=f"plan:approve:{plan_id}"),
    ], [
        InlineKeyboardButton("🔄 Neue Themen", callback_data=f"plan:regen:{plan_id}"),
        InlineKeyboardButton("❌ Verwerfen", callback_data=f"plan:reject:{plan_id}"),
    ]])


async def send_plan_review_prompt(plan_id: int, text: str) -> int | None:
    """Send a week plan with its approval buttons; returns the Telegram message id."""
    bot = Bot(token=config.TELEGRAM_BOT_TOKEN)
    async with bot:
        msg = await bot.send_message(
            chat_id=config.TELEGRAM_CHAT_ID, text=text[:4096],
            reply_markup=_plan_keyboard(plan_id),
        )
    logger.info(f"Wochenplan #{plan_id} zur Freigabe an Telegram gesendet")
    return msg.message_id


async def send_photo_plain(image_path: str, caption: str) -> None:
    """Send a story card as context (no review buttons) — used for the chart and
    fundamental frames of a candidate; the overall frame carries the approval."""
    bot = Bot(token=config.TELEGRAM_BOT_TOKEN)
    async with bot:
        with open(image_path, "rb") as photo:
            await bot.send_photo(
                chat_id=config.TELEGRAM_CHAT_ID,
                photo=photo,
                caption=caption[:1024],
                read_timeout=120,
                write_timeout=300,
            )


async def send_text(text: str) -> None:
    bot = Bot(token=config.TELEGRAM_BOT_TOKEN)
    async with bot:
        await bot.send_message(chat_id=config.TELEGRAM_CHAT_ID, text=text[:4096])


def apply_decision(reel_id: int, action: str) -> str | None:
    """Pure DB part of a review decision (unit-testable without Telegram)."""
    if action not in _DECISIONS:
        return None
    status, ack = _DECISIONS[action]
    with session_scope() as session:
        reel = session.get(ReelRow, reel_id)
        if reel is None:
            return None
        if reel.status not in ("pending_review", "regenerate"):
            return f"Reel #{reel_id} ist bereits '{reel.status}'"
        reel.status = status
    logger.info(f"Review-Entscheidung für Reel #{reel_id}: {status}")
    return ack


def apply_story_decision(story_id: int, action: str) -> str | None:
    """Pure DB part of a story review decision (unit-testable without Telegram).
    For a candidate the decision cascades to ALL cards of that ticker+date (the 3
    frames are approved/rejected together via the button on the overall frame)."""
    if action not in _STORY_DECISIONS:
        return None
    status, ack = _STORY_DECISIONS[action]
    with session_scope() as session:
        story = session.get(StoryRow, story_id)
        if story is None:
            return None
        if story.status != "pending_review":
            return f"Story #{story_id} ist bereits '{story.status}'"
        if story.kind in ("candidate", "trend") and story.ticker:
            rows = session.execute(
                select(StoryRow).where(
                    StoryRow.kind == story.kind,
                    StoryRow.ticker == story.ticker,
                    StoryRow.trade_date == story.trade_date,
                    StoryRow.status == "pending_review",
                )
            ).scalars().all()
            for row in rows:
                row.status = status
            count = len(rows)
        else:
            story.status = status
            count = 1
    logger.info(f"Review-Entscheidung für Story #{story_id}: {status} ({count} Card(s))")
    return ack


def apply_feed_decision(post_id: int, action: str) -> str | None:
    """Pure DB part of a feed-post review decision (unit-testable without Telegram)."""
    if action not in _FEED_DECISIONS:
        return None
    status, ack = _FEED_DECISIONS[action]
    with session_scope() as session:
        post = session.get(FeedPostRow, post_id)
        if post is None:
            return None
        if post.status != "pending_review":
            return f"Feed-Post #{post_id} ist bereits '{post.status}'"
        post.status = status
    logger.info(f"Review-Entscheidung für Feed-Post #{post_id}: {status}")
    return ack


# ── Community: comment + DM escalation ─────────────────────────────────────
def _comment_keyboard(comment_id: int) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([[
        InlineKeyboardButton("✅ Antworten", callback_data=f"cmt:approve:{comment_id}"),
        InlineKeyboardButton("❌ Überspringen", callback_data=f"cmt:skip:{comment_id}"),
        InlineKeyboardButton("🙈 Verbergen", callback_data=f"cmt:hide:{comment_id}"),
    ]])


def _dm_keyboard(dm_id: int) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([[
        InlineKeyboardButton("✅ Senden", callback_data=f"dm:approve:{dm_id}"),
        InlineKeyboardButton("❌ Überspringen", callback_data=f"dm:skip:{dm_id}"),
    ]])


async def send_comment_for_review(
    comment_id: int, author: str, comment_text: str, media_context: str, suggestion: str
) -> int | None:
    """Escalate a comment to Telegram with an editable reply suggestion. Returns the
    Telegram message id (stored so a reply-to-message can drive the edit flow)."""
    bot = Bot(token=config.TELEGRAM_BOT_TOKEN)
    text = (
        f"💬 Kommentar von @{author} unter „{media_context[:60]}“:\n"
        f"„{comment_text}“\n\n"
        f"Vorschlag: {suggestion or '(kein Entwurf — bitte selbst formulieren)'}\n\n"
        "↩️ Zum Anpassen einfach auf diese Nachricht antworten."
    )
    async with bot:
        msg = await bot.send_message(
            chat_id=config.TELEGRAM_CHAT_ID, text=text[:4096],
            reply_markup=_comment_keyboard(comment_id),
        )
    return msg.message_id


async def send_dm_for_review(
    dm_id: int, username: str, dm_text: str, context: str, suggestion: str,
    window_open: bool = True,
) -> int | None:
    """Escalate a DM to Telegram. `window_open=False` warns that the 24h reply
    window has closed (a reply would be rejected by Instagram)."""
    bot = Bot(token=config.TELEGRAM_BOT_TOKEN)
    warn = "" if window_open else "\n⚠️ 24h-Antwortfenster geschlossen — Antwort ggf. nicht zustellbar."
    ctx = f"\nVerlauf:\n{context}\n" if context else "\n"
    text = (
        f"✉️ DM von @{username}:\n„{dm_text}“{ctx}"
        f"Vorschlag: {suggestion or '(kein Entwurf — bitte selbst formulieren)'}{warn}\n\n"
        "↩️ Zum Anpassen einfach auf diese Nachricht antworten."
    )
    async with bot:
        msg = await bot.send_message(
            chat_id=config.TELEGRAM_CHAT_ID, text=text[:4096],
            reply_markup=_dm_keyboard(dm_id),
        )
    return msg.message_id


# Background plan builds: keep a strong reference so the task is not garbage-collected.
_BACKGROUND: set = set()


def _spawn(coro) -> None:
    task = asyncio.create_task(coro)
    _BACKGROUND.add(task)
    task.add_done_callback(_BACKGROUND.discard)


async def _build_plan_and_report(plan_id: int) -> None:
    """Generate an approved week plan in the background and report the outcome.
    Runs detached so the button press returns immediately (generation takes minutes)."""
    from src.feedposts.editorial import build_approved_plan

    try:
        created = await build_approved_plan(plan_id)
    except Exception as exc:  # noqa: BLE001
        logger.error(f"Wochenplan #{plan_id} Build fehlgeschlagen: {exc}")
        await send_text(f"⚠️ Wochenplan #{plan_id}: Erstellung fehlgeschlagen ({exc}).")
        return
    if created:
        await send_text(
            f"✅ {len(created)} Beiträge erstellt (#{created[0]}–#{created[-1]}).\n"
            "Jeder wartet oben einzeln auf deine Freigabe — gepostet wird erst nach ✅, "
            "dann automatisch zur geplanten Zeit."
        )
    else:
        await send_text(
            f"⚠️ Wochenplan #{plan_id}: kein Beitrag erstellt "
            "(Claude-Budget erschöpft oder Generierung fehlgeschlagen — siehe Logs)."
        )


async def _handle_plan_callback(query, action: str, plan_id: int) -> None:
    """plan: buttons — approve starts the build, regen drafts new topics, reject drops it."""
    from src.feedposts import editorial

    plan = editorial.get_plan(plan_id)
    if plan is None:
        await _finish_callback(query, "⚠️ Plan nicht gefunden")
        return
    if plan["status"] != "pending_review":
        await _finish_callback(query, f"Plan #{plan_id} ist bereits '{plan['status']}'")
        return

    if action == "approve":
        if not plan["topics"]:
            await _finish_callback(query, "⚠️ Keine Themen im Plan — bitte per Antwort Themen nennen")
            return
        await _finish_callback(
            query, f"✅ Freigegeben — ich erstelle jetzt {len(plan['topics'])} Beiträge. "
                   "Das dauert ein paar Minuten."
        )
        _spawn(_build_plan_and_report(plan_id))
    elif action == "regen":
        await _finish_callback(query, "🔄 Ich schlage neue Themen vor …")
        editorial.set_plan_status(plan_id, "rejected")
        _spawn(editorial.send_editorial_reminder())
    elif action == "reject":
        editorial.set_plan_status(plan_id, "rejected")
        await _finish_callback(query, "❌ Verworfen — kein Beitrag wird erstellt.")
    else:
        await _finish_callback(query, "⚠️ Unbekannte Aktion")


async def _finish_callback(query, note: str) -> None:
    """Strip buttons and append the outcome note to the reviewed message.

    Auch das ist Kosmetik: Die Entscheidung steht zu diesem Zeitpunkt bereits in der
    Datenbank. Schlaegt das Bearbeiten fehl (zu alte Nachricht, Netzproblem), darf das
    keine Exception nach oben werfen — sonst sieht es im Log wie ein Fehlschlag der
    Freigabe aus, obwohl sie gegriffen hat.
    """
    msg = query.message
    try:
        if msg.caption is not None:  # photo message (reel/story)
            await query.edit_message_caption(
                caption=f"{msg.caption}\n\n{note}"[:1024], reply_markup=None
            )
        else:  # text message (feed/community prompt)
            await query.edit_message_text(
                text=f"{msg.text or ''}\n\n{note}"[:4096], reply_markup=None
            )
    except TelegramError as exc:
        logger.warning(f"Review-Nachricht konnte nicht aktualisiert werden ({exc}) — "
                       f"die Entscheidung selbst ist gespeichert: {note}")


async def _on_callback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    query = update.callback_query
    # ⚠️ query.answer() darf die Entscheidung NIE verhindern (Vorfall 23.08.2026).
    # Telegram laesst eine Callback-Query nur wenige Sekunden lang quittieren. War der
    # Event-Loop in der Zwischenzeit blockiert, wirft answer() "Query is too old" —
    # stand der Aufruf ungeschuetzt am Anfang, brach der ganze Handler ab und die
    # Freigabe wurde stillschweigend verworfen. Der Nutzer sah nur einen ewigen
    # "loading"-Spinner. Das Quittieren ist reine Kosmetik, die Entscheidung nicht:
    # deshalb Fehler schlucken und weitermachen.
    try:
        await query.answer()
    except TelegramError as exc:
        logger.warning(f"Callback konnte nicht quittiert werden ({exc}) — "
                       "Entscheidung wird trotzdem ausgefuehrt")

    # Community comment/DM decisions post immediately (or skip/hide) via the
    # community pipelines, then annotate the message. Handled up front and returned.
    if query.data.startswith(("cmt:", "dm:")):
        try:
            prefix, action, raw_id = query.data.split(":", 2)
            item_id = int(raw_id)
        except (ValueError, AttributeError):
            await _finish_callback(query, "⚠️ Unbekannte Aktion")
            return
        if prefix == "cmt":
            from src.community import comments as community_comments

            ack = await community_comments.resolve_review(item_id, action)
        else:
            from src.community import dms as community_dms

            ack = await community_dms.resolve_review(item_id, action)
        await _finish_callback(query, ack or "⚠️ Unbekannte Aktion")
        return

    # Week-plan decisions (Redaktionssitzung) — approval kicks off the post generation.
    if query.data.startswith("plan:"):
        try:
            _, action, raw_id = query.data.split(":", 2)
            await _handle_plan_callback(query, action, int(raw_id))
        except (ValueError, AttributeError):
            await _finish_callback(query, "⚠️ Unbekannte Aktion")
        return

    # "✏️ Ändern" only explains the reply flow — the buttons stay usable.
    if query.data.startswith("feed:edit:"):
        post_id = query.data.rsplit(":", 1)[-1]
        await query.message.reply_text(
            f"✏️ Beitrag #{post_id}: Antworte auf die Beitrags-Nachricht mit deinem "
            "Änderungswunsch (z. B. „konkreter, mit Beispielrechnung“) — ich baue ihn neu."
        )
        return

    kind, action, item_id, ack = None, None, None, None
    try:
        if query.data.startswith("story:"):
            _, action, raw_id = query.data.split(":", 2)
            kind, item_id = "story", int(raw_id)
            ack = apply_story_decision(item_id, action)
        elif query.data.startswith("feed:"):
            _, action, raw_id = query.data.split(":", 2)
            kind, item_id = "feed", int(raw_id)
            ack = apply_feed_decision(item_id, action)
        else:
            action, raw_id = query.data.split(":", 1)
            kind, item_id = "reel", int(raw_id)
            ack = apply_decision(item_id, action)
    except (ValueError, AttributeError):
        ack = None
    await _finish_callback(query, ack or "⚠️ Unbekannte Aktion")

    # On approval a feed post publishes IMMEDIATELY (+ announcement story) — UNLESS it has
    # a future scheduled_at, in which case the scheduler posts it at that time.
    if kind == "feed" and action == "approve" and ack and "bereits" not in ack:
        from datetime import datetime
        from zoneinfo import ZoneInfo

        now_local = datetime.now(ZoneInfo(config.TIMEZONE)).strftime("%Y-%m-%d %H:%M")
        with session_scope() as session:
            post = session.get(FeedPostRow, item_id)
            scheduled = post.scheduled_at if post else ""
        if scheduled and scheduled > now_local:
            await send_text(f"🕒 Feed-Beitrag #{item_id} freigegeben — wird am {scheduled} Uhr gepostet.")
        else:
            from src.feedposts.pipeline import publish_feed_post_by_id

            posted = await publish_feed_post_by_id(item_id)
            await send_text(
                f"📤 Feed-Beitrag #{item_id} wurde gepostet (+ Ankündigungs-Story)."
                if posted else
                f"⚠️ Feed-Beitrag #{item_id} konnte nicht gepostet werden (siehe Logs)."
            )


async def _on_reply(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Edit flow: replying (Telegram "Reply") with custom text adjusts whatever the
    replied-to message was — a week plan, a feed post, or a community escalation
    (where the text is posted verbatim). Restricted to the review chat."""
    msg = update.message
    if msg is None or msg.reply_to_message is None:
        return
    if str(msg.chat_id) != str(config.TELEGRAM_CHAT_ID):
        return
    target_tg_id = str(msg.reply_to_message.message_id)
    custom = (msg.text or "").strip()
    if not custom:
        return

    from src.community import comments as community_comments
    from src.community import dms as community_dms
    from src.feedposts.editorial import resolve_plan_edit
    from src.feedposts.pipeline import resolve_feed_edit

    for resolve in (
        lambda: resolve_plan_edit(target_tg_id, custom),
        lambda: resolve_feed_edit(target_tg_id, custom),
        lambda: community_comments.resolve_edit(target_tg_id, custom),
        lambda: community_dms.resolve_edit(target_tg_id, custom),
    ):
        ack = await resolve()
        if ack is not None:
            await msg.reply_text(ack)
            return


def build_application() -> Application:
    """Polling application for `python main.py run` — processes review buttons."""
    app = Application.builder().token(config.TELEGRAM_BOT_TOKEN).build()
    app.add_handler(CallbackQueryHandler(_on_callback))
    app.add_handler(MessageHandler(filters.TEXT & filters.REPLY, _on_reply))
    return app
