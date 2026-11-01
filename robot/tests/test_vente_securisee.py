"""La vente ne laisse jamais une position sans stop (Alpaca simulé, aucun appel réseau)."""

from dataclasses import replace
from types import SimpleNamespace as NS

import pytest
from alpaca.trading.enums import OrderSide

from robot import execution
from robot.execution import executer
from robot.risque import Proposition
from robot.tests.test_risque import R

REEL = replace(R, dry_run=False)


class FauxAlpaca:
    """Un stop ouvert, annulé en deux temps (pending_cancel puis canceled), comme chez Alpaca."""

    def __init__(self, vente_refusee=False):
        self.stop = NS(id="stop-1", symbol="NVDA", side=OrderSide.SELL, legs=None, status=NS(value="new"),
                       stop_price="180.0", limit_price=None)
        self.lectures = 0
        self.vente_refusee = vente_refusee
        self.envoyes, self.fermetures = [], []

    def get_orders(self, req):
        return [self.stop] if self.stop.status.value == "new" else []

    def cancel_order_by_id(self, oid):
        self.stop.status = NS(value="pending_cancel")

    def get_order_by_id(self, oid):
        self.lectures += 1
        if self.lectures >= 3:
            self.stop.status = NS(value="canceled")
        return self.stop

    def close_position(self, symbol, req=None):
        assert self.stop.status.value == "canceled", "vente lancée avant la fin de l'annulation"
        if self.vente_refusee:
            raise RuntimeError("insufficient qty available")
        self.fermetures.append((symbol, req))
        return NS(id="vente-1")

    def submit_order(self, o):
        self.envoyes.append(o)
        return NS(id=f"ordre-{len(self.envoyes)}")


@pytest.fixture(autouse=True)
def sans_attente(monkeypatch):
    monkeypatch.setattr(execution.time, "sleep", lambda s: None)


def test_sale_waits_for_cancellation_then_closes():
    tc = FauxAlpaca()
    res = executer(tc, Proposition("NVDA", "Sell", "VENTE", 40, 200.0), REEL, qty_detenue=40)
    assert res.statut == "envoyé" and tc.fermetures and tc.lectures >= 3


def test_refused_sale_puts_the_stop_back():
    tc = FauxAlpaca(vente_refusee=True)
    p = Proposition("NVDA", "Sell", "VENTE", 40, 200.0, stop_actuel=180.0, objectif_actuel=230.0)
    with pytest.raises(RuntimeError):
        executer(tc, p, REEL, qty_detenue=40)
    remis = tc.envoyes[-1]
    assert remis.stop_loss.stop_price == 180.0 and remis.take_profit.limit_price == 230.0 and remis.qty == 40


def test_partial_sale_protects_the_remainder():
    tc = FauxAlpaca()
    p = Proposition("NVDA", "Underweight", "VENTE", 20, 200.0, stop=192.31, objectif=230.0)
    res = executer(tc, p, REEL, qty_detenue=40)
    assert res.statut == "envoyé" and tc.envoyes[-1].qty == 20 and tc.envoyes[-1].stop_loss.stop_price == 192.31


@pytest.fixture
def alertes(monkeypatch):
    envoyees = []
    monkeypatch.setattr(execution.sante, "position_sans_stop", lambda t, d: envoyees.append(t))
    monkeypatch.setattr(execution.sante, "notifier", lambda *a, **k: envoyees.append(a[0]))
    return envoyees


def test_refused_sale_puts_back_the_stop_read_at_alpaca_when_the_journal_has_none(alertes):
    tc = FauxAlpaca(vente_refusee=True)
    with pytest.raises(RuntimeError):
        executer(tc, Proposition("NVDA", "Sell", "VENTE", 40, 200.0), REEL, qty_detenue=40)
    assert tc.envoyes[-1].stop_price == 180.0 and alertes == []


def test_cancellation_timeout_still_restores_the_stop(alertes, monkeypatch):
    tc = FauxAlpaca()
    tc.get_order_by_id = lambda oid: tc.stop          # l'annulation reste « pending_cancel »
    with pytest.raises(RuntimeError, match="annulation"):
        executer(tc, Proposition("NVDA", "Sell", "VENTE", 40, 200.0), REEL, qty_detenue=40)
    assert tc.envoyes and tc.envoyes[-1].stop_price == 180.0 and not tc.fermetures


def test_partial_sale_without_any_known_stop_raises_the_alarm(alertes):
    tc = FauxAlpaca()
    tc.stop.stop_price = None
    res = executer(tc, Proposition("NVDA", "Underweight", "VENTE", 20, 200.0), REEL, qty_detenue=40)
    assert res.statut == "envoyé" and "sans stop" in res.detail and alertes == ["NVDA"]


def test_missing_stop_is_put_back_by_the_trailing_stop(alertes):
    tc = FauxAlpaca()
    tc.stop.status = NS(value="canceled")             # plus aucun ordre ouvert
    res = execution.relever_stop(tc, "NVDA", 107.0, 40, None, REEL)
    assert res.statut == "envoyé" and tc.envoyes[-1].stop_price == 107.0
    assert alertes == ["NVDA : stop manquant reposé"]


class FauxCrypto:
    """Achat crypto exécuté en partie en 30 s, puis le reste annulé."""

    def __init__(self):
        self.envoyes = []
        self.achat = NS(id="achat-1", status=NS(value="partially_filled"), filled_qty="0.4")

    def submit_order(self, o):
        self.envoyes.append(o)
        return self.achat if len(self.envoyes) == 1 else NS(id="stop-1")

    def get_order_by_id(self, oid):
        return self.achat

    def cancel_order_by_id(self, oid):
        self.achat.status = NS(value="canceled")

    def get_orders(self, req):
        return []

    def get_open_position(self, symbol):
        return NS(qty="0.4")


def test_partially_filled_crypto_buy_gets_its_stop_and_keeps_a_raised_one():
    tc = FauxCrypto()
    p = Proposition("BTC/USD", "Buy", "ACHAT", 1.0, 70_000.0, stop=66_000.0, objectif=76_000.0, stop_actuel=68_000.0)
    res = executer(tc, p, REEL)
    assert res.statut == "envoyé" and "en partie" in res.detail
    assert tc.envoyes[-1].qty == 0.4 and tc.envoyes[-1].stop_price == 68_000.0   # jamais sous le stop déjà relevé
