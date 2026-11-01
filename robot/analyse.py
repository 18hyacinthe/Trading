"""Fait noter un ticker par TradingAgents (Claude + analyste Quant EXAONE) et mesure le coût."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from pathlib import Path

from langchain_core.callbacks import get_usage_metadata_callback
from tradingagents.dataflows.exaone_forecast import yahoo_symbol
from tradingagents.default_config import build_default_config
from tradingagents.graph.trading_graph import TradingAgentsGraph

from robot.config import PRIX, ROOT, Reglages
from robot.progression import SuiviAgents
from robot.risque import est_crypto

ANALYSTES = ("market", "news", "fundamentals", "forecast")
# la crypto n'a ni bilan ni compte de résultat : l'analyste fondamental n'y trouve rien (appel payé pour rien)
ANALYSTES_CRYPTO = ("market", "news", "forecast")



@dataclass
class Analyse:
    note: str
    cout_usd: float
    rapport: str


def cout(usage: dict) -> float:
    total = 0.0
    for modele, u in usage.items():
        p_in, p_out = next((p for k, p in PRIX.items() if modele.startswith(k)), (0, 0))
        total += u.get("input_tokens", 0) / 1e6 * p_in + u.get("output_tokens", 0) / 1e6 * p_out
    return total


def noter(ticker: str, jour: date, r: Reglages) -> Analyse:
    cfg = build_default_config()
    cfg["quick_think_llm"], cfg["deep_think_llm"] = r.modeles
    cfg["forecast_horizon"] = r.forecast_horizon
    cfg["results_dir"] = str(ROOT / "resultats")
    ta = TradingAgentsGraph(selected_analysts=ANALYSTES_CRYPTO if est_crypto(ticker) else ANALYSTES, config=cfg)
    ta.graph_callbacks = [SuiviAgents()]  # tout le graphe : outils, agents, décisions, pour la console en direct
    # TradingAgents lit les données sur Yahoo, qui écrit BTC-USD là où Alpaca écrit BTC/USD
    symbole = yahoo_symbol(ticker)
    with get_usage_metadata_callback() as cb:
        state, note = ta.propagate(symbole, jour.isoformat(),
                                   asset_type="crypto" if est_crypto(ticker) else "stock")
    sortie = Path(ta.save_reports(state, symbole))  # chemin de complete_report.md
    dossier = sortie if sortie.is_dir() else sortie.parent
    return Analyse(note=note, cout_usd=cout(cb.usage_metadata), rapport=str(dossier / "complete_report.html"))
