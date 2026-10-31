"""python -m robot.web [--port 8080] [--sans-navigateur]"""

import argparse

from robot.web.serveur import demarrer

a = argparse.ArgumentParser()
a.add_argument("--port", type=int, default=8080)
a.add_argument("--sans-navigateur", action="store_true")
args = a.parse_args()
print(f"Tableau de bord : http://127.0.0.1:{args.port}  (Ctrl+C pour arrêter)")
demarrer(args.port, ouvrir=not args.sans_navigateur)
