# Robot de trading TradingAgents × EXAONE Forecast

Un robot qui analyse chaque jour une liste d'actions et de cryptos, décide d'acheter, de garder ou de vendre, et passe les ordres **tout seul sur un compte test Alpaca** (argent fictif).

- **Le cerveau** : [TradingAgents](https://github.com/TauricResearch/TradingAgents), une équipe d'agents IA Claude (analystes, débat haussier/baissier, trader, équipe risque, gérant de portefeuille).
- **Le quant** : [EXAONE Forecast](https://github.com/LGAI-Research/EXAONE-Forecast) de LG AI Research, qui tourne sur ton PC et prévoit le prix avec des probabilités.
- **Le gardien** : des règles en code (taille, stop, limites) qui ont toujours le dernier mot sur l'IA.

> Outil de recherche personnel. Ce n'est pas un conseil d'investissement, et aucun profit n'est garanti. Le compte test sert justement à mesurer, sans risque, si le robot fait mieux qu'« acheter et garder ».

---

## Sommaire

1. [Comment le robot fonctionne](#1-comment-le-robot-fonctionne)
2. [Où voir les résultats](#2-où-voir-les-résultats)
3. [Démarrage : ce que tu lances toi-même](#3-démarrage--ce-que-tu-lances-toi-même)
4. [Toutes les commandes](#4-toutes-les-commandes)
5. [Les réglages du fichier `.env`](#5-les-réglages-du-fichier-env)
6. [Comment une décision devient un ordre](#6-comment-une-décision-devient-un-ordre)
7. [Lancement automatique](#7-lancement-automatique)
8. [Coûts](#8-coûts)
9. [Sécurité](#9-sécurité)
10. [Dépannage](#10-dépannage)
11. [Organisation des fichiers](#11-organisation-des-fichiers)
12. [Modifications apportées à TradingAgents](#12-modifications-apportées-à-tradingagents)

---

## 1. Comment le robot fonctionne

Chaque jour de bourse, environ une heure avant la clôture de New York, pour chaque ticker :

```
1. Données       prix sur 2 ans, news, résultats financiers, macro (FRED)
2. EXAONE        prévision à 5 jours : médiane, fourchettes, probabilité de hausse      (ton PC, gratuit)
3. Analystes     Market, News, Fundamentals, Quant EXAONE                              (Claude Haiku)
4. Débat         chercheur haussier contre chercheur baissier, puis Research Manager   (Haiku + Opus)
5. Trader        proposition d'ordre, stop calé sur les quantiles EXAONE               (Haiku)
6. Risque        3 agents (agressif, neutre, prudent), puis Portfolio Manager           (Haiku + Opus)
                 → note finale : Buy / Overweight / Hold / Underweight / Sell
7. Ordre chiffré la note devient une quantité, un stop et un objectif                  (code)
8. Garde-fous    8 contrôles ; un seul en échec bloque l'ordre                          (code)
9. Alpaca        ordre envoyé au compte test (ou seulement affiché si DRY_RUN=true)
10. Historique   décision notée dans la base SQLite, ordres et solde recopiés d'Alpaca
```

La crypto (BTC/USD, ETH/USD) est analysée en même temps que les actions, et aussi les jours sans bourse (week-ends, jours fériés), entre 19 h et 21 h UTC.

---

## 2. Où voir les résultats

### Le tableau de bord en temps réel

**Double-clic sur `tableau_de_bord.bat`.** Il s'ouvre tout seul dans ton navigateur à l'adresse **http://127.0.0.1:8080**. Laisse la fenêtre noire ouverte tant que tu l'utilises, et ferme-la pour l'arrêter.

En ligne de commande : `.\.venv\Scripts\python.exe -m robot.web`

**Ton rôle : démarrer et arrêter.** Tout le reste est automatique : analyses, décisions, ordres avec stop et objectif, prise de profit.

| Contrôle (en haut) | Effet |
|---|---|
| **Démarrer** | Installe le lancement automatique s'il manque (`planificateur.ps1`) et met `ARRET_URGENCE=false`. Le robot passe ensuite chaque jour de bourse avant la clôture de New York. |
| **Arrêter** | Met `ARRET_URGENCE=true` et interrompt un passage en cours. Les stops et objectifs déjà posés chez Alpaca restent actifs. |
| **SIMULATION / ORDRES ACTIFS** | Clique sur la pastille pour basculer `DRY_RUN`. Une confirmation est demandée à chaque fois. |

**Deux vues** (boutons en haut à droite) :
- **Simple** (par défaut) : le solde, le profit total et du jour, la comparaison avec « acheter et garder », la courbe du compte, les positions et les dernières décisions. C'est tout ce qu'il faut pour suivre.
- **Complète** : le terminal de trading, avec graphique, watchlist, console des agents, onglets.

**Le menu ⚙ (Affichage)** :
- **Console du robot à droite du graphique ou en bas.**
- **Masquer les panneaux** : watchlist, console, cartes prévision et décision, onglets, volumes, légende.
- **Plein écran.**

Le bouton ⤢ agrandit le graphique seul (Échap pour revenir). Tes choix sont gardés dans ton navigateur. La page s'adapte aux écrans de PC, de tablette et de téléphone.

| Zone | Ce qu'elle montre | Rafraîchie toutes les |
|---|---|---|
| **Barre du haut** | Capital, gain du jour et depuis le début, cash, coût API du mois, état du marché de New York (avec compte à rebours), mode SIMULATION ou ORDRES ACTIFS | 5 s |
| **Graphique** | Chandeliers en 5 min, 15 min, 1 h ou 1 jour, volumes, EMA 9 et 21, **cône de prévision EXAONE** (en vue 1 jour) ou ses niveaux q10, médiane et q90 (en intraday), stop et objectif de la position, flèches ▲▼ des ordres exécutés, ● des décisions du robot | 15 s, dernière bougie toutes les 3 s |
| **Watchlist** | Tes tickers et des repères du marché (SPY, QQQ, GLD), avec le dernier cours qui clignote vert ou rouge. Clique sur une ligne pour changer de graphique. | 3 s |
| **Prévision EXAONE** | Probabilité de hausse, médiane, fourchettes. Calculée sur ton PC : gratuit. | une fois par jour et par ticker |
| **Dernière décision** | Note de l'équipe, action, stop et objectif, raisons, lien vers le rapport complet des agents | 15 s |
| **Console du robot** | Le passage en direct : quel ticker, quelle étape, **barre de progression de chaque agent** (analystes, débat, trader, risque, Portfolio Manager), et le journal du jour | 2 s |
| **Onglets** | Positions (gain latent, stop, objectif) · Décisions (clique sur une ligne pour voir les raisons et les garde-fous) · Performance (robot contre SPY) | 5 à 15 s |

Le bouton **« Analyser maintenant »** lance le robot sur le ticker affiché. C'est **le seul élément payant** (≈ 0,22 $) : une confirmation est demandée avant le lancement, avec le coût et l'état de `DRY_RUN`.

Tout le reste ne lit que des données gratuites : Alpaca (compte, ordres, cours IEX), le journal et EXAONE.

### L'historique (base SQLite)

Tout est gardé dans **`resultats\robot.db`**, un seul fichier, sur ton PC uniquement (jamais envoyé sur GitHub). Il survit à une remise à zéro du compte Alpaca.

| Table | Contenu |
|---|---|
| `passages` | Chaque passage du robot : début, fin, tickers, mode, coût total |
| `decisions` | Chaque décision : note, prévision EXAONE (quantiles, probabilité de hausse), action, quantité, stop, objectif, garde-fous, rapport, coût |
| `ordres` | Tous les ordres Alpaca recopiés en local, avec les stops et objectifs des brackets |
| `soldes` | Une photo du compte par jour, avec le cours du SPY pour comparer |
| `positions` | L'état des positions à chaque photo |
| `verifs` | Ce qui s'est vraiment passé 5 jours de bourse après chaque prévision EXAONE |

**Mise à jour :**
- à chaque passage du robot ;
- toutes les 5 minutes tant que le tableau de bord est ouvert.

C'est gratuit : seuls Alpaca et Yahoo sont lus.

**L'onglet Historique** (et le bloc Historique de la vue simple) affiche :
- le profit par mois ;
- le gain réalisé et latent par ticker ;
- le bilan des décisions ;
- **si EXAONE avait raison** : pourcentage de bonnes directions, et part des prix finaux tombés dans la fourchette 80 % (idéalement 80 %).

### Les autres endroits

| Quoi | Où | Comment l'ouvrir |
|---|---|---|
| **Résumé statique** (sans serveur) | `resultats\tableau_de_bord.html` | Double-clic. Régénéré à chaque passage du robot. |
| **Rapport complet d'une analyse** : chaque agent, le débat, la décision argumentée | `resultats\reports\<TICKER>_<date>\complete_report.html` | Double-clic. Le lien est aussi dans le journal (colonne `rapport`). |
| **Historique complet** (base SQLite) : passages, décisions, ordres, soldes, positions, vérification des prévisions | `resultats\robot.db` | Onglet **Historique** du tableau de bord, ou n'importe quel outil SQLite (ex. DB Browser for SQLite) |
| **Copie de secours des décisions**, lisible au Bloc-notes | `resultats\journal.jsonl` | Bloc-notes |
| **Ce que le robot a fait aujourd'hui** | `resultats\logs\<date>.log` | Bloc-notes |
| **Ton compte test** : ordres, positions, historique | https://app.alpaca.markets (choisis « Paper Trading ») | Navigateur |

Pour régénérer le tableau de bord à la main, sans aucun coût :

```powershell
.\.venv\Scripts\python.exe -m robot.tableau_de_bord
```

> TradingAgents n'a pas d'interface web. Il a un affichage en direct dans le terminal (voir `tradingagents` dans les commandes) et produit le rapport HTML ci-dessus.

---

## 3. Démarrage : ce que tu lances toi-même

Toutes les commandes se tapent dans **PowerShell, depuis le dossier `Trading`** :

```powershell
cd C:\Users\Kossivi\Documents\Trading
```

### Installation sur un nouveau PC (depuis GitHub)

Il faut Windows, Python 3.11 et Git.

```powershell
git clone https://github.com/18hyacinthe/Trading.git
cd Trading
powershell -ExecutionPolicy Bypass -File .\installer.ps1
copy .env.example .env
notepad .env
```

Dans `notepad .env`, colle tes clés (Anthropic, Alpaca Paper, FRED).

Le dossier `TradingAgents\` contient TradingAgents v0.7.1 avec les modifications EXAONE déjà appliquées. Ces modifications sont aussi disponibles seules dans `patches\tradingagents-exaone-forecast.patch`, pour les réappliquer sur une version plus récente de TradingAgents. Sur le PC d'origine, l'historique git de TradingAgents est conservé dans `.git-tradingagents\`, qui n'est pas envoyé sur GitHub.

### Étape A : vérifier que tout est prêt (gratuit)

```powershell
.\.venv\Scripts\python.exe -m robot.verifier
```

Tu dois voir les clés « OK », `MODE paper`, `DRY_RUN true` et « Alpaca Paper connecté ».

### Étape B : un premier passage complet, en simulation (environ 1,10 $ pour 5 tickers)

```powershell
.\.venv\Scripts\python.exe -m robot.robot_du_jour --forcer
```

- `--forcer` fait tourner le robot tout de suite, sans attendre sa fenêtre horaire.
- Avec `DRY_RUN=true`, **aucun ordre n'est envoyé** : le robot affiche ce qu'il aurait fait.
- Compte environ 4 minutes par ticker. Pour essayer sur un seul ticker (≈ 0,22 $) :

```powershell
.\.venv\Scripts\python.exe -m robot.robot_du_jour --forcer --tickers NVDA
```

Pour suivre le passage en direct, ouvre le tableau de bord avec un double-clic sur `tableau_de_bord.bat` (http://127.0.0.1:8080).

### Étape C : démarrer le robot

Le plus simple : dans le tableau de bord, clique sur **Démarrer**. Ou en ligne de commande :

```powershell
powershell -ExecutionPolicy Bypass -File .\planificateur.ps1
```

Laisse `DRY_RUN=true` **2 ou 3 jours** et regarde chaque soir le tableau de bord : les décisions sont-elles logiques ? Les quantités raisonnables ?

### Étape D : passer aux vrais ordres sur le compte test

Dans `.env`, remplace `DRY_RUN=true` par `DRY_RUN=false`. Le robot passe alors ses ordres sur Alpaca Paper (toujours de l'argent fictif). Laisse-le tourner **au moins 2 à 3 mois** avant de juger : quelques semaines de gains ou de pertes ne prouvent rien.

---

## 4. Toutes les commandes

Toutes se lancent depuis le dossier `Trading`, précédées de `.\.venv\Scripts\python.exe -m`.

| Commande | Ce qu'elle fait | Coût API Claude |
|---|---|---|
| `robot.verifier` | Vérifie les clés (sans les afficher), les réglages et la connexion Alpaca | gratuit |
| `robot.forecast NVDA` | Prévision EXAONE seule. Options : `--date 2026-10-30`, `--horizon 10` | gratuit |
| `robot.decider NVDA --note Buy` | Montre l'ordre que le robot passerait pour une note donnée à la main, garde-fous compris. N'envoie rien. | gratuit |
| `robot.decider NVDA --analyser` | Pareil, mais la note vient d'une vraie analyse TradingAgents. N'envoie rien. | ≈ 0,22 $ |
| `robot.robot_du_jour` | Le passage quotidien. Ne travaille que dans sa fenêtre horaire, une fois par jour. C'est ce que lance le Planificateur. | ≈ 0,22 $ par ticker |
| `robot.robot_du_jour --forcer` | Passage immédiat, hors fenêtre. Option : `--tickers NVDA,BTC/USD` | ≈ 0,22 $ par ticker |
| `robot.web` | **Tableau de bord en temps réel** sur http://127.0.0.1:8080 (ou double-clic sur `tableau_de_bord.bat`) | gratuit, sauf le bouton « Analyser » |
| `robot.tableau_de_bord` | Régénère le résumé statique `resultats\tableau_de_bord.html` | gratuit |
| `robot.premier_run NVDA --date 2026-10-30` | Analyse TradingAgents seule, avec le détail du coût | ≈ 0,22 $ |
| `pytest robot/tests -q` | Tests automatiques du robot (règles, garde-fous, ordres, fenêtre horaire) | gratuit |

L'interface terminal de TradingAgents (questions interactives, agents en direct) :

```powershell
.\.venv\Scripts\tradingagents.exe
```

---

## 5. Les réglages du fichier `.env`

Ouvre `.env` avec le Bloc-notes. Une modification est prise en compte au passage suivant du robot.

### Clés

| Réglage | Rôle | Obligatoire |
|---|---|---|
| `ANTHROPIC_API_KEY` | Accès à Claude | oui |
| `ALPACA_API_KEY`, `ALPACA_SECRET_KEY` | Compte Alpaca **Paper** | oui |
| `FRED_API_KEY` | Données macro de la Fed (taux, inflation, chômage) pour l'analyste News | non, mais conseillé |
| `SEC_EDGAR_USER_AGENT` | Nom et e-mail de contact demandés par la SEC pour ses données financières. Exemple : `Prenom Nom prenom@exemple.com` | non, mais conseillé |

### Fonctionnement

| Réglage | Valeur actuelle | Effet |
|---|---|---|
| `MODE` | `paper` | Seule valeur acceptée : le robot refuse de se connecter à un compte réel |
| `DRY_RUN` | `true` | `true` : affiche les ordres sans les envoyer. `false` : envoie au compte test |
| `ARRET_URGENCE` | `false` | `true` : le robot ne fait plus rien du tout |
| `TICKERS` | `AAPL,NVDA,MSFT,BTC/USD,ETH/USD` | Les tickers suivis. Crypto au format `XXX/USD` |
| `VARIANTE` | `economique` | `economique` = Haiku + Opus (≈ 0,22 $ par ticker). `equilibree` = Sonnet + Opus (plus cher, raisonnement plus fin) |
| `FORECAST_HORIZON` | `5` | Nombre de jours de bourse prévus par EXAONE |

### Limites de risque

| Réglage | Valeur actuelle | Effet |
|---|---|---|
| `MAX_POSITION_PCT` | `10` | Une ligne ne dépasse jamais 10 % du capital |
| `MAX_POSITIONS` | `5` | 5 positions ouvertes au maximum |
| `MAX_PERTE_JOUR_PCT` | `3` | Si le compte perd 3 % dans la journée : plus aucun achat ce jour-là (les ventes restent possibles) |
| `RISQUE_PAR_TRADE_PCT` | `1` | Si le stop est touché, la perte est d'environ 1 % du capital |
| `RATIO_GAIN_RISQUE_MIN` | `1.0` | Pas d'achat si le gain visé (jusqu'à l'objectif) est plus petit que la perte possible (jusqu'au stop) |

Les lignes `TRADINGAGENTS_*` règlent TradingAgents lui-même (langue des rapports, effort de raisonnement). **Ne règle jamais `TRADINGAGENTS_TEMPERATURE`** : l'API Claude le refuse désormais.

---

## 6. Comment une décision devient un ordre

### La note donne la direction

| Note finale | Action du robot |
|---|---|
| **Buy** | Achète jusqu'à 100 % du plafond par ligne |
| **Overweight** | Achète jusqu'à 60 % du plafond |
| **Hold**, ou note illisible (`REVIEW`) | Ne touche à rien |
| **Underweight** | Vend la moitié de la position, et remet un stop sur le reste |
| **Sell** | Ferme toute la position |

Le robot **ne vend jamais à découvert** : une note baissière sans position ne fait rien.

### EXAONE donne les niveaux et peut freiner

- **Stop-loss** au quantile 10 % de la prévision (sous la zone de bruit), **objectif** au quantile 90 %.
- Probabilité de hausse **≥ 55 %** : taille pleine. **Entre 45 et 55 %** : taille réduite d'un quart. **Sous 45 %** : pas d'achat.
- Ratio gain/risque sous `RATIO_GAIN_RISQUE_MIN` : pas d'achat.

### La taille

C'est la plus petite de ces deux limites :
- le plafond : capital × `MAX_POSITION_PCT` × conviction de la note × accord EXAONE ;
- la taille qui ne fait perdre que `RISQUE_PAR_TRADE_PCT` du capital si le stop est touché.

Exemple réel (NVDA, 30/10/2026, compte de 100 000 $) : note Buy, prix 204,64 $, stop 192,31 $, objectif 219,92 $, ratio 1,24 → **48 actions ≈ 9 823 $**.

### Les 8 garde-fous

1. Compte test uniquement (`MODE=paper`).
2. Arrêt d'urgence désactivé.
3. Bourse de New York ouverte, pour les ordres sur actions. Un ordre passé bourse fermée partirait à l'ouverture, au prix du « gap », sur l'analyse de la veille. La crypto n'est pas concernée.
4. Perte du jour sous `MAX_PERTE_JOUR_PCT`.
5. Nombre de positions ≤ `MAX_POSITIONS`, achats en attente compris.
6. Ligne ≤ `MAX_POSITION_PCT` du capital, achats en attente compris.
7. Cash suffisant, moins les achats déjà en attente. Le robot **n'utilise jamais l'effet de levier**, même si Alpaca propose 4 fois le capital.
8. Stop-loss défini, strictement entre 0 et le prix.

Les ventes ne passent que par les contrôles 1 à 3, puisqu'elles réduisent toujours le risque.

D'autres sécurités sont dans le code :
- **Un seul passage à la fois** sur le PC (verrou), et **pas de double analyse** d'un ticker le même jour : un ticker analysé avec le bouton n'est pas repayé au passage automatique.
- **Prix d'entrée en direct** (Alpaca) : stop et objectif EXAONE sont recalés sur le prix réel, au lieu de la clôture de la veille.

### Comment les ordres partent chez Alpaca

- **Actions** : ordre « bracket ». L'achat, le stop et l'objectif partent ensemble, et Alpaca les surveille en continu, même PC éteint.
- **Crypto** : Alpaca n'accepte pas de bracket. Le robot achète, puis pose un **stop-limit** de vente (qui vend jusqu'à 3 % sous le stop). L'**objectif** est contrôlé par le robot à chaque passage : s'il est atteint, il vend sans même lancer d'analyse. Un achat crypto non exécuté en 30 secondes est annulé, pour ne jamais rester sans stop.
- **Une position n'est jamais laissée sans protection.**
  - Avant une vente, le robot annule les stops et objectifs puis **attend qu'Alpaca confirme l'annulation**.
  - Si la vente échoue quand même, **le stop est reposé**.
  - Après une vente partielle (Underweight), le reste reçoit un nouveau stop, avec l'ancien objectif lié en « OCO » pour les actions : le premier touché annule l'autre.

---

## 7. Lancement automatique

`planificateur.ps1` crée la tâche **« Robot Trading EXAONE »** dans le Planificateur de tâches Windows :

- elle lance `lancer_robot.bat` **toutes les 30 minutes** ;
- le robot vérifie l'horloge de la bourse auprès d'Alpaca et ne travaille que **dans sa fenêtre**, entre 75 et 20 minutes avant la clôture de New York (en général entre 20 h 45 et 21 h 40, heure de Paris), **une seule fois par jour** ;
- en dehors de sa fenêtre, il s'arrête aussitôt, sans rien consommer ;
- les changements d'heure et les jours fériés sont gérés automatiquement grâce à l'horloge Alpaca.

**Conditions :** le PC doit être **allumé ou en veille** (la tâche peut le réveiller) et ta **session Windows ouverte**. S'il est éteint pendant la fenêtre, le passage du jour est sauté. Les stops et objectifs des actions restent quand même actifs chez Alpaca.

| Pour… | Faire |
|---|---|
| Installer | `powershell -ExecutionPolicy Bypass -File .\planificateur.ps1` |
| Vérifier | Menu Démarrer → « Planificateur de tâches » → Bibliothèque → « Robot Trading EXAONE » |
| Suspendre | `ARRET_URGENCE=true` dans `.env` (le plus simple) |
| Supprimer | `powershell -ExecutionPolicy Bypass -File .\planificateur.ps1 -Supprimer` |

Ce que fait chaque déclenchement est noté dans `resultats\logs\planificateur.log`.

---

## 8. Coûts

| Poste | Coût |
|---|---|
| Une analyse (variante économique) | ≈ 0,22 $, mesuré sur de vrais runs (≈ 150 000 tokens Haiku et 18 000 tokens Opus) |
| 5 tickers chaque jour de bourse, plus la crypto le week-end | ≈ 1,10 $ par jour, soit ≈ 25 $ par mois |
| Variante équilibrée (Sonnet + Opus) | à mesurer, plusieurs fois plus cher |
| EXAONE Forecast, Alpaca Paper, FRED | gratuits |

Le tableau de bord affiche le coût réel du mois et le total. Conseil : fixe une limite de dépense mensuelle dans ta console Anthropic (Settings → Limits).

---

## 9. Sécurité

- **Ne partage jamais `.env`** et ne colle jamais une clé dans une conversation. Si une clé fuit, régénère-la (console Anthropic ou tableau de bord Alpaca).
- Active la **double authentification (MFA)** sur Alpaca et Anthropic.
- **Arrêt d'urgence** : `ARRET_URGENCE=true` dans `.env`. Pour couper aussi les ordres déjà posés chez Alpaca, annule-les depuis app.alpaca.markets.
- Le robot ne parle **qu'au compte Paper** : la connexion est refusée si `MODE` n'est pas `paper`.
- Le serveur MCP d'Alpaca (trader en discutant avec Claude Desktop) n'est pas utilisé ici : il passerait des ordres sans nos garde-fous. Si tu l'installes, utilise-le pour consulter le compte, pas pour passer des ordres pendant le test.

---

## 10. Dépannage

| Symptôme | Cause probable et solution |
|---|---|
| `robot.verifier` affiche une clé MANQUANTE | Ligne absente ou mal écrite dans `.env` : pas d'espace autour du `=`, pas de guillemets |
| « Alpaca : connexion impossible » | Clés Paper incorrectes, ou clés du compte réel au lieu du compte Paper |
| Note `REVIEW (erreur : …)` dans le journal | L'analyse a échoué pour ce ticker (réseau, Yahoo indisponible…). Le robot n'a rien fait et a continué avec les autres. Le détail est dans `resultats\logs\<date>.log`. |
| `Vendor 'yfinance' unavailable … JSONDecodeError` | Yahoo Finance a répondu de travers sur un appel. TradingAgents réessaie ou passe à une autre source. Sans gravité si l'analyse se termine. |
| `You are sending unauthenticated requests to the HF Hub` | Simple avertissement au téléchargement d'EXAONE. Sans gravité. |
| Le robot ne s'est pas lancé aujourd'hui | PC éteint pendant la fenêtre, session fermée, ou `ARRET_URGENCE=true`. Regarde `resultats\logs\planificateur.log`. |
| Je veux relancer un passage déjà fait aujourd'hui | `robot.robot_du_jour --forcer`, ou supprime le fichier `resultats\etat\dernier_passage_actions.txt` |
| Réinstaller les dépendances | `powershell -ExecutionPolicy Bypass -File .\installer.ps1` |

---

## 11. Organisation des fichiers

```
Trading\
├── .env                     tes clés et réglages (secret)
├── README.md                ce document
├── installer.ps1            installe les dépendances dans .venv
├── planificateur.ps1        installe / supprime le lancement automatique
├── lancer_robot.bat         ce que lance le Planificateur
├── tableau_de_bord.bat      ouvre le tableau de bord en temps réel
├── demo-projet.html         page de présentation du projet
├── .venv\                   environnement Python 3.11
├── TradingAgents\           TradingAgents v0.7.1, branche exaone-forecast
├── robot\                   le code du robot
│   ├── config.py            lecture des réglages du .env
│   ├── analyse.py           fait noter un ticker par TradingAgents, mesure le coût
│   ├── risque.py            note + prévision → ordre chiffré
│   ├── garde_fous.py        les 8 contrôles avant tout envoi
│   ├── execution.py         envoi des ordres à Alpaca (bracket, stop crypto, ventes)
│   ├── compte.py            lecture du compte Alpaca Paper (positions, achats en attente, bourse ouverte)
│   ├── marche.py            prix en direct chez Alpaca
│   ├── db.py                base SQLite : historique, synchro Alpaca, statistiques
│   ├── journal.py           écrit chaque décision dans la base (et en copie dans journal.jsonl)
│   ├── robot_du_jour.py     le passage quotidien complet
│   ├── tableau_de_bord.py   génère le résumé statique HTML
│   ├── progression.py       avancement en direct du passage et des agents
│   ├── web\                 tableau de bord en temps réel (serveur FastAPI + page)
│   ├── decider.py           simulation d'un ordre (outil)
│   ├── forecast.py          prévision EXAONE seule (outil)
│   ├── verifier.py          vérification de la configuration (outil)
│   ├── premier_run.py       analyse seule avec le détail du coût (outil)
│   ├── test_claude.py       test minimal de la clé Anthropic (outil)
│   └── tests\               tests automatiques
└── resultats\
    ├── tableau_de_bord.html
    ├── robot.db             historique complet (SQLite)
    ├── journal.jsonl        copie de secours des décisions
    ├── reports\             rapports complets de chaque analyse
    ├── logs\                ce que le robot a fait, jour par jour
    └── etat\                marque des passages déjà faits
```

---

## 12. Modifications apportées à TradingAgents

Toutes sur la branche `exaone-forecast` du dossier `TradingAgents\` (non commitées pour l'instant). Pour les voir : `git -C TradingAgents status`, puis `git -C TradingAgents diff`.

| Fichier | Modification |
|---|---|
| `tradingagents/dataflows/exaone_forecast.py` | Nouveau : prévision EXAONE à une date donnée, sans fuite de données futures |
| `tradingagents/agents/analysts/forecast_analyst.py` | Nouveau : l'analyste Quant. Les chiffres viennent du modèle, le LLM ne fait que les interpréter |
| `graph/analyst_execution.py`, `graph/setup.py`, `agents/__init__.py` | Analyste `forecast` ajouté au graphe |
| `agents/state.py`, `graph/propagation.py`, `graph/trading_graph.py`, `reporting.py` | Nouveau champ `forecast_report`, présent dans les logs et les rapports |
| `agents/researchers/*`, `agents/risk_mgmt/*` | Les chercheurs et les 3 agents risque lisent la prévision |
| `agents/trader/trader.py` | Le Trader cale son stop par rapport aux quantiles |
| `default_config.py` | Réglage `forecast_horizon` (`TRADINGAGENTS_FORECAST_HORIZON`) |
| `llm_clients/anthropic_client.py` | Sorties structurées en mode `json_schema` : le mode « outil forcé » est refusé par Opus 5.5 |

Les 1 407 tests de TradingAgents passent avec ces modifications.

### Licences

- TradingAgents : Apache 2.0.
- Le code d'EXAONE Forecast est sous licence BSD-3, mais ses **poids sont non commerciaux** (EXAONE AI Model License 1.2 – NC). Usage personnel de recherche uniquement.
