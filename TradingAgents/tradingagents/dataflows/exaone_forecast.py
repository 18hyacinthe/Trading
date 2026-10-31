"""EXAONE Forecast (LG AI Research) probabilistic price forecast for one ticker.

The model only sees closes up to and including the analysis date, so no
future data leaks into the forecast and backtests stay point-in-time.
Runs on CPU; the 202M-parameter Finance checkpoint downloads on first use.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, timedelta
from functools import lru_cache

import numpy as np
import pandas as pd
import yfinance as yf

CONTEXT_DAYS = 512


@dataclass
class Forecast:
    ticker: str
    as_of: str
    horizon: int
    last_price: float
    median: float            # prix médian prévu à l'horizon
    q05: float               # pire cas raisonnable (5 %)
    q10: float
    q90: float
    q95: float               # meilleur cas raisonnable (95 %)
    prob_up: float           # probabilité que le prix finisse au-dessus du dernier prix
    median_path: list[float]
    q10_path: list[float] = field(default_factory=list)
    q90_path: list[float] = field(default_factory=list)

    @property
    def expected_return(self) -> float:
        return self.median / self.last_price - 1

    @property
    def band_width(self) -> float:
        """Largeur de la fourchette 10-90 % en % du prix : plus c'est étroit, plus le modèle est confiant."""
        return (self.q90 - self.q10) / self.last_price

    def to_report(self) -> str:
        pct = lambda x: f"{x / self.last_price - 1:+.1%}"  # noqa: E731
        return (
            f"EXAONE Forecast, {self.ticker} au {self.as_of}, horizon {self.horizon} jours de bourse\n"
            f"- Dernier prix : {self.last_price:,.2f}\n"
            f"- Médiane prévue : {self.median:,.2f} ({pct(self.median)})\n"
            f"- Fourchette 80 % (q10-q90) : {self.q10:,.2f} à {self.q90:,.2f} "
            f"({pct(self.q10)} / {pct(self.q90)})\n"
            f"- Extrêmes 90 % (q05-q95) : {self.q05:,.2f} à {self.q95:,.2f} "
            f"({pct(self.q05)} / {pct(self.q95)})\n"
            f"- Probabilité de hausse : {self.prob_up:.0%}\n"
            f"- Largeur de la fourchette 80 % : {self.band_width:.1%} du prix"
        )


def yahoo_symbol(ticker: str) -> str:
    """BTC/USD (format Alpaca) -> BTC-USD (format Yahoo)."""
    return ticker.replace("/", "-")


def load_closes(ticker: str, as_of: date) -> pd.Series:
    """Clôtures journalières jusqu'à as_of inclus, sur ~2,5 ans."""
    start = as_of - timedelta(days=int(CONTEXT_DAYS * 1.6) + 30)
    df = yf.download(
        yahoo_symbol(ticker), start=start.isoformat(),
        end=(as_of + timedelta(days=1)).isoformat(),
        interval="1d", auto_adjust=True, progress=False,
    )
    if df is None or df.empty:
        raise ValueError(f"Aucun prix trouvé pour {ticker}")
    closes = df["Close"]
    if isinstance(closes, pd.DataFrame):
        closes = closes.iloc[:, 0]
    closes = closes.dropna()
    closes = closes[closes.index.date <= as_of]
    return closes.tail(CONTEXT_DAYS)


@lru_cache(maxsize=1)
def _model():
    from exaone_forecast.finance import from_pretrained

    return from_pretrained(device="cpu")


def _interp_cdf_at(levels: np.ndarray, values: np.ndarray, x: float) -> float:
    """P(prix final <= x) en interpolant entre les quantiles."""
    order = np.argsort(values)
    v, lv = values[order], levels[order]
    if x <= v[0]:
        return float(lv[0])
    if x >= v[-1]:
        return float(lv[-1])
    return float(np.interp(x, v, lv))


def forecast(ticker: str, as_of: date | None = None, horizon: int = 5) -> Forecast:
    as_of = as_of or date.today()
    closes = load_closes(ticker, as_of)
    series = closes.to_numpy(dtype=np.float64)

    fc = _model()
    q = np.asarray(fc.predict(series, horizon=horizon))  # (1, n_quantiles, horizon)
    q = q.reshape(-1, q.shape[-2], q.shape[-1])[0]
    levels = np.asarray(fc.quantiles, dtype=np.float64)

    final = q[:, -1]  # distribution du prix au dernier jour de l'horizon
    at = lambda lvl: float(np.interp(lvl, levels, final))  # noqa: E731
    last = float(series[-1])
    path = lambda lvl: [float(np.interp(lvl, levels, q[:, h])) for h in range(horizon)]  # noqa: E731
    median_path = path(0.5)

    return Forecast(
        ticker=ticker,
        as_of=closes.index[-1].date().isoformat(),
        horizon=horizon,
        last_price=last,
        median=at(0.5),
        q05=at(0.05),
        q10=at(0.10),
        q90=at(0.90),
        q95=at(0.95),
        prob_up=1 - _interp_cdf_at(levels, final, last),
        median_path=median_path,
        q10_path=path(0.10),
        q90_path=path(0.90),
    )
