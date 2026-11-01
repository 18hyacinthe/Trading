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

Chaque jour de bourse, environ une heure avant la clôture de New York, le robot commence par un crible (si `FILTRE=true`) :

```
0. Filtre        les 200 actions les plus échangées du jour + toutes les cryptos USD   (ton PC, gratuit, ≈ 2 min)
                 → exclus d'office : OTC, ETF à effet de levier ou inverses
                 → une prévision EXAONE par ticker, puis les seuils : prix ≥ 5 $, volume ≥ 20 M$,
                   hausse ≥ 60 %, médiane en hausse, gain/risque ≥ 1,5, fourchette non plate
                 → score = hausse médiane ÷ largeur de la fourchette 80 %
                 → retenus : les positions détenues (toujours réévaluées) + les 3 meilleurs scores
```

Puis, pour chaque ticker retenu :

```
1. Données       prix sur 2 ans, news, résultats financiers, macro (FRED)
2. EXAONE        prévision à 5 jours : médiane, fourchettes, probabilité de hausse      (ton PC, gratuit)
3. Analystes     Market, News, Fundamentals (actions seulement), Quant EXAONE          (Claude Haiku)
4. Débat         chercheur haussier contre chercheur baissier, puis Research Manager   (Haiku + Opus)
5. Trader        proposition d'ordre, stop calé sur les quantiles EXAONE               (Haiku)
6. Risque        3 agents (agressif, neutre, prudent), puis Portfolio Manager           (Haiku + Opus)
                 → note finale : Buy / Overweight / Hold / Underweight / Sell
7. Ordre chiffré la note devient une quantité, un stop et un objectif                  (code)
8. Garde-fous    9 contrôles ; un seul en échec bloque l'ordre                          (code)
9. Alpaca        ordre envoyé au compte test (ou seulement affiché si DRY_RUN=true)
10. Historique   décision notée dans la base SQLite, ordres et solde recopiés d'Alpaca
```

La crypto est analysée en même temps que les actions, et aussi les jours sans bourse (week-ends, jours fériés), entre 19 h et 21 h UTC.

Le résultat de chaque crible (chaque ticker, son score et la raison de son rejet) est gardé dans la base et visible dans l'onglet **Filtre** du tableau de bord. Avec `FILTRE=false`, le robot analyse seulement les `TICKERS`, comme avant.

---

## 2. Où voir les résultats

### Le tableau de bord en temps réel

**Double-clic sur `tableau_de_bord.bat`.** Il s'ouvre tout seul dans ton navigateur à l'adresse **http://127.0.0.1:8080**. Laisse la fenêtre noire ouverte tant que tu l'utilises, et ferme-la pour l'arrêter.

En ligne de commande : `.\.venv\Scripts\python.exe -m robot.web`

**Ton rôle : démarrer et arrêter.** Tout le reste est automatique : analyses, décisions, ordres avec stop et objectif, prise de profit.

| Contrôle (en haut) | Effet |
|---|---|
| **Démarrer** | Installe le lancement automatique s'il manque (`planificateur.ps1`) et met `ARRET_URGENCE=false`. Le robot passe ensuite chaque jour de bourse avant la clôture de New York. |
| **Arrêter** | Met `ARRET_URGENCE=true` et interrompt un passage en cours, jamais au milieu d'un ordre : si un ordre part ou qu'un stop est reposé, l'arrêt attend la fin (90 s au plus). Les stops et objectifs déjà posés chez Alpaca restent actifs. |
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

Tout le reste ne lit que des données gratuites : Alpaca (compte, ordres, cours IEX et SIP différé), le journal et EXAONE.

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

### Pourquoi ces valeurs

Elles suivent les règles classiques de gestion du risque. Elles ne garantissent aucun gain : elles visent une **espérance positive** et des **pertes contenues**, à vérifier sur la durée dans l'onglet Performance.

| Principe | Réglages | Effet |
|---|---|---|
| Perdre peu quand on se trompe | `RISQUE_PAR_TRADE_PCT=1` | Un stop touché coûte environ 1 % du capital ; 10 pertes d'affilée ≈ −10 % |
| Gagner plus qu'on ne risque | `RATIO_GAIN_RISQUE_MIN=1.5` | Rentable dès 40 % de trades gagnants |
| Ne trader que les signaux nets | `PROB_HAUSSE_MIN=0.60`, `CANDIDATS_MAX=3` | Moins de trades, de meilleure qualité, coût API maîtrisé |
| Chercher large | `UNIVERS_ACTIONS=200` | Plus d'occasions au même coût (le crible est gratuit) |
| Ne pas tout miser sur un pari | `MAX_POSITIONS=5`, `MAX_POSITION_PCT=10`, `CORRELATION_MAX=0.8` | 5 % de risque au pire, réparti sur des lignes qui ne bougent pas ensemble |
| Couper la journée qui tourne mal | `MAX_PERTE_JOUR_PCT=3` | Plus d'achat après −3 % dans la journée |
| Laisser courir les gains, couper les thèses échues | `STOP_SUIVEUR=true`, `SORTIE_HORIZON=true` | Les gains sont protégés dès 1 R ; une prévision périmée ne bloque pas le capital |

Une copie de ton ancien `.env` est gardée dans `.env.avant-reglages` (jamais envoyée sur GitHub).

### Clés

| Réglage | Rôle | Obligatoire |
|---|---|---|
| `ANTHROPIC_API_KEY` | Accès à Claude | oui |
| `ALPACA_API_KEY`, `ALPACA_SECRET_KEY` | Compte Alpaca **Paper** | oui |
| `FRED_API_KEY` | Données macro de la Fed (taux, inflation, chômage) pour l'analyste News | non, mais conseillé |
| `SEC_EDGAR_USER_AGENT` | Nom et e-mail de contact demandés par la SEC pour ses données financières. Exemple : `Prenom Nom prenom@exemple.com` | non, mais conseillé |

### Fonctionnement

| Réglage | Valeur conseillée | Effet |
|---|---|---|
| `MODE` | `paper` | Seule valeur acceptée : le robot refuse de se connecter à un compte réel |
| `DRY_RUN` | `true` | `true` : affiche les ordres sans les envoyer. `false` : envoie au compte test |
| `ARRET_URGENCE` | `false` | `true` : le robot ne fait plus rien du tout |
| `TICKERS` | `AAPL,NVDA,MSFT,BTC/USD,ETH/USD` | Les tickers suivis. Crypto au format `XXX/USD` |
| `VARIANTE` | `economique` | `economique` = Haiku + Opus (≈ 0,22 $ par ticker). `equilibree` = Sonnet + Opus (plus cher, raisonnement plus fin) |
| `FORECAST_HORIZON` | `5` | Nombre de jours de bourse prévus par EXAONE |

### Filtre EXAONE

| Réglage | Valeur conseillée | Effet |
|---|---|---|
| `FILTRE` | `true` | `true` : crible d'un large univers avant les analyses Claude. `false` : seuls les `TICKERS` sont analysés |
| `UNIVERS_ACTIONS` | `200` | Nombre d'actions les plus échangées du jour (classement Alpaca) passées au crible, en plus des cryptos USD et des `TICKERS` |
| `CANDIDATS_MAX` | `3` | Analyses Claude par passage, en plus des positions détenues (toujours réévaluées) |
| `PROB_HAUSSE_MIN` | `0.60` | Probabilité de hausse EXAONE minimale pour être candidat : seuls les signaux nets passent |
| `PRIX_MIN` | `5` | Prix minimal d'une action (pas de penny stocks) |
| `VOLUME_MIN_USD` | `20000000` | Volume du jour minimal, en dollars |

`RATIO_GAIN_RISQUE_MIN` (ci-dessous) sert aussi de seuil au filtre.

### Gestion des positions

| Réglage | Valeur conseillée | Effet |
|---|---|---|
| `SORTIE_HORIZON` | `true` | Vendre une position quand la prévision est échue (`FORECAST_HORIZON` jours) sans stop ni objectif touché |
| `STOP_SUIVEUR` | `true` | Relever le stop quand le gain atteint 1 R, puis le faire suivre le prix à 1 R |
| `CORRELATION_MAX` | `0.8` | 9e garde-fou : pas d'achat corrélé à plus de 0,8 avec une position détenue |

### Limites de risque

| Réglage | Valeur conseillée | Effet |
|---|---|---|
| `MAX_POSITION_PCT` | `10` | Une ligne ne dépasse jamais 10 % du capital |
| `MAX_POSITIONS` | `5` | 5 positions ouvertes au maximum |
| `MAX_PERTE_JOUR_PCT` | `3` | Si le compte perd 3 % dans la journée : plus aucun achat ce jour-là (les ventes restent possibles) |
| `RISQUE_PAR_TRADE_PCT` | `1` | Si le stop est touché, la perte est d'environ 1 % du capital |
| `RATIO_GAIN_RISQUE_MIN` | `1.5` | Pas d'achat si le gain visé (jusqu'à l'objectif) est inférieur à 1,5 fois la perte possible (jusqu'au stop). Avec 1,5, le robot est rentable dès 40 % de trades gagnants (1 ÷ (1 + 1,5)) ; avec 1,0, il en faudrait plus de 50 % |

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

**Une note ne décide jamais seule.** Elle vient d'un LLM : relancée, la même analyse peut donner une autre note (l'API Claude ne permet plus de fixer la température). Un achat exige donc l'accord d'EXAONE, qui est déterministe. Une note baissière qu'EXAONE contredit (hausse probable ≥ 55 %) est ramenée d'un cran : **Sell → vente de la moitié**, **Underweight → on garde**. Le stop reste en place dans tous les cas. Enfin, un ticker n'est analysé qu'une fois par jour : pas de seconde analyse qui pourrait contredire la première.

### EXAONE donne les niveaux et peut freiner

- **Stop-loss** au quantile 10 % de la prévision (sous la zone de bruit), **objectif** au quantile 90 %.
- Probabilité de hausse **≥ 55 %** : taille pleine. **Entre 45 et 55 %** : taille réduite d'un quart. **Sous 45 %** : pas d'achat.
- Ratio gain/risque sous `RATIO_GAIN_RISQUE_MIN` : pas d'achat.

### La taille

C'est la plus petite de ces deux limites :
- le plafond : capital × `MAX_POSITION_PCT` × conviction de la note × accord EXAONE ;
- la taille qui ne fait perdre que `RISQUE_PAR_TRADE_PCT` du capital si le stop est touché.

Exemple réel (NVDA, 30/10/2026, compte de 100 000 $) : note Buy, prix 204,64 $, stop 192,31 $, objectif 219,92 $, ratio 1,24 → **48 actions ≈ 9 823 $**.

### Les 9 garde-fous

1. Compte test uniquement (`MODE=paper`).
2. Arrêt d'urgence désactivé.
3. Bourse de New York ouverte, pour les ordres sur actions. Un ordre passé bourse fermée partirait à l'ouverture, au prix du « gap », sur l'analyse de la veille. La crypto n'est pas concernée.
4. Perte du jour sous `MAX_PERTE_JOUR_PCT`.
5. Nombre de positions ≤ `MAX_POSITIONS`, achats en attente compris.
6. Ligne ≤ `MAX_POSITION_PCT` du capital, achats en attente compris.
7. Cash suffisant, moins les achats déjà en attente. Le robot **n'utilise jamais l'effet de levier**, même si Alpaca propose 4 fois le capital.
8. Stop-loss défini, strictement entre 0 et le prix.
9. Corrélation avec le portefeuille ≤ `CORRELATION_MAX` : coefficient de Pearson des rendements journaliers sur 60 séances, face à chaque position détenue ou achat en attente. Deux lignes qui bougent ensemble (BTC et ETH : 0,89) sont un seul pari, deux fois plus gros. Si les données manquent, ce contrôle ne bloque pas : les 8 autres restent.

Les ventes ne passent que par les contrôles 1 à 3, puisqu'elles réduisent toujours le risque.

D'autres sécurités sont dans le code :
- **Un seul passage à la fois** sur le PC (verrou), et **pas de double analyse** d'un ticker le même jour : un ticker analysé avec le bouton n'est pas repayé au passage automatique.
- **Prix d'entrée en direct** (Alpaca) : stop et objectif EXAONE sont recalés sur le prix réel, au lieu de la clôture de la veille.

### La gestion des positions, à chaque réveil

Toutes les 30 minutes, avant toute analyse et gratuitement, le robot recopie les ordres Alpaca (stops et objectifs touchés), puis passe ses positions en revue :

- **Contrôle du stop** (toujours, à toute heure) : chaque position doit avoir un ordre stop ouvert chez Alpaca. S'il manque (refusé, annulé à la main, passage interrompu), il est reposé au dernier niveau connu et une notification part. Sans niveau connu sous le prix, c'est l'alerte urgente « position sans stop ».

Puis, actions bourse ouverte seulement, crypto à toute heure :

- **Sortie à l'horizon** (`SORTIE_HORIZON`) : la prévision EXAONE porte sur `FORECAST_HORIZON` jours. Passé ce délai sans que le stop ni l'objectif soit touché, la thèse est échue : la position est vendue. Jours de bourse pour les actions, jours calendaires pour la crypto.
- **Stop suiveur** (`STOP_SUIVEUR`) : dès que le gain atteint 1 R (le risque pris à l'achat, entre le prix d'entrée et le stop initial), le stop suit le prix à 1 R de distance, jamais sous le prix d'entrée. Il ne redescend jamais, même après une note Underweight ou un renfort. Il n'est déplacé que s'il monte d'au moins un quart de R (et 0,2 % du prix) : pas un ordre modifié, ni une notification, toutes les 30 minutes. L'ordre est modifié en place chez Alpaca ; s'il est refusé, la protection est reposée (stop + objectif), et l'ancien stop est remis si tout échoue.

Chaque vente ou stop relevé passe par les garde-fous, apparaît dans le fil du robot et dans le journal des décisions (action `AJUSTEMENT` pour un stop relevé). Une position vendue ainsi n'est pas réanalysée ce jour-là.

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

**Conditions :** le PC doit être **allumé** (ou en veille avec les minuteries de réveil autorisées) et ta **session Windows ouverte**, sauf avec `-SansSession`. S'il est éteint pendant la fenêtre, le passage du jour est sauté. Les stops et objectifs des actions restent quand même actifs chez Alpaca.

| Pour… | Faire |
|---|---|
| Installer | `powershell -ExecutionPolicy Bypass -File .\planificateur.ps1` |
| Vérifier | Menu Démarrer → « Planificateur de tâches » → Bibliothèque → « Robot Trading EXAONE » |
| Suspendre | `ARRET_URGENCE=true` dans `.env` (le plus simple) |
| Tourner sans session ouverte | Dans un PowerShell **ouvert en administrateur** : `powershell -ExecutionPolicy Bypass -File .\planificateur.ps1 -SansSession` |
| Supprimer | `powershell -ExecutionPolicy Bypass -File .\planificateur.ps1 -Supprimer` |

Ce que fait chaque déclenchement est noté dans `resultats\logs\planificateur.log`. Un lancement raté est retenté 3 fois, à 5 minutes d'intervalle.

**`-SansSession`** : après un redémarrage (Windows Update, coupure de courant), la tâche normale attend que tu ouvres ta session. Avec `-SansSession`, elle tourne dès que Windows a démarré, sans enregistrer ton mot de passe (ouverture de session « S4U »).

### Santé et alertes

La pastille **Santé** en haut du tableau de bord résume les points de contrôle (vert, orange, rouge) ; un clic les détaille :

| Point | Ce qui est vérifié |
|---|---|
| Réveils du robot | Un réveil toutes les 30 min. Rouge si aucun depuis 70 min, ou si un passage commencé ne s'est jamais terminé |
| Dernier réveil | Les erreurs écrites dans le log pendant le dernier réveil |
| Après un redémarrage | La tâche tourne-t-elle sans session ouverte (`-SansSession`) |
| Mise en veille | Rouge si le PC s'endort et que les minuteries de réveil sont désactivées : le robot ne se réveillerait pas |
| Notifications, surveillance externe | `NTFY_TOPIC` et `HEALTHCHECK_URL` remplis dans `.env` |

**Notifications (`NTFY_TOPIC`)**, sur le téléphone avec l'application gratuite ntfy :

| Événement | Priorité |
|---|---|
| Position **sans stop** (stop refusé après un achat, vente ou annulation en échec sans stop reposé) ; rappel toutes les 2 h tant que ça dure | urgente |
| Stop manquant chez Alpaca, reposé par le robot | haute |
| Erreur ou plantage pendant un réveil (une même erreur n'est rappelée qu'au bout de 6 h) | haute |
| Robot actif mais muet depuis 70 min (envoyée par le tableau de bord, s'il est ouvert) | haute |
| Ordre envoyé, vente à l'horizon, stop ou objectif touché | normale |
| Stop suiveur relevé | basse (sans son) |

**Surveillance externe (`HEALTHCHECK_URL`)** : le robot appelle cette adresse à chaque réveil (ou `/fail` en cas d'erreur). Si les appels cessent, c'est le service (healthchecks.io, gratuit) qui envoie l'alerte, par e-mail ou sur le téléphone. C'est la seule alerte qui fonctionne quand le PC est éteint, sans courant ou sans internet.

Ce qu'aucun réglage logiciel ne couvre : un PC éteint ne gère plus les positions (sorties à l'horizon, stops suiveurs). Les stops et objectifs déjà posés chez Alpaca restent actifs. Pour un fonctionnement continu, il faut une machine allumée en permanence (serveur ou VPS).

---

## 8. Coûts

| Poste | Coût |
|---|---|
| Une analyse (variante économique) | ≈ 0,22 $, mesuré sur de vrais runs (≈ 150 000 tokens Haiku et 18 000 tokens Opus) |
| Avec le filtre : 3 candidats + les positions détenues par passage | ≈ 0,66 $ par passage sans position, plus 0,22 $ par position détenue |
| Sans filtre : 5 tickers chaque jour de bourse, plus la crypto le week-end | ≈ 1,10 $ par jour, soit ≈ 25 $ par mois |
| Le crible EXAONE (≈ 120 tickers, ≈ 1 min) | gratuit (ton PC) |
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
| Le robot ne s'est pas lancé aujourd'hui | PC éteint pendant la fenêtre, session fermée, ou `ARRET_URGENCE=true`. Regarde la pastille **Santé** et `resultats\logs\planificateur.log`. |
| Pastille Santé rouge « aucun réveil depuis… » | La tâche planifiée ne tourne plus : ouvre le Planificateur de tâches, regarde le « Résultat de la dernière exécution », puis `resultats\logs\planificateur.log` |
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
│   ├── garde_fous.py        les contrôles avant tout envoi (le 9e, la corrélation, est dans correlation.py)
│   ├── execution.py         envoi des ordres à Alpaca (bracket, stop crypto, ventes)
│   ├── compte.py            lecture du compte Alpaca Paper (positions, achats en attente, bourse ouverte)
│   ├── marche.py            prix en direct chez Alpaca (IEX croisé avec le SIP différé de 15 min)
│   ├── sante.py             battement de cœur, notifications ntfy, surveillance externe, diagnostic du PC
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
