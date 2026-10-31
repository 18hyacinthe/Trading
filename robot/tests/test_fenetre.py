from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

from robot.robot_du_jour import groupes_a_traiter

T = datetime(2026, 11, 2, 19, 30, tzinfo=UTC)  # lundi, 14 h 30 à New York


def horloge(ouvert: bool, minutes_avant_cloture: float):
    return SimpleNamespace(is_open=ouvert, timestamp=T, next_close=T + timedelta(minutes=minutes_avant_cloture))


def test_trading_day_runs_stocks_and_crypto_in_the_last_hour():
    assert groupes_a_traiter(horloge(True, 60), T) == {"actions", "crypto"}


def test_trading_day_outside_the_window_does_nothing():
    assert groupes_a_traiter(horloge(True, 180), T) == set()
    assert groupes_a_traiter(horloge(True, 10), T) == set()


def test_closed_market_runs_crypto_only_in_the_evening_utc():
    assert groupes_a_traiter(horloge(False, 0), T) == {"crypto"}
    assert groupes_a_traiter(horloge(False, 0), T.replace(hour=10)) == set()
