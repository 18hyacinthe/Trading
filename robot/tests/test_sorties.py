from dataclasses import replace
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import numpy as np
import pandas as pd
import pytest

from robot import sorties
from robot.correlation import correlations, plus_correle
from robot.execution import Resultat
from robot.risque import Compte, Position
from robot.sorties import Entree, horizon_atteint, jours_detenus, stop_suiveur
from robot.tests.test_filtre import R

VEN = datetime(2026, 10, 30, 19, 50, tzinfo=UTC)   # vendredi, une heure avant la clôture de New York


def test_stocks_count_trading_days_crypto_counts_calendar_days():
    lundi = VEN + timedelta(days=3)
    assert jours_detenus(VEN, lundi, crypto=False) == 1      # le week-end ne compte pas
    assert jours_detenus(VEN, lundi, crypto=True) == pytest.approx(3)


def test_horizon_reached_after_five_trading_days_and_zero_disables_it():
    assert not horizon_atteint(VEN, VEN + timedelta(days=6), False, 5)   # jeudi suivant : 4 séances
    assert horizon_atteint(VEN, VEN + timedelta(days=7), False, 5)       # vendredi suivant : 5 séances
    assert horizon_atteint(VEN, VEN + timedelta(days=5), True, 5)
    assert not horizon_atteint(VEN, VEN + timedelta(days=30), False, 0)


def test_trailing_stop_waits_for_one_r_then_follows_at_one_r():
    # entrée 100, stop initial 95 : 1 R = 5 $
    assert stop_suiveur(104, 100, 95, 95) is None                 # gain < 1 R : on ne touche à rien
    assert stop_suiveur(105, 100, 95, 95) == 100                  # 1 R : stop au prix d'entrée
    assert stop_suiveur(112, 100, 95, 100) == 107                 # 2,4 R : stop à 1 R sous le prix


def test_trailing_stop_never_goes_down_nor_moves_for_tiny_steps():
    assert stop_suiveur(106, 100, 95, 107) is None                # le prix recule : le stop reste à 107
    assert stop_suiveur(112.1, 100, 95, 107) is None              # +0,1 $ : pas d'ordre modifié pour si peu
    assert stop_suiveur(113.2, 100, 95, 107) is None              # +1,2 $ < un quart de R (1,25 $)
    assert stop_suiveur(113.3, 100, 95, 107) == pytest.approx(108.3)
    assert stop_suiveur(120, 100, None, 95) is None               # sans stop initial connu, pas de R
    assert stop_suiveur(120, 100, 101, 95) is None                # stop initial incohérent


def _cours(n=60, seed=1):
    rng = np.random.default_rng(seed)
    base = rng.normal(0, 0.02, n)
    return pd.DataFrame({
        "NVDA": 100 * np.cumprod(1 + base),
        "AMD": 50 * np.cumprod(1 + base * 1.1 + rng.normal(0, 0.002, n)),   # suit NVDA
        "GLD": 200 * np.cumprod(1 + rng.normal(0, 0.01, n)),               # indépendant
    })


def test_correlation_of_returns_with_each_holding():
    c = correlations(_cours(), "AMD")
    assert c["NVDA"] > 0.95
    assert abs(c["GLD"]) < 0.5
    assert correlations(_cours(n=20), "AMD") == {}                # trop peu de séances


def test_most_correlated_holding():
    assert plus_correle("AMD", {"NVDA", "GLD"}, telecharger=lambda t: _cours()[t])[0] == "NVDA"
    assert plus_correle("AMD", set(), telecharger=lambda t: _cours()[t]) is None
    assert plus_correle("AMD", {"AMD"}, telecharger=lambda t: _cours()[t]) is None


class Courtier:
    def __init__(self, prix):
        self.prix = prix

    def get_all_positions(self):
        return [SimpleNamespace(symbol="NVDA", asset_class="us_equity", current_price=self.prix, qty="10")]


def _preparer(monkeypatch, entree_quand, stop_alpaca=95.0):
    notes, appels = [], []
    monkeypatch.setattr(sorties, "niveaux_ouverts", lambda tc, t: (stop_alpaca, 110.0 if stop_alpaca else None))
    monkeypatch.setattr(sorties.db, "niveaux_actuels", lambda t: {"stop": 95.0, "objectif": 110.0})
    monkeypatch.setattr(sorties.sante, "notifier", lambda *a, **k: appels.append(("notif", a[0])))
    monkeypatch.setattr(sorties.sante, "position_sans_stop", lambda t, d: appels.append(("SANS STOP", t)))
    monkeypatch.setattr(sorties, "_entrees", lambda: {"NVDA": Entree(entree_quand, 100.0, 95.0)})
    monkeypatch.setattr(sorties, "lire_compte", lambda tc, r: Compte(
        capital=100_000, pouvoir_achat=50_000, perte_jour_pct=0,
        positions={"NVDA": Position(qty=10, valeur=1000, stop=95.0, objectif=110.0)}))
    monkeypatch.setattr(sorties.journal, "ecrire", lambda e, *a: notes.append(e))
    monkeypatch.setattr(sorties, "executer", lambda tc, p, r, q: appels.append(("vente", p.qty)) or Resultat("envoyé"))
    monkeypatch.setattr(sorties, "relever_stop",
                        lambda tc, t, stop, q, obj, r: appels.append(("stop", round(stop, 2))) or Resultat("envoyé"))
    return notes, appels


def test_position_past_the_horizon_is_sold_and_journaled(monkeypatch):
    notes, appels = _preparer(monkeypatch, VEN - timedelta(days=8))
    vendus = sorties.gerer(Courtier(101.0), R, SimpleNamespace(is_open=True), VEN)
    assert vendus == {"NVDA"} and appels == [("vente", 10.0), ("notif", "VENTE 10 NVDA (horizon)")]
    assert notes[0]["note"] == "Horizon atteint" and notes[0]["action"] == "VENTE"


def test_winning_position_gets_its_stop_raised(monkeypatch):
    notes, appels = _preparer(monkeypatch, VEN - timedelta(days=1))
    vendus = sorties.gerer(Courtier(112.0), R, SimpleNamespace(is_open=True), VEN)
    assert vendus == set() and appels == [("stop", 107.0), ("notif", "NVDA : stop relevé à 107.00")]
    assert notes[0]["action"] == "AJUSTEMENT" and notes[0]["stop"] == 107.0


def test_missing_stop_is_put_back_at_every_wake_even_market_closed(monkeypatch):
    notes, appels = _preparer(monkeypatch, VEN - timedelta(days=1), stop_alpaca=None)
    tc = Courtier(101.0)
    tc.envoyes = []
    tc.submit_order = lambda o: tc.envoyes.append(o)
    sorties.gerer(tc, replace(R, dry_run=False), SimpleNamespace(is_open=False), VEN)
    assert tc.envoyes[0].stop_loss.stop_price == 95.0 and tc.envoyes[0].take_profit.limit_price == 110.0
    assert appels == [("notif", "NVDA : stop manquant reposé")]


def test_missing_stop_with_no_known_level_is_an_urgent_alert(monkeypatch):
    notes, appels = _preparer(monkeypatch, VEN - timedelta(days=1), stop_alpaca=None)
    monkeypatch.setattr(sorties.db, "niveaux_actuels", lambda t: None)
    monkeypatch.setattr(sorties, "_entrees", lambda: {})
    monkeypatch.setattr(sorties, "_entree_de_secours", lambda t: None)
    sorties.gerer(Courtier(101.0), replace(R, dry_run=False), SimpleNamespace(is_open=False), VEN)
    assert appels == [("SANS STOP", "NVDA")]


def test_stocks_are_not_managed_while_new_york_is_closed(monkeypatch):
    notes, appels = _preparer(monkeypatch, VEN - timedelta(days=8))
    assert sorties.gerer(Courtier(112.0), R, SimpleNamespace(is_open=False), VEN) == set()
    assert appels == [] and notes == []


def test_ninth_guardrail_blocks_a_buy_too_correlated_with_a_holding(monkeypatch):
    from robot import robot_du_jour

    compte = Compte(capital=100_000, pouvoir_achat=50_000, perte_jour_pct=0,
                    positions={"NVDA": Position(qty=10, valeur=2000)})
    monkeypatch.setattr(robot_du_jour.correlation, "plus_correle", lambda t, p: ("NVDA", 0.93))
    c = robot_du_jour._controle_correlation("AMD", compte, R)
    assert not c.ok and c.detail == "0.93 avec NVDA ≤ 0.8"
    monkeypatch.setattr(robot_du_jour.correlation, "plus_correle", lambda t, p: ("NVDA", 0.42))
    assert robot_du_jour._controle_correlation("GLD", compte, R).ok
