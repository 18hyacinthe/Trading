import math
from itertools import pairwise

import pytest

from robot.performance import reconstituer_trades, resume_capital, resume_trades


def ordre(ticker, cote, qty, prix, quand, type_="market"):
    return {"ticker": ticker, "cote": cote, "qty_executee": qty, "prix_execution": prix,
            "execute": f"2026-11-{quand}+00:00", "type": type_}


DECISIONS = [
    {"ticker": "NVDA", "action": "ACHAT", "horodatage": "2026-11-02T19:50:05+00:00",
     "stop": 192.0, "objectif": 220.0, "note": "Overweight", "raisons": ["signal haussier"]},
    {"ticker": "MSFT", "action": "ACHAT", "horodatage": "2026-11-02T19:52:00+00:00",
     "stop": 500.0, "objectif": 540.0, "note": "Buy", "raisons": []},
]


def test_winning_trade_hits_target_and_counts_r_from_initial_stop():
    trades = reconstituer_trades([
        ordre("NVDA", "buy", 10, 204.0, "02T19:50:00"),
        ordre("NVDA", "sell", 10, 220.0, "05T15:00:00", "limit"),
    ], DECISIONS)
    t = trades[0]
    assert (t["statut"], t["sortie"], t["note"]) == ("clôturé", "objectif", "Overweight")
    assert t["pnl"] == 160.0
    assert t["r"] == pytest.approx(160 / 120, abs=0.01)  # risque = (204 - 192) × 10, arrondi à 0,01 R
    assert t["pnl_pct"] == pytest.approx(160 / 2040)
    assert t["duree_j"] == pytest.approx(2.80, abs=0.01)


def test_losing_trade_stopped_out_is_minus_one_r():
    t = reconstituer_trades([
        ordre("MSFT", "buy", 5, 520.0, "02T19:52:01"),
        ordre("MSFT", "sell", 5, 500.0, "03T16:00:00", "stop"),
    ], DECISIONS)[0]
    assert (t["sortie"], t["pnl"], t["r"]) == ("stop", -100.0, -1.0)


def test_partial_exits_average_the_exit_price():
    t = reconstituer_trades([
        ordre("NVDA", "buy", 10, 200.0, "02T19:50:00"),
        ordre("NVDA", "sell", 5, 210.0, "03T15:00:00"),
        ordre("NVDA", "sell", 5, 220.0, "04T15:00:00", "limit"),
    ], DECISIONS)[0]
    assert t["prix_sortie"] == 215.0
    assert t["pnl"] == 150.0
    assert t["sortie"] == "objectif"


def test_open_position_uses_latent_gain_and_is_not_in_closed_stats():
    trades = reconstituer_trades([ordre("NVDA", "buy", 10, 204.0, "02T19:50:00")], DECISIONS,
                                 latents={"NVDA": {"gain": 35.0}})
    assert trades[0]["statut"] == "ouvert" and trades[0]["pnl"] == 35.0
    r = resume_trades(trades)
    assert (r["clotures"], r["ouverts"], r["taux_reussite"], r["esperance"]) == (0, 1, None, None)


def test_trades_are_newest_first_and_unrelated_orders_ignored():
    trades = reconstituer_trades([
        ordre("MSFT", "buy", 5, 520.0, "02T19:52:01"),
        ordre("NVDA", "buy", 10, 204.0, "02T19:50:00"),
        {"ticker": "AAPL", "cote": "buy", "qty_executee": 0, "prix_execution": None, "execute": None},
    ], DECISIONS)
    assert [t["ticker"] for t in trades] == ["MSFT", "NVDA"]


def test_trade_summary_standard_metrics():
    trades = reconstituer_trades([
        ordre("NVDA", "buy", 10, 204.0, "02T19:50:00"), ordre("NVDA", "sell", 10, 220.0, "05T15:00:00", "limit"),
        ordre("MSFT", "buy", 5, 520.0, "02T19:52:01"), ordre("MSFT", "sell", 5, 500.0, "03T16:00:00", "stop"),
    ], DECISIONS)
    r = resume_trades(trades)
    assert (r["clotures"], r["gagnants"], r["perdants"]) == (2, 1, 1)
    assert r["taux_reussite"] == 0.5
    assert r["esperance"] == 30.0                       # (160 − 100) / 2
    assert r["profit_factor"] == 1.6
    assert r["par_sortie"] == {"objectif": 1, "stop": 1, "décision": 0}


def test_capital_drawdown_and_spy_comparison():
    soldes = [{"jour": "2026-11-02", "capital": 100000, "spy": 500},
              {"jour": "2026-11-03", "capital": 102000, "spy": 505},
              {"jour": "2026-11-04", "capital": 99960, "spy": 510}]
    c = resume_capital(soldes, 100000)
    assert c["drawdown_max"] == pytest.approx(99960 / 102000 - 1)
    assert c["jour_drawdown_max"] == "2026-11-04"
    assert c["rendement"] == pytest.approx(-0.0004)
    assert c["ecart_spy"] == pytest.approx(-0.0004 - 0.02)
    assert c["sharpe"] is None                          # trop peu de jours pour un Sharpe honnête


@pytest.mark.parametrize("pas, par_an", [(1, 365.25), (7 / 5, 365.25 * 5 / 7)])
def test_sharpe_is_annualised_at_the_real_sampling_frequency(pas, par_an):
    # une photo par jour calendaire (week-ends compris), ou seulement les jours de semaine (≈ 261 par an)
    from datetime import date, timedelta

    capital, soldes, jour = 100000.0, [], date(2026, 11, 2)
    for i in range(36):
        capital *= 1.002 if i % 2 else 0.999
        soldes.append({"jour": jour.isoformat(), "capital": capital})
        jour += timedelta(days=1 if pas == 1 or jour.weekday() < 4 else 3)
    c = resume_capital(soldes, 100000)
    rendements = [b["capital"] / a["capital"] - 1 for a, b in pairwise(soldes)]
    m = sum(rendements) / len(rendements)
    sd = math.sqrt(sum((r - m) ** 2 for r in rendements) / (len(rendements) - 1))
    jours = (date.fromisoformat(soldes[-1]["jour"]) - date.fromisoformat(soldes[0]["jour"])).days
    assert c["sharpe"] == pytest.approx(m / sd * math.sqrt(len(rendements) / (jours / 365.25)))
    assert len(rendements) / (jours / 365.25) == pytest.approx(par_an, rel=0.06)


def test_naive_local_decision_time_matches_utc_order_time():
    # le journal du robot écrit l'heure locale sans fuseau, Alpaca l'heure UTC avec fuseau
    from datetime import datetime
    locale = datetime.fromisoformat("2026-11-02T19:50:05+00:00").astimezone().replace(tzinfo=None).isoformat()
    t = reconstituer_trades([ordre("NVDA", "buy", 10, 204.0, "02T19:50:00")],
                            [{**DECISIONS[0], "horodatage": locale}])[0]
    assert t["stop_initial"] == 192.0


def test_empty_history_returns_no_numbers():
    c = resume_capital([], 100000)
    assert (c["jours"], c["rendement"], c["sharpe"], c["courbe"]) == (0, None, None, [])
    assert resume_trades([])["clotures"] == 0
