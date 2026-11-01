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


def _horloge(ouvert, maintenant, prochaine_ouverture, prochaine_cloture):
    return SimpleNamespace(is_open=ouvert, timestamp=maintenant, next_open=prochaine_ouverture,
                           next_close=prochaine_cloture)


# samedi 31 octobre 2026 ; lundi 2 novembre : ouverture 14 h 30 UTC, clôture 21 h 00 UTC
SAM = datetime(2026, 10, 31, 5, 56, tzinfo=UTC)
LUN_OUV, LUN_CLO = datetime(2026, 11, 2, 14, 30, tzinfo=UTC), datetime(2026, 11, 2, 21, 0, tzinfo=UTC)


def test_saturday_morning_next_run_is_crypto_this_evening():
    from robot.robot_du_jour import prochain_passage
    quand, pour = prochain_passage(_horloge(False, SAM, LUN_OUV, LUN_CLO), SAM, False, False, True)
    assert (quand, pour) == (datetime(2026, 10, 31, 19, 0, tzinfo=UTC), "crypto")


def test_after_saturday_crypto_the_next_run_is_sunday_evening():
    from robot.robot_du_jour import prochain_passage
    t = SAM.replace(hour=20)
    quand, _ = prochain_passage(_horloge(False, t, LUN_OUV, LUN_CLO), t, False, True, True)
    assert quand == datetime(2026, 11, 1, 19, 0, tzinfo=UTC)


def test_sunday_night_next_run_is_monday_before_the_close():
    from robot.robot_du_jour import prochain_passage
    t = datetime(2026, 11, 1, 21, 30, tzinfo=UTC)
    quand, pour = prochain_passage(_horloge(False, t, LUN_OUV, LUN_CLO), t, False, True, True)
    assert (quand, pour) == (datetime(2026, 11, 2, 19, 45, tzinfo=UTC), "actions et crypto")


def test_without_crypto_saturday_waits_for_monday():
    from robot.robot_du_jour import prochain_passage
    quand, pour = prochain_passage(_horloge(False, SAM, LUN_OUV, LUN_CLO), SAM, False, False, False)
    assert (quand, pour) == (datetime(2026, 11, 2, 19, 45, tzinfo=UTC), "actions")


def test_after_midnight_utc_saturday_crypto_does_not_hide_sunday_evening():
    # dimanche 00 h 08 UTC = samedi soir à New York : la crypto « faite » est celle de samedi
    from robot.robot_du_jour import prochain_passage
    t = datetime(2026, 11, 1, 0, 8, tzinfo=UTC)
    quand, pour = prochain_passage(_horloge(False, t, LUN_OUV, LUN_CLO), t, False, True, True)
    assert (quand, pour) == (datetime(2026, 11, 1, 19, 0, tzinfo=UTC), "crypto")
