from dataclasses import dataclass, replace

import pytest

from robot.config import Reglages
from robot.garde_fous import autorise, verifier
from robot.risque import Compte, Position, proposer

R = Reglages(
    mode="paper", dry_run=True, tickers=("NVDA",), variante="economique",
    max_position_pct=10, max_positions=5, max_perte_jour_pct=3, arret_urgence=False,
    risque_par_trade_pct=1, ratio_gain_risque_min=1.0, forecast_horizon=5,
)
VIDE = Compte(capital=100_000, pouvoir_achat=100_000, perte_jour_pct=0, positions={})


@dataclass
class FC:
    last_price: float = 204.64
    q10: float = 192.31
    q90: float = 219.92
    prob_up: float = 0.58


def test_buy_nvda_takes_smaller_of_cap_and_risk_size():
    p = proposer("NVDA", "Buy", FC(), VIDE, R)
    # plafond 10 000 $ ; taille à 1 % de risque = 1 000 / 12,33 * 204,64 ≈ 16 597 $
    assert p.action == "ACHAT"
    assert p.qty == 48  # floor(10 000 / 204,64)
    assert p.stop == 192.31 and p.objectif == 219.92
    assert autorise(verifier(p, VIDE, R))


def test_overweight_is_sized_at_60_percent_of_cap():
    p = proposer("NVDA", "Overweight", FC(), VIDE, R)
    assert p.qty == 29  # floor(6 000 / 204,64)


def test_weak_forecast_signal_cuts_size_by_a_quarter():
    p = proposer("NVDA", "Buy", FC(prob_up=0.50), VIDE, R)
    assert p.qty == 36  # floor(7 500 / 204,64)


def test_forecast_pointing_down_blocks_the_buy():
    p = proposer("NVDA", "Buy", FC(prob_up=0.40), VIDE, R)
    assert p.action == "RIEN"


def test_poor_reward_to_risk_blocks_the_buy():
    p = proposer("NVDA", "Buy", FC(q90=210.0), VIDE, R)
    assert p.action == "RIEN" and "Ratio" in p.raisons[0]


def test_wide_stop_shrinks_size_to_the_risk_budget():
    # stop à 20 % : 1 000 $ de risque / 40 $ par action = 25 actions
    p = proposer("NVDA", "Buy", FC(last_price=200, q10=160, q90=260), VIDE, R)
    assert p.qty == 25


def test_position_already_full_buys_nothing():
    compte = replace(VIDE, positions={"NVDA": Position(qty=48, valeur=9_900)})
    assert proposer("NVDA", "Buy", FC(), compte, R).action == "RIEN"


def test_hold_and_review_do_nothing():
    for note in ("Hold", "REVIEW"):
        assert proposer("NVDA", note, FC(), VIDE, R).action == "RIEN"


def test_sell_closes_and_underweight_halves_an_existing_position():
    compte = replace(VIDE, positions={"NVDA": Position(qty=40, valeur=8_000)})
    baisse = FC(prob_up=0.40)
    assert proposer("NVDA", "Sell", baisse, compte, R).qty == 40
    assert proposer("NVDA", "Underweight", baisse, compte, R).qty == 20


def test_bearish_note_contradicted_by_exaone_is_downgraded_one_notch():
    compte = replace(VIDE, positions={"NVDA": Position(qty=40, valeur=8_000, stop=180.0)})
    vente = proposer("NVDA", "Sell", FC(prob_up=0.70), compte, R)
    assert (vente.action, vente.qty, vente.note) == ("VENTE", 20, "Sell")   # la moitié, le reste garde un stop
    assert vente.stop == 192.31 and "divergent" in vente.raisons[0]
    assert proposer("NVDA", "Underweight", FC(prob_up=0.70), compte, R).action == "RIEN"
    assert proposer("NVDA", "Sell", FC(prob_up=0.50), compte, R).qty == 40   # sans signal EXAONE : vente totale


def test_no_short_selling():
    assert proposer("NVDA", "Sell", FC(), VIDE, R).action == "RIEN"


def test_crypto_quantity_is_fractional():
    p = proposer("BTC/USD", "Buy", FC(last_price=70_000, q10=66_000, q90=76_000, prob_up=0.6), VIDE, R)
    assert p.action == "ACHAT" and 0 < p.qty < 1


@pytest.mark.parametrize("champ, valeur, controle", [
    ("perte_jour_pct", 3.5, "Perte du jour sous la limite"),
    ("pouvoir_achat", 1_000, "Pouvoir d'achat suffisant"),
])
def test_account_limits_block_buys(champ, valeur, controle):
    compte = replace(VIDE, **{champ: valeur})
    c = verifier(proposer("NVDA", "Buy", FC(), VIDE, R), compte, R)
    assert not autorise(c)
    assert [x.nom for x in c if not x.ok] == [controle]


def test_max_positions_blocks_a_new_ticker():
    pleines = {t: Position(qty=1, valeur=1_000) for t in ("A", "B", "C", "D", "E")}
    compte = replace(VIDE, positions=pleines)
    assert not autorise(verifier(proposer("NVDA", "Buy", FC(), compte, R), compte, R))


def test_emergency_stop_and_live_mode_block_everything_even_sells():
    compte = replace(VIDE, positions={"NVDA": Position(qty=40, valeur=8_000)})
    vente = proposer("NVDA", "Sell", FC(), compte, R)
    assert autorise(verifier(vente, compte, R))
    assert not autorise(verifier(vente, compte, replace(R, arret_urgence=True)))
    assert not autorise(verifier(vente, compte, replace(R, mode="live")))


def test_pending_buy_counts_toward_the_line_so_a_second_click_buys_nothing():
    compte = replace(VIDE, achats_en_attente={"NVDA": 9_800})
    assert proposer("NVDA", "Buy", FC(), compte, R).action == "RIEN"


def test_pending_buy_counts_as_an_open_position():
    occupes = {t: Position(qty=1, valeur=1_000) for t in ("A", "B", "C", "D")}
    compte = replace(VIDE, positions=occupes, achats_en_attente={"E": 5_000})
    assert not autorise(verifier(proposer("NVDA", "Buy", FC(), compte, R), compte, R))


def test_stock_orders_are_blocked_while_new_york_is_closed_but_not_crypto():
    ferme = replace(VIDE, marche_ouvert=False)
    c = verifier(proposer("NVDA", "Buy", FC(), ferme, R), ferme, R)
    assert [x.nom for x in c if not x.ok] == ["Bourse de New York ouverte"]
    btc = proposer("BTC/USD", "Buy", FC(last_price=70_000, q10=66_000, q90=76_000, prob_up=0.6), ferme, R)
    assert autorise(verifier(btc, ferme, R))


def test_underweight_keeps_a_stop_and_the_old_target_on_the_remainder():
    compte = replace(VIDE, positions={"NVDA": Position(qty=40, valeur=8_000, stop=180.0, objectif=230.0)})
    p = proposer("NVDA", "Underweight", FC(prob_up=0.50), compte, R)
    assert (p.qty, p.stop, p.objectif, p.stop_actuel) == (20, 192.31, 230.0, 180.0)


def test_underweight_never_lowers_a_trailed_stop():
    compte = replace(VIDE, positions={"NVDA": Position(qty=40, valeur=8_000, stop=200.0)})
    assert proposer("NVDA", "Underweight", FC(prob_up=0.50), compte, R).stop == 200.0   # et non q10 = 192,31


def test_live_price_shifts_stop_and_target_by_the_same_percentage():
    from robot.robot_du_jour import recaler
    n = recaler(FC(last_price=200, q10=190, q90=220), 210)
    assert (n.last_price, round(n.q10, 2), round(n.q90, 2)) == (210, 199.5, 231.0)
