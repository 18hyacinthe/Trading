from alpaca.trading.enums import OrderClass, OrderSide, TimeInForce

from robot.execution import _achat, _protection, _stop_vente
from robot.risque import Proposition


def test_stock_buy_is_a_bracket_with_stop_and_target():
    o = _achat(Proposition("NVDA", "Buy", "ACHAT", 48, 204.64, stop=192.314, objectif=219.919))
    assert o.order_class == OrderClass.BRACKET
    assert o.stop_loss.stop_price == 192.31 and o.take_profit.limit_price == 219.92
    assert o.time_in_force == TimeInForce.GTC


def test_crypto_buy_is_a_simple_gtc_order():
    o = _achat(Proposition("BTC/USD", "Buy", "ACHAT", 0.12, 77_000, stop=72_378, objectif=80_025))
    assert o.order_class is None and o.time_in_force == TimeInForce.GTC and o.side == OrderSide.BUY


def test_crypto_stop_is_a_stop_limit_three_percent_below():
    o = _stop_vente("BTC/USD", 0.1197, 72_378.0)
    assert o.stop_price == 72_378.0 and o.limit_price == 70_206.66


def test_stock_remainder_gets_linked_stop_and_target():
    o = _protection("NVDA", 20, 192.31, 219.92)
    assert o.order_class == OrderClass.OCO and o.side == OrderSide.SELL
    assert o.stop_loss.stop_price == 192.31 and o.take_profit.limit_price == 219.92


def test_crypto_remainder_gets_a_stop_only():
    assert _protection("BTC/USD", 0.05, 72_000, 80_000).order_class is None


def test_sub_dollar_prices_keep_their_decimals():
    o = _stop_vente("SHIB/USD", 1_000_000, 0.0000123)
    assert o.stop_price == 0.000012 and o.stop_price > 0
