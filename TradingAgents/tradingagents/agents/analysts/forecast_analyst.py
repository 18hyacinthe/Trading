"""Quant Forecast Analyst: reads an EXAONE Forecast quantile forecast and explains it.

The numbers come from the model, not the LLM: the forecast runs first and its
figures open the report verbatim, so no agent downstream reads a price level
the model did not produce. The LLM only interprets them for the debate.
"""

from datetime import datetime

from langchain_core.messages import AIMessage

from tradingagents.agents.context import get_instrument_context_from_state, get_language_instruction
from tradingagents.dataflows.config import get_config


def create_forecast_analyst(llm):
    def forecast_analyst_node(state):
        ticker = state["company_of_interest"]
        trade_date = datetime.strptime(state["trade_date"], "%Y-%m-%d").date()
        horizon = int(get_config().get("forecast_horizon", 5))

        try:
            from tradingagents.dataflows.exaone_forecast import CONTEXT_DAYS, forecast

            fc = forecast(ticker, trade_date, horizon)
        except Exception as exc:  # a missing forecast must not stop the run
            report = f"(EXAONE Forecast unavailable for {ticker} on {trade_date}: {exc})"
            return {"messages": [AIMessage(content=report)], "forecast_report": report}

        prompt = f"""You are a quantitative analyst. Below is a probabilistic price forecast from EXAONE Forecast, a time-series foundation model that reads only the last {CONTEXT_DAYS} daily closes. It knows nothing about news, earnings or fundamentals: it extrapolates the statistical behaviour of the price series.

{get_instrument_context_from_state(state)}

{fc.to_report()}

Write a short report (under 250 words) for the research and risk teams:
1. Direction and strength of the signal: expected move against the width of the 80 % band, and the probability of a rise. A probability between 45 % and 55 %, or an expected move small next to the band, is no signal.
2. Risk levels the model implies: a protective stop near the 5 % or 10 % quantile and a target near the 90 % quantile, as absolute prices, with the reward-to-risk ratio they give.
3. What the band width says about expected volatility over the horizon.
4. Limits: a statistical extrapolation that other analysts must confirm or contradict.
Use only the numbers above; do not invent any. Give no rating, recommendation or transaction proposal (no "**Rating**:" or "FINAL TRANSACTION PROPOSAL:" line): the trader decides.""" + get_language_instruction()

        response = llm.invoke(prompt)
        report = f"### EXAONE Forecast (model output)\n\n{fc.to_report()}\n\n### Interpretation\n\n{response.content}"
        return {"messages": [AIMessage(content=report)], "forecast_report": report}

    return forecast_analyst_node
