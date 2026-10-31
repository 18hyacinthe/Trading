from alpaca.trading.enums import OrderClass, OrderSide, TimeInForce

from robot.execution import _achat, _stop_vente
from robot.risque import Proposition


def test_stock_buy_is_a_bracket_with_stop_and_target():
    o = _achat(Proposition("NVDA", "Buy", "ACHAT", 48, 204.64, stop=192.314, objectif=219.919))
    assert o.order_class == OrderClass.BRACKET
    assert o.stop_loss.stop_price == 192.31 and o.take_profit.limit_price == 219.92
    assert o.time_in_force == TimeInForce.GTC


def test_crypto_buy_is_a_simple_gtc_order():
    o = _achat(Proposition("BTC/USD", "Buy", "ACHAT", 0.12, 77_000, stop=72_378, objectif=80_025))
    assert o.order_class is None and o.time_in_force == TimeInForce.GTC and o.side == OrderSide.BUY


def test_crypto_stop_is_a_stop_limit_one_percent_below():
    o = _stop_vente("BTC/USD", 0.1197, 72_378.0)
    assert o.stop_price == 72_378.0 and o.limit_price == 71_654.22
