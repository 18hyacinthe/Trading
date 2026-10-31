"""Vérifie la configuration sans jamais afficher les clés.

    python -m robot.verifier
"""

from __future__ import annotations

import os
from pathlib import Path

from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parent.parent
load_dotenv(ROOT / ".env")


def present(name: str) -> str:
    v = os.getenv(name, "").strip()
    return f"OK ({len(v)} caractères)" if v else "MANQUANTE"


def main() -> None:
    print("Clés")
    for k in ("ANTHROPIC_API_KEY", "ALPACA_API_KEY", "ALPACA_SECRET_KEY"):
        print(f"  {k:<20} {present(k)}")
    print("\nOptionnelles")
    for k in ("FRED_API_KEY", "SEC_EDGAR_USER_AGENT"):
        print(f"  {k:<20} {present(k)}")
    print("\nRéglages")
    for k in ("MODE", "DRY_RUN", "TICKERS", "VARIANTE", "MAX_POSITION_PCT",
              "MAX_POSITIONS", "MAX_PERTE_JOUR_PCT", "ARRET_URGENCE",
              "RISQUE_PAR_TRADE_PCT", "RATIO_GAIN_RISQUE_MIN", "FORECAST_HORIZON"):
        print(f"  {k:<30} {os.getenv(k, '(non réglé)')}")

    if os.getenv("TRADINGAGENTS_TEMPERATURE"):
        print("\nATTENTION : TRADINGAGENTS_TEMPERATURE est réglé, l'API Claude va refuser les appels.")
    if os.getenv("MODE", "paper").strip().lower() != "paper":
        print("\nATTENTION : MODE n'est pas 'paper'.")

    if os.getenv("ALPACA_API_KEY") and os.getenv("ALPACA_SECRET_KEY"):
        try:
            from alpaca.trading.client import TradingClient

            acct = TradingClient(os.environ["ALPACA_API_KEY"], os.environ["ALPACA_SECRET_KEY"],
                                 paper=True).get_account()
            print(f"\nAlpaca Paper connecté : capital {float(acct.equity):,.2f} $, statut {acct.status}")
        except Exception as exc:  # message clair plutôt qu'une trace
            print(f"\nAlpaca : connexion impossible ({exc.__class__.__name__}: {exc})")


if __name__ == "__main__":
    main()
