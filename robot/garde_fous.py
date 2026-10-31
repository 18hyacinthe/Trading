"""Garde-fous : le dernier mot avant l'envoi d'un ordre.

L'IA propose, ces règles décident. Elles ne lisent que les réglages du .env,
le compte et l'ordre proposé : rien de ce qu'écrit un LLM ne peut les contourner.
"""

from __future__ import annotations

from dataclasses import dataclass

from robot.config import Reglages
from robot.risque import Compte, Proposition

# Marge pour les arrondis de prix entre l'analyse et l'envoi
TOLERANCE = 1.02


@dataclass(frozen=True)
class Controle:
    nom: str
    ok: bool
    detail: str


def verifier(p: Proposition, compte: Compte, r: Reglages) -> list[Controle]:
    c = [
        Controle("Compte test uniquement", r.mode == "paper", f"MODE={r.mode}"),
        Controle("Arrêt d'urgence désactivé", not r.arret_urgence, f"ARRET_URGENCE={r.arret_urgence}"),
    ]
    if p.action != "ACHAT":
        # Vendre réduit toujours le risque : seuls les deux contrôles ci-dessus s'appliquent.
        return c

    apres = (compte.positions[p.ticker].valeur if p.ticker in compte.positions else 0.0) + p.montant
    nouvelle = p.ticker not in compte.positions
    nb = len(compte.positions) + (1 if nouvelle else 0)
    plafond = compte.capital * r.max_position_pct / 100
    c += [
        Controle("Perte du jour sous la limite", compte.perte_jour_pct < r.max_perte_jour_pct,
                 f"{compte.perte_jour_pct:.2f} % < {r.max_perte_jour_pct:g} %"),
        Controle("Nombre de positions", nb <= r.max_positions, f"{nb} ≤ {r.max_positions}"),
        Controle("Taille de la ligne", apres <= plafond * TOLERANCE,
                 f"{apres:,.0f} $ ≤ {plafond:,.0f} $ ({r.max_position_pct:g} % du capital)"),
        Controle("Pouvoir d'achat suffisant", p.montant <= compte.pouvoir_achat,
                 f"{p.montant:,.0f} $ ≤ {compte.pouvoir_achat:,.0f} $"),
        Controle("Stop-loss défini", p.stop is not None and p.stop < p.prix_ref,
                 f"stop {p.stop} sous le prix {p.prix_ref:.2f}"),
    ]
    return c


def autorise(controles: list[Controle]) -> bool:
    return all(x.ok for x in controles)
