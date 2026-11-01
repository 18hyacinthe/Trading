import json
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest

from robot import marche, sante

T0 = datetime(2026, 11, 2, 15, 0, tzinfo=UTC)


def cotation(bid, ask, quand=T0):
    return SimpleNamespace(bid_price=bid, ask_price=ask, timestamp=quand)


def echange(prix, quand=T0):
    return SimpleNamespace(price=prix, timestamp=quand)


def instantane(trade=None, quote=None, veille=None):
    return SimpleNamespace(latest_trade=trade, latest_quote=quote, daily_bar=None,
                           previous_daily_bar=SimpleNamespace(close=veille) if veille else None)


# --- Prix : IEX croisé avec le SIP différé -------------------------------------------

def test_empty_or_wide_quotes_are_not_prices():
    assert not marche.cotation_fiable(cotation(194.23, 0.0))          # IEX hors séance : offre à 0
    assert not marche.cotation_fiable(cotation(203.17, 218.45))       # écart de 7 %
    assert marche.cotation_fiable(cotation(345.19, 345.20))


def test_last_trade_wins_over_an_unreliable_quote():
    s = instantane(echange(344.89, T0 - timedelta(hours=1)), cotation(329.26, 0.0))
    assert marche.dernier_prix(s) == 344.89
    assert marche.dernier_prix(instantane(None, cotation(1, 0))) is None


def test_feeds_are_crossed_most_recent_trade_reliable_quote_sip_close():
    iex = instantane(echange(204.74, T0 - timedelta(hours=8)), cotation(194.23, 0.0), veille=200.0)
    sip = instantane(echange(209.28, T0 - timedelta(minutes=15)), cotation(209.20, 209.30), veille=202.5)
    s = marche.croiser(iex, sip)
    assert s.latest_trade.price == 209.28
    assert s.latest_quote.bid_price == 209.20
    assert s.previous_daily_bar.close == 202.5
    assert marche.croiser(iex, None) is iex


# --- Réveils, battement, notifications --------------------------------------------------

@pytest.fixture
def isole(tmp_path, monkeypatch):
    monkeypatch.setattr(sante, "ETAT", tmp_path / "sante.json")
    envois, battements = [], []
    monkeypatch.setattr(sante, "notifier", lambda titre, msg, prio="default", tags=(): envois.append((titre, prio)))
    monkeypatch.setattr(sante, "battement", lambda echec=False, resume="": battements.append(echec))
    return envois, battements


def test_clean_wake_pings_success_and_notifies_nothing(isole):
    envois, battements = isole
    sante.debut_reveil()
    sante.fin_reveil([])
    assert battements == [False] and envois == []
    assert sante.etat_reveils()["statut"] == "ok"


def test_same_error_is_notified_once_then_again_after_six_hours(isole, monkeypatch):
    envois, battements = isole
    for _ in range(3):
        sante.fin_reveil(["NVDA : analyse TradingAgents en échec (APIConnectionError: timeout)"])
    assert battements == [True, True, True] and len(envois) == 1 and envois[0][1] == "high"
    etat = json.loads(sante.ETAT.read_text(encoding="utf-8"))
    etat["erreur_notifiee"]["quand"] = (datetime.now(UTC) - timedelta(hours=7)).isoformat()
    sante.ETAT.write_text(json.dumps(etat), encoding="utf-8")
    sante.fin_reveil(["NVDA : analyse TradingAgents en échec (APIConnectionError: timeout)"])
    assert len(envois) == 2


def test_late_or_interrupted_wakes_are_detected(isole):
    sante.ETAT.write_text(json.dumps({"debut": (T0 - timedelta(minutes=20)).isoformat(),
                                      "fin": (T0 - timedelta(minutes=19)).isoformat()}), encoding="utf-8")
    assert sante.etat_reveils(T0)["probleme"] is None
    assert sante.etat_reveils(T0 + timedelta(hours=3))["probleme"] == "aucun réveil depuis 3 h"
    sante.ETAT.write_text(json.dumps({"debut": (T0 - timedelta(hours=3)).isoformat(),
                                      "fin": (T0 - timedelta(hours=4)).isoformat()}), encoding="utf-8")
    assert "jamais terminé" in sante.etat_reveils(T0)["probleme"]


def test_error_counter_keeps_the_exception():
    import logging

    compteur = sante.CompteurErreurs()
    log = logging.getLogger("test-sante")
    log.addHandler(compteur)
    try:
        raise TimeoutError("Alpaca")
    except TimeoutError:
        log.exception("NVDA : envoi de l'ordre en échec")
    log.warning("pas compté")
    assert compteur.messages == ["NVDA : envoi de l'ordre en échec (TimeoutError: Alpaca)"]


def test_position_without_stop_is_urgent_and_recalled_every_two_hours(isole):
    envois, _ = isole
    sante.position_sans_stop("BTC/USD", "achat fait mais stop refusé")
    sante.position_sans_stop("BTC/USD", "achat fait mais stop refusé")     # réveil suivant, 30 min plus tard
    sante.position_sans_stop("ETH/USD", "vente refusée")
    assert envois == [("BTC/USD : position sans stop", "urgent"), ("ETH/USD : position sans stop", "urgent")]


def test_long_passage_is_not_a_silent_robot(isole):
    sante.ETAT.write_text(json.dumps({"debut": (T0 - timedelta(minutes=75)).isoformat(),
                                      "fin": (T0 - timedelta(minutes=104)).isoformat()}), encoding="utf-8")
    assert sante.etat_reveils(T0)["probleme"] is None and sante.etat_reveils(T0)["en_cours"]


def test_no_topic_means_no_network(monkeypatch):
    monkeypatch.delenv("NTFY_TOPIC", raising=False)
    monkeypatch.delenv("HEALTHCHECK_URL", raising=False)
    monkeypatch.setattr(sante.urllib.request, "urlopen", lambda *a, **k: pytest.fail("appel réseau"))
    assert sante.notifier("titre", "message") is False
    assert sante.battement() is False


def test_diagnostic_puts_sleep_without_wake_timers_first(isole, monkeypatch):
    monkeypatch.setattr(sante, "_tache", lambda: {"session": "Interactive"})
    monkeypatch.setattr(sante, "_alimentation", lambda: {"veille": [1800, 600], "reveil": [0, 0]})
    monkeypatch.setenv("NTFY_TOPIC", "robot-test")
    monkeypatch.delenv("HEALTHCHECK_URL", raising=False)
    sante.debut_reveil()
    sante.fin_reveil([])
    points = sante.diagnostic(planificateur=True, arret_urgence=False)
    assert [(p["nom"], p["niveau"]) for p in points] == [
        ("Mise en veille", "erreur"), ("Après un redémarrage", "alerte"), ("Surveillance externe", "alerte"),
        ("Réveils du robot", "ok"), ("Notifications", "ok")]
