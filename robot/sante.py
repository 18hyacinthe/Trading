"""Santé du robot : battement de cœur, notifications sur le téléphone, diagnostic pour le tableau de bord.

- Chaque réveil du planificateur (toutes les 30 min) est noté dans resultats/etat/sante.json.
- NTFY_TOPIC : notifications poussées sur le téléphone par ntfy (application gratuite, sans compte) :
  ordres envoyés, stops et objectifs touchés, erreurs, robot muet.
- HEALTHCHECK_URL : surveillance externe (healthchecks.io ou équivalent). Le robot l'appelle à chaque réveil ;
  si l'appel n'arrive plus (PC éteint, sans internet, planificateur arrêté), c'est le service qui prévient.
  C'est la seule alerte qui marche quand le PC lui-même est hors service.

Aucune de ces fonctions ne lève d'exception : une notification ratée ne doit jamais arrêter le robot.
"""

from __future__ import annotations

import json
import logging
import os
import re
import subprocess
import urllib.request
from datetime import UTC, datetime, timedelta

from robot.config import ROOT

log = logging.getLogger("robot")
ETAT = ROOT / "resultats" / "etat" / "sante.json"
TACHE = "Robot Trading EXAONE"
INTERVALLE = timedelta(minutes=30)       # réveils du planificateur
RETARD = timedelta(minutes=70)           # deux réveils manqués, plus une marge
PASSAGE_MAX = timedelta(hours=2, minutes=10)  # limite d'exécution de la tâche planifiée, plus une marge
RAPPEL_ERREUR = timedelta(hours=6)       # une même erreur n'est renotifiée qu'au bout de 6 h
RAPPEL_SANS_STOP = timedelta(hours=2)    # position sans stop : rappel urgent toutes les 2 h tant que ça dure
SANS_FENETRE = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def _lire() -> dict:
    try:
        return json.loads(ETAT.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _ecrire(etat: dict) -> None:
    ETAT.parent.mkdir(parents=True, exist_ok=True)
    tmp = ETAT.with_suffix(".tmp")
    tmp.write_text(json.dumps(etat, ensure_ascii=False, indent=1), encoding="utf-8")
    os.replace(tmp, ETAT)


def _maintenant() -> datetime:
    return datetime.now(UTC)


# --- Notifications --------------------------------------------------------------

def notifier(titre: str, message: str, priorite: str = "default", tags: tuple[str, ...] = ()) -> bool:
    """Notification ntfy (priorités : min, low, default, high, urgent). Sans NTFY_TOPIC : rien, sans erreur."""
    sujet = os.getenv("NTFY_TOPIC", "").strip()
    if not sujet:
        return False
    serveur = os.getenv("NTFY_SERVEUR", "https://ntfy.sh").strip().rstrip("/")
    corps = {"topic": sujet, "title": titre, "message": message, "priority": {"min": 1, "low": 2, "default": 3,
             "high": 4, "urgent": 5}.get(priorite, 3), "tags": list(tags)}
    try:
        req = urllib.request.Request(serveur, data=json.dumps(corps).encode(), method="POST",
                                     headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=10):
            return True
    except Exception as exc:  # noqa: BLE001
        log.warning("Notification non envoyée (%s) : %s", exc.__class__.__name__, titre)
        return False


def position_sans_stop(ticker: str, detail: str) -> None:
    """Le cas le plus grave : une position ouverte sans ordre stop chez Alpaca."""
    log.error("%s : POSITION SANS STOP · %s", ticker, detail)
    etat = _lire()
    rappels = etat.setdefault("sans_stop", {})
    dernier = datetime.fromisoformat(rappels[ticker]) if ticker in rappels else None
    if dernier and _maintenant() - dernier < RAPPEL_SANS_STOP:
        return
    notifier(f"{ticker} : position sans stop", f"{detail}. Pose un stop sur Alpaca ou ferme la position.",
             "urgent", ("rotating_light",))
    rappels[ticker] = _maintenant().isoformat()
    _ecrire(etat)


def battement(echec: bool = False, resume: str = "") -> bool:
    """Signal à la surveillance externe : succès, ou /fail. Sans HEALTHCHECK_URL : rien."""
    url = os.getenv("HEALTHCHECK_URL", "").strip().rstrip("/")
    if not url:
        return False
    try:
        req = urllib.request.Request(url + ("/fail" if echec else ""), data=resume.encode()[:10_000], method="POST")
        with urllib.request.urlopen(req, timeout=10):
            return True
    except Exception as exc:  # noqa: BLE001
        log.warning("Surveillance externe injoignable (%s)", exc.__class__.__name__)
        return False


# --- Réveils du robot -----------------------------------------------------------

class CompteurErreurs(logging.Handler):
    """Compte les erreurs écrites dans le log pendant un réveil, et garde les dernières."""

    def __init__(self) -> None:
        super().__init__(logging.ERROR)
        self.messages: list[str] = []

    def emit(self, record: logging.LogRecord) -> None:
        texte = record.getMessage()
        if record.exc_info and record.exc_info[1] is not None:
            exc = record.exc_info[1]
            texte += f" ({exc.__class__.__name__}: {exc})"
        self.messages.append(texte[:300])


def debut_reveil() -> None:
    etat = _lire()
    etat["debut"] = _maintenant().isoformat()
    _ecrire(etat)


def fin_reveil(erreurs: list[str], plantage: str | None = None) -> None:
    """Note la fin du réveil, prévient la surveillance externe, notifie une erreur nouvelle (ou rappelée après 6 h)."""
    etat = _lire()
    maintenant = _maintenant()
    if plantage:
        erreurs = [*erreurs, plantage]
    etat.update(fin=maintenant.isoformat(), erreurs=erreurs[-10:],
                statut="erreur" if plantage else (f"{len(erreurs)} erreur(s)" if erreurs else "ok"))
    battement(bool(erreurs), "\n".join(erreurs) or "ok")
    if erreurs:
        signature = erreurs[-1][:120]
        derniere = etat.get("erreur_notifiee", {})
        ancienne = datetime.fromisoformat(derniere["quand"]) if derniere.get("quand") else None
        if derniere.get("signature") != signature or not ancienne or maintenant - ancienne > RAPPEL_ERREUR:
            notifier("Robot : erreur" if not plantage else "Robot : plantage",
                     f"{len(erreurs)} erreur(s) pendant le réveil de {maintenant.astimezone():%H:%M}. "
                     f"Dernière : {erreurs[-1]}", "high", ("warning",))
            etat["erreur_notifiee"] = {"signature": signature, "quand": maintenant.isoformat()}
    else:
        etat.pop("erreur_notifiee", None)
    _ecrire(etat)


def etat_reveils(maintenant: datetime | None = None) -> dict:
    """Dernier réveil, dernière fin, statut, et ce qui cloche (en retard, passage interrompu)."""
    maintenant = maintenant or _maintenant()
    etat = _lire()
    debut = datetime.fromisoformat(etat["debut"]) if etat.get("debut") else None
    fin = datetime.fromisoformat(etat["fin"]) if etat.get("fin") else None
    en_cours = bool(debut and (not fin or fin < debut))
    probleme = None
    if not debut:
        pass                     # tout premier réveil pas encore arrivé : rien d'anormal
    elif en_cours and maintenant - debut > PASSAGE_MAX:
        probleme = f"réveil commencé à {debut.astimezone():%d/%m %H:%M} jamais terminé (PC éteint ou processus tué)"
    elif not en_cours and maintenant - debut > RETARD:   # un long passage bloque les réveils suivants (normal)
        probleme = f"aucun réveil depuis {_duree(maintenant - debut)}"
    return {"debut": etat.get("debut"), "fin": etat.get("fin"), "statut": etat.get("statut"),
            "erreurs": etat.get("erreurs", []), "en_cours": en_cours, "probleme": probleme}


def _duree(d: timedelta) -> str:
    minutes = int(d.total_seconds() // 60)
    if minutes < 120:
        return f"{minutes} min"
    heures = minutes // 60
    return f"{heures} h" if heures < 48 else f"{heures // 24} j"


# --- Diagnostic du PC (pour le tableau de bord) ------------------------------------

def _tache() -> dict:
    """Mode d'ouverture de session et dernier résultat de la tâche planifiée."""
    script = (f"$t = Get-ScheduledTask -TaskName '{TACHE}' -ErrorAction SilentlyContinue; if ($t) {{ "
              f"$i = $t | Get-ScheduledTaskInfo; @{{ session = [string]$t.Principal.LogonType; "
              f"resultat = $i.LastTaskResult; relance = [int]$t.Settings.RestartCount }} | ConvertTo-Json }}")
    try:
        res = subprocess.run(["powershell", "-NoProfile", "-Command", script], capture_output=True, text=True,
                             timeout=20, creationflags=SANS_FENETRE)
        return json.loads(res.stdout) if res.stdout.strip() else {}
    except Exception:  # noqa: BLE001
        return {}


def _alimentation() -> dict:
    """Mise en veille automatique et minuteries de réveil (secteur, batterie), en minutes et booléens."""
    sortie = {}
    for cle, reglage in (("veille", "STANDBYIDLE"), ("reveil", "RTCWAKE")):
        try:
            res = subprocess.run(["powercfg", "/query", "SCHEME_CURRENT", "SUB_SLEEP", reglage], capture_output=True,
                                 text=True, timeout=10, creationflags=SANS_FENETRE)
            valeurs = [int(x, 16) for x in re.findall(r":\s*0x([0-9a-fA-F]+)\s*$", res.stdout, re.MULTILINE)]
            if len(valeurs) >= 2:
                sortie[cle] = valeurs[-2:]   # les deux dernières : secteur, puis batterie
        except Exception:  # noqa: BLE001
            pass
    return sortie


def diagnostic(planificateur: bool, arret_urgence: bool) -> list[dict]:
    """Les points de contrôle, du plus grave au moins grave : nom, niveau (ok, alerte, erreur), détail."""
    points = []
    reveils = etat_reveils()
    if planificateur and not arret_urgence:
        if reveils["probleme"]:
            points.append({"nom": "Réveils du robot", "niveau": "erreur", "detail": reveils["probleme"]})
        elif not reveils["debut"]:
            points.append({"nom": "Réveils du robot", "niveau": "alerte",
                           "detail": "premier réveil attendu (toutes les 30 min, à l'heure et à la demie)"})
        else:
            quand = datetime.fromisoformat(reveils["debut"]).astimezone()
            points.append({"nom": "Réveils du robot", "niveau": "ok",
                           "detail": "passage en cours" if reveils["en_cours"] else f"dernier à {quand:%H:%M}"})
        if reveils["erreurs"]:
            points.append({"nom": "Dernier réveil", "niveau": "alerte", "detail": reveils["erreurs"][-1]})

    tache = _tache() if planificateur else {}
    if tache:
        if tache.get("session") == "Interactive":
            points.append({"nom": "Après un redémarrage", "niveau": "alerte",
                           "detail": "le robot attend l'ouverture de ta session Windows (Windows Update, coupure) ; "
                                     "planificateur.ps1 -SansSession, en administrateur, le fait tourner sans"})
        else:
            points.append({"nom": "Après un redémarrage", "niveau": "ok", "detail": "tourne sans session ouverte"})

    alim = _alimentation()
    veille, reveil = alim.get("veille"), alim.get("reveil")
    if veille and reveil:
        if any(veille) and not all(reveil):
            points.append({"nom": "Mise en veille", "niveau": "erreur",
                           "detail": f"le PC s'endort après {max(veille) // 60} min et les minuteries de réveil sont "
                                     "désactivées : le robot ne se réveillera pas"})
        elif any(veille):
            points.append({"nom": "Mise en veille", "niveau": "alerte",
                           "detail": f"le PC s'endort après {max(veille) // 60} min ; le réveil par la tâche dépend "
                                     "du matériel"})
        else:
            points.append({"nom": "Mise en veille", "niveau": "ok", "detail": "jamais"})

    points.append({"nom": "Notifications", "niveau": "ok" if os.getenv("NTFY_TOPIC", "").strip() else "alerte",
                   "detail": "ntfy actif" if os.getenv("NTFY_TOPIC", "").strip() else "NTFY_TOPIC vide dans .env"})
    points.append({"nom": "Surveillance externe",
                   "niveau": "ok" if os.getenv("HEALTHCHECK_URL", "").strip() else "alerte",
                   "detail": "active" if os.getenv("HEALTHCHECK_URL", "").strip()
                   else "HEALTHCHECK_URL vide : PC éteint ou sans internet, personne n'est prévenu"})
    ordre = {"erreur": 0, "alerte": 1, "ok": 2}
    return sorted(points, key=lambda p: ordre[p["niveau"]])
