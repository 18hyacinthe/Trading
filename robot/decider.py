"""Montre l'ordre que le robot passerait, sans rien envoyer.

    python -m robot.decider NVDA --note Overweight          # note donnée à la main, gratuit
    python -m robot.decider NVDA --date 2026-10-30 --analyser   # note par TradingAgents (~0,20 $)
"""

from __future__ import annotations

import argparse
from datetime import date, datetime

from robot import config
from robot.analyse import noter
from robot.compte import client, lire_compte
from robot.garde_fous import autorise, verifier
from robot.risque import Proposition, proposer
from tradingagents.dataflows.exaone_forecast import forecast


def afficher(p: Proposition, controles) -> None:
    print(f"\n=== {p.ticker} · note {p.note} → {p.action} ===")
    for raison in p.raisons:
        print(f"  · {raison}")
    if p.action != "RIEN":
        ligne = f"  Ordre : {p.action} {p.qty:g} {p.ticker} ≈ {p.montant:,.0f} $ (prix {p.prix_ref:,.2f})"
        if p.stop:
            ligne += f" · stop {p.stop:,.2f}"
        if p.objectif:
            ligne += f" · objectif {p.objectif:,.2f}"
        print(ligne)
        print("  Garde-fous :")
        for c in controles:
            print(f"    {'✓' if c.ok else '✗'} {c.nom} ({c.detail})")
        print("  → AUTORISÉ" if autorise(controles) else "  → BLOQUÉ par les garde-fous")


def main() -> None:
    a = argparse.ArgumentParser()
    a.add_argument("ticker")
    a.add_argument("--date", help="AAAA-MM-JJ (défaut : aujourd'hui)")
    a.add_argument("--note", choices=["Buy", "Overweight", "Hold", "Underweight", "Sell"])
    a.add_argument("--analyser", action="store_true", help="faire noter le ticker par TradingAgents")
    args = a.parse_args()
    if not args.note and not args.analyser:
        a.error("donne --note ou --analyser")

    r = config.charger()
    jour = datetime.strptime(args.date, "%Y-%m-%d").date() if args.date else date.today()
    compte = lire_compte(client(r), r)
    print(f"Compte : capital {compte.capital:,.2f} $ · pouvoir d'achat {compte.pouvoir_achat:,.2f} $ "
          f"· {len(compte.positions)} position(s) · perte du jour {compte.perte_jour_pct:.2f} %")

    fc = forecast(args.ticker, jour, r.forecast_horizon)
    print(fc.to_report())
    note = args.note or noter(args.ticker, jour, r).note
    p = proposer(args.ticker, note, fc, compte, r)
    afficher(p, verifier(p, compte, r))
    print("\n(Simulation : aucun ordre envoyé.)")


if __name__ == "__main__":
    main()
