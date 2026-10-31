"""Prévision EXAONE Forecast pour un ticker, à une date donnée.

Le cœur est dans tradingagents/dataflows/exaone_forecast.py, partagé avec
l'analyste Quant de TradingAgents.

Test rapide :
    python -m robot.forecast NVDA
    python -m robot.forecast BTC/USD --date 2026-10-15 --horizon 5
"""

from __future__ import annotations

import argparse
from datetime import datetime

from tradingagents.dataflows.exaone_forecast import Forecast, forecast  # noqa: F401


def main() -> None:
    p = argparse.ArgumentParser(description="Prévision EXAONE pour un ticker")
    p.add_argument("ticker")
    p.add_argument("--date", help="date d'analyse AAAA-MM-JJ (défaut : aujourd'hui)")
    p.add_argument("--horizon", type=int, default=5)
    a = p.parse_args()
    as_of = datetime.strptime(a.date, "%Y-%m-%d").date() if a.date else None
    print(forecast(a.ticker, as_of, a.horizon).to_report())


if __name__ == "__main__":
    main()
