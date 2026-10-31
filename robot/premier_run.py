"""Premier run complet de TradingAgents avec Claude, avec le coût réel mesuré.

    python -m robot.premier_run NVDA --date 2026-10-30
"""

from __future__ import annotations

import argparse
import time
from pathlib import Path

from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parent.parent
load_dotenv(ROOT / ".env")

from langchain_core.callbacks import get_usage_metadata_callback  # noqa: E402
from tradingagents.default_config import build_default_config  # noqa: E402
from tradingagents.graph.trading_graph import TradingAgentsGraph  # noqa: E402

# $ par million de tokens (entrée, sortie)
PRICES = {
    "claude-haiku-5-5": (0.10, 0.50),
    "claude-sonnet-5-5": (2.00, 10.00),
    "claude-opus-5-5": (4.00, 20.00),
}


def cost_of(usage: dict) -> float:
    total = 0.0
    for model, u in usage.items():
        price_in, price_out = next((p for k, p in PRICES.items() if model.startswith(k)), (0, 0))
        total += u.get("input_tokens", 0) / 1e6 * price_in + u.get("output_tokens", 0) / 1e6 * price_out
    return total


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("ticker")
    p.add_argument("--date", required=True)
    p.add_argument("--analysts", default="market,news,fundamentals,forecast")
    a = p.parse_args()

    config = build_default_config()
    config["results_dir"] = str(ROOT / "resultats")
    asset_type = "crypto" if "/" in a.ticker or a.ticker.endswith("-USD") else "stock"

    ta = TradingAgentsGraph(selected_analysts=tuple(a.analysts.split(",")), config=config)
    print(f"Analyse {a.ticker} au {a.date} · quick={config['quick_think_llm']} · deep={config['deep_think_llm']}")
    t0 = time.time()
    with get_usage_metadata_callback() as cb:
        state, signal = ta.propagate(a.ticker, a.date, asset_type=asset_type)
    minutes = (time.time() - t0) / 60

    report_dir = ta.save_reports(state, a.ticker)
    print("\n" + "=" * 60)
    print(f"DÉCISION : {signal}")
    print("=" * 60)
    print((state.get("final_trade_decision") or "")[:3000])
    print("\n--- Coût et durée ---")
    for model, u in cb.usage_metadata.items():
        print(f"  {model:<22} {u.get('input_tokens', 0):>9,} in  {u.get('output_tokens', 0):>8,} out")
    print(f"  Coût estimé : {cost_of(cb.usage_metadata):.3f} $ · durée : {minutes:.1f} min")
    print(f"  Rapport complet : {report_dir}")


if __name__ == "__main__":
    main()
