from dataclasses import replace
from types import SimpleNamespace

import pytest

from robot.config import Reglages
from robot.filtre import Ligne, evaluer, exclusion_actif, selectionner

R = Reglages(mode="paper", dry_run=True, tickers=("AAPL", "BTC/USD"), variante="economique",
             max_position_pct=10, max_positions=5, max_perte_jour_pct=3, arret_urgence=False,
             risque_par_trade_pct=1, ratio_gain_risque_min=1.0, forecast_horizon=5,
             filtre=True, candidats_max=2, prob_hausse_min=0.55, prix_min=5, volume_min_usd=20_000_000)


def prevision(prix=100.0, mediane=103.0, q10=97.0, q90=108.0, hausse=0.65):
    return SimpleNamespace(last_price=prix, median=mediane, q10=q10, q90=q90, prob_up=hausse)


def test_leveraged_inverse_and_otc_products_are_excluded():
    assert exclusion_actif({"tradable": True, "exchange": "ARCA", "name": "Direxion Daily Semiconductor Bull 3X ETF"})
    assert exclusion_actif({"tradable": True, "exchange": "NASDAQ", "name": "GraniteShares 2x Short NVDA Daily ETF"})
    assert exclusion_actif({"tradable": True, "exchange": "NASDAQ", "name": "ProShares UltraPro QQQ"})
    assert exclusion_actif({"tradable": True, "exchange": "OTC", "name": "Penny Corp"}) == "marché OTC"
    assert exclusion_actif({"tradable": False, "exchange": "NYSE", "name": "X"}) == "non négociable"
    assert exclusion_actif({"tradable": True, "exchange": "NASDAQ", "name": "Intel Corporation Common Stock"}) is None


def test_good_forecast_gets_signal_to_noise_score():
    ligne = evaluer(Ligne("INTC", "actions", volume=1_000_000), prevision(), R)
    assert ligne.raison == ""
    assert ligne.volume_usd == 100_000_000
    assert ligne.score == pytest.approx(0.03 / 0.11)  # hausse médiane 3 % ÷ fourchette 11 %
    assert ligne.ratio == pytest.approx(8 / 3)


def test_each_threshold_rejects_with_its_reason():
    cas = [
        (Ligne("PENNY", "actions", volume=10_000_000), prevision(prix=2, mediane=2.1, q10=1.9, q90=2.3), "prix < 5 $"),
        (Ligne("THIN", "actions", volume=1000), prevision(), "liquidité insuffisante"),
        (Ligne("USDT/USD", "crypto"), prevision(mediane=100.01, q10=99.9, q90=100.1), "prix quasi fixe"),
        (Ligne("DOWN", "actions"), prevision(hausse=0.40), "hausse 40 % < 55 %"),
        (Ligne("FLAT", "actions"), prevision(mediane=99.5), "médiane en baisse"),
        (Ligne("RISKY", "actions"), prevision(q10=90, q90=104), "gain/risque < 1"),
    ]
    for ligne, fc, raison in cas:
        assert evaluer(ligne, fc, R).raison == raison, ligne.ticker
        assert ligne.score is None


def test_ticker_outside_the_ranking_has_no_liquidity_filter():
    ligne = evaluer(Ligne("AAPL", "actions"), prevision(), R)
    assert ligne.volume_usd is None and ligne.score is not None


def test_selection_keeps_held_positions_then_best_scores_and_skips_already_analysed():
    lignes = [Ligne("A", "actions", score=0.9), Ligne("B", "actions", score=0.5), Ligne("C", "actions", score=0.7),
              Ligne("D", "actions", score=0.8), Ligne("HELD", "actions", raison="hausse 40 % < 55 %")]
    retenus = selectionner(lignes, R, detenues={"HELD"}, deja={"A"})
    assert retenus == ["HELD", "D", "C"]                 # 2 places : A déjà analysé, B hors des meilleurs
    raisons = {x.ticker: x.raison for x in lignes}
    assert raisons == {"A": "déjà analysé aujourd'hui", "B": "hors des meilleurs scores", "C": "meilleur score",
                       "D": "meilleur score", "HELD": "position détenue"}


def test_no_candidate_above_thresholds_means_no_claude_analysis():
    lignes = [Ligne("X", "actions", raison="médiane en baisse"), Ligne("Y", "crypto", raison="prix quasi fixe")]
    assert selectionner(lignes, replace(R, candidats_max=3), set(), set()) == []


def test_full_screen_with_fake_broker_and_forecasts():
    from robot.filtre import filtrer

    class Courtier:
        def get(self, chemin, params):
            if params["asset_class"] == "crypto":
                return [{"symbol": "ETH/USD", "tradable": True}, {"symbol": "USDT/USD", "tradable": True},
                        {"symbol": "ETH/BTC", "tradable": True}]
            return []

    previsions = {"ETH/USD": prevision(), "USDT/USD": prevision(mediane=100.01, q10=99.9, q90=100.1),
                  "BTC/USD": prevision(hausse=0.30)}
    retenus, lignes = filtrer(Courtier(), {"crypto"}, R, None, set(), set(),
                              prevoir=lambda t, jour, h: previsions[t])
    assert retenus == ["ETH/USD"]
    assert {x["ticker"]: x["raison"] for x in lignes} == {
        "ETH/USD": "meilleur score", "USDT/USD": "prix quasi fixe", "BTC/USD": "hausse 30 % < 55 %"}
