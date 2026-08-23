"""Tests fuer die Nachzuegler-Veroeffentlichung (Vorfall 23.08.2026).

Reel #114 war um 09:10 freigegeben worden, der Slot 09:00 des Hauptdienstes war da
schon abgehakt — das Reel blieb liegen und musste von Hand gepostet werden. Diese
Tests halten die Bedingungen fest, unter denen der Nachzuegler-Dienst einspringt,
und vor allem die drei Faelle, in denen er es NICHT tun darf.
"""
from __future__ import annotations

import pytest

import config
import instant_publish as ip
from src.storage.database import ReelRow, session_scope


def _reel(status: str, published_at: str = "") -> int:
    with session_scope() as s:
        r = ReelRow(trend_id=0, video_path="/tmp/v.mp4", caption="c",
                    status=status, published_at=published_at)
        s.add(r); s.flush()
        return r.id


# ── Fenster ───────────────────────────────────────────────────────────────

def test_fenster_beginnt_erst_nach_der_karenz(monkeypatch):
    """Waehrend des laufenden Slot-Uploads haelt der Nachzuegler still.

    Die Karenz muss die Instagram-Videoverarbeitung ueberdauern: publish_reel() pollt
    60× à 10 s, also bis zu ~10 Minuten, und setzt den Status erst danach.
    """
    monkeypatch.setattr(config, "POSTING_SLOTS", ["09:00"])
    monkeypatch.setattr(config, "INSTANT_PUBLISH_GRACE_MIN", 12)
    start = ip._start_hhmm()
    assert start == "09:12"
    assert not ip._window_open("09:00", start, "20:00")
    assert not ip._window_open("09:10", start, "20:00")   # Upload kann noch laufen
    assert ip._window_open("09:12", start, "20:00")
    assert ip._window_open("09:30", start, "20:00")


def test_fenster_endet_am_abend(monkeypatch):
    monkeypatch.setattr(config, "POSTING_SLOTS", ["09:00"])
    monkeypatch.setattr(config, "INSTANT_PUBLISH_GRACE_MIN", 12)
    start = ip._start_hhmm()
    assert ip._window_open("19:59", start, "20:00")
    assert not ip._window_open("20:00", start, "20:00")
    assert not ip._window_open("21:30", start, "20:00")   # Abendfreigabe wartet auf morgen


def test_ohne_slots_kein_fenster(monkeypatch):
    monkeypatch.setattr(config, "POSTING_SLOTS", [])
    assert ip._start_hhmm() is None


def test_mehrere_slots_beziehen_sich_auf_den_ersten(monkeypatch):
    monkeypatch.setattr(config, "POSTING_SLOTS", ["12:30", "08:00", "18:00"])
    monkeypatch.setattr(config, "INSTANT_PUBLISH_GRACE_MIN", 12)
    assert ip._start_hhmm() == "08:12"


# ── Laufender Upload ──────────────────────────────────────────────────────

def test_laufender_upload_blockiert(monkeypatch, tmp_path):
    """Eine frische .mp4 im PUBLIC_MEDIA_DIR heisst: jemand laedt gerade hoch."""
    monkeypatch.setattr(config, "PUBLIC_MEDIA_DIR", str(tmp_path))
    assert not ip._upload_in_flight()
    (tmp_path / "abc123.mp4").write_bytes(b"x")
    assert ip._upload_in_flight()


def test_alte_leiche_blockiert_nicht(monkeypatch, tmp_path):
    """Ein abgestuerzter Lauf darf den Nachzuegler nicht dauerhaft lahmlegen."""
    import os
    monkeypatch.setattr(config, "PUBLIC_MEDIA_DIR", str(tmp_path))
    leiche = tmp_path / "alt.mp4"
    leiche.write_bytes(b"x")
    os.utime(leiche, (0, 0))
    assert not ip._upload_in_flight()


def test_bilder_blockieren_nicht(monkeypatch, tmp_path):
    """Story-Karten (.jpg) werden ebenfalls gestagt, sind aber kein Reel-Upload."""
    monkeypatch.setattr(config, "PUBLIC_MEDIA_DIR", str(tmp_path))
    (tmp_path / "story.jpg").write_bytes(b"x")
    assert not ip._upload_in_flight()


def test_fehlendes_verzeichnis_blockiert_nicht(monkeypatch, tmp_path):
    monkeypatch.setattr(config, "PUBLIC_MEDIA_DIR", str(tmp_path / "gibtsnicht"))
    assert not ip._upload_in_flight()


# ── Tagesgrenze ───────────────────────────────────────────────────────────

def test_zweites_reel_am_selben_tag_wartet(monkeypatch):
    monkeypatch.setattr(config, "TIMEZONE", "Europe/Berlin")
    _reel("published", "2026-08-23T07:14:07+00:00")   # 09:14 lokal
    assert ip._posted_today("2026-08-23")
    assert not ip._posted_today("2026-08-24")


def test_gestern_gepostet_blockiert_heute_nicht(monkeypatch):
    monkeypatch.setattr(config, "TIMEZONE", "Europe/Berlin")
    _reel("published", "2026-08-22T07:03:46+00:00")
    assert not ip._posted_today("2026-08-23")


def test_utc_stempel_kurz_vor_mitternacht_zaehlt_zum_folgetag(monkeypatch):
    """22:30 UTC ist in Berlin bereits der naechste Tag — sonst postet der Dienst doppelt."""
    monkeypatch.setattr(config, "TIMEZONE", "Europe/Berlin")
    _reel("published", "2026-08-22T22:30:00+00:00")
    assert ip._posted_today("2026-08-23")


def test_unveroeffentlichte_reels_zaehlen_nicht(monkeypatch):
    monkeypatch.setattr(config, "TIMEZONE", "Europe/Berlin")
    _reel("approved")
    _reel("pending_review")
    assert not ip._posted_today("2026-08-23")


# ── Claim ─────────────────────────────────────────────────────────────────

def test_claim_nimmt_das_aelteste_freigegebene_reel():
    alt = _reel("approved")
    _reel("pending_review")
    neu = _reel("approved")
    claim = ip._claim_oldest_approved()
    assert claim is not None
    assert claim[0] == alt < neu


def test_claim_entzieht_das_reel_dem_hauptdienst():
    """Nach dem Claim findet publish_next_approved() (Status "approved") nichts mehr."""
    _reel("approved")
    assert ip._claim_oldest_approved() is not None
    assert ip._claim_oldest_approved() is None
    with session_scope() as s:
        assert [r.status for r in s.query(ReelRow).all()] == ["publishing"]


def test_claim_ohne_freigabe_ist_leer():
    _reel("pending_review")
    _reel("rejected")
    assert ip._claim_oldest_approved() is None


# ── Publish-Pfad ──────────────────────────────────────────────────────────

@pytest.fixture
def stiller_telegram(monkeypatch):
    sent: list[str] = []

    async def _send(text, **kw):
        sent.append(text)

    async def _announce(reel_id):
        sent.append(f"announce:{reel_id}")

    monkeypatch.setattr("src.review.telegram_bot.send_text", _send)
    monkeypatch.setattr("src.review.telegram_bot.review_configured", lambda: True)
    monkeypatch.setattr("src.pipeline.announce_new_reel", _announce)
    return sent


async def test_erfolg_setzt_status_und_kuendigt_an(monkeypatch, stiller_telegram):
    async def _publish_reel(video, caption):
        return "ig-999"

    monkeypatch.setattr("src.publish.instagram.publish_reel", _publish_reel)
    reel_id = _reel("approved")
    ip._claim_oldest_approved()
    await ip._publish(reel_id, "/tmp/v.mp4", "c")

    with session_scope() as s:
        row = s.get(ReelRow, reel_id)
        assert row.status == "published"
        assert row.ig_media_id == "ig-999"
        assert row.published_at
    assert f"announce:{reel_id}" in stiller_telegram


async def test_fehlschlag_legt_das_reel_zurueck_in_die_queue(monkeypatch, stiller_telegram):
    """Nicht "failed": der naechste regulaere Slot soll es erneut versuchen duerfen."""
    async def _boom(video, caption):
        raise RuntimeError("Graph API 500")

    monkeypatch.setattr("src.publish.instagram.publish_reel", _boom)
    reel_id = _reel("approved")
    ip._claim_oldest_approved()
    await ip._publish(reel_id, "/tmp/v.mp4", "c")

    with session_scope() as s:
        row = s.get(ReelRow, reel_id)
        assert row.status == "approved"
        assert "Graph API 500" in row.error
    assert not any(t.startswith("announce:") for t in stiller_telegram)
