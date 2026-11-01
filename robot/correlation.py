"""Corrélation d'un achat avec le portefeuille : deux lignes qui bougent ensemble sont un seul pari, deux fois plus gros.

Coefficient de Pearson des rendements journaliers sur les 60 dernières séances communes (clôtures Yahoo).
"""

from __future__ import annotations

import math
from datetime import date, timedelta

import pandas as pd

SEANCES = 60
SEANCES_MIN = 30   # en dessous, la corrélation n'est pas fiable : elle n'est pas calculée


def correlations(cours: pd.DataFrame, ticker: str) -> dict[str, float]:
    """Corrélation de `ticker` avec chaque autre colonne, sur les séances communes les plus récentes."""
    rendements = cours.pct_change(fill_method=None).dropna(how="any").tail(SEANCES)
    if ticker not in rendements or len(rendements) < SEANCES_MIN:
        return {}
    return {t: float(rendements[ticker].corr(rendements[t])) for t in rendements.columns if t != ticker}


def _telecharger(tickers: list[str]) -> pd.DataFrame:
    import yfinance as yf

    debut = (date.today() - timedelta(days=SEANCES * 2 + 30)).isoformat()
    df = yf.download([t.replace("/", "-") for t in tickers], start=debut, interval="1d",
                     auto_adjust=True, progress=False)["Close"]
    if isinstance(df, pd.Series):
        df = df.to_frame()
    return df.rename(columns={t.replace("/", "-"): t for t in tickers})


def plus_correle(ticker: str, portefeuille: set[str], telecharger=_telecharger) -> tuple[str, float] | None:
    """La position la plus corrélée à `ticker` et son coefficient, ou None (portefeuille vide, données insuffisantes)."""
    autres = sorted(portefeuille - {ticker})
    if not autres:
        return None
    c = correlations(telecharger([ticker, *autres]), ticker)
    c = {t: v for t, v in c.items() if not math.isnan(v)}  # NaN : série constante ou absente
    if not c:
        return None
    t = max(c, key=c.get)
    return t, c[t]
