# Screener multi-horizons

Un screener d'actions et d'ETF gratuit qui tourne sur votre Mac. Il classe les meilleures opportunités sur 100 selon votre style (scalping, day trading, swing, investissement), avec signaux, stop, objectif, graphique, fondamentaux et news.

Les données viennent de Yahoo Finance : gratuites, sans compte ni clé, sans quota officiel. Elles sont différées d'environ 15 minutes selon les bourses.

## Lancer le screener

1. Double-cliquez sur **Lancer le screener.command**.
2. Si macOS refuse de l'ouvrir (« développeur non identifié ») : clic droit sur le fichier, **Ouvrir**, puis **Ouvrir** à nouveau. Une seule fois suffit.
3. La première fois, une fenêtre Terminal installe automatiquement Python et les bibliothèques (1 à 2 minutes). Les fois suivantes, le démarrage prend quelques secondes.
4. La page s'ouvre dans votre navigateur à l'adresse http://localhost:8501.

Laissez la fenêtre Terminal ouverte pendant l'utilisation. Fermez-la pour arrêter le screener.

## Utiliser le screener

1. Choisissez votre **style**, le **marché** et les **actifs** (actions, ETF ou les deux), éventuellement un secteur.
2. Cliquez sur **Trouver les opportunités**.
3. Cliquez sur **Voir la fiche** d'une carte pour le graphique, le plan de trade, les fondamentaux et les news.

Le premier scan d'un marché télécharge les cours : 10 secondes pour un pays européen, jusqu'à 1 min 30 pour les États-Unis en intraday. Les scans suivants réutilisent les données (gardées 1 heure pour le journalier, 4 minutes pour l'intraday).

Les **réglages avancés** permettent de passer en vente (short), de changer la liquidité minimale, le score minimum et les poids des piliers. L'onglet **Tableau** affiche tous les résultats et permet de les télécharger en CSV.

## Ce que couvre le screener

22 marchés, environ 2 500 instruments : S&P 500, Nasdaq-100, Dow Jones, S&P 400 et 600 (moyennes et petites capitalisations US), TSX 60, Euro Stoxx 50, CAC 40, DAX, FTSE 100 et 250, SMI, FTSE MIB, IBEX 35, AEX, OMX Stockholm 30, BEL 20, les 35 plus grandes capitalisations japonaises, Hang Seng, Nifty 50, S&P/ASX 50, et 99 ETF (Europe, États-Unis, Canada, Asie). Les listes sont dans `universes.json` (composition relevée en décembre 2026).

## Analystes, réseaux sociaux et secteur

- **Avis des analystes** (Yahoo Finance) : nombre d'avis achat fort, achat, neutre, vente et vente forte, prix cible moyen, haut et bas.
- **Réseaux sociaux** : mentions sur Reddit en 24 h (ApeWisdom : wallstreetbets, stocks, investing et autres forums) et sentiment de wallstreetbets (Tradestie), surtout pour les titres américains. X (Twitter) et StockTwits ne sont pas inclus : accès payant ou interdit aux programmes automatiques.
- **Le pilier Sentiment** combine news (35 %), analystes et prix cible (45 %) et Reddit (20 %), selon ce qui est disponible.
- **Secteur d'activité** sur chaque carte, et l'activité précise dans la fiche.
- La composition du Dow Jones est relevée à la main (30 valeurs) : à vérifier si l'indice change.

## Les trois onglets

- **Screener** : les meilleures opportunités du marché choisi, en cartes ou en tableau (export CSV).
- **Ma liste de suivi** : recherchez n'importe quelle action ou ETF par nom ou symbole, ajoutez-le, puis analysez toute la liste avec votre style. La liste est enregistrée dans l'adresse de la page (`?suivi=...`) : mettez la page en favori après l'avoir modifiée.
- **Backtest** : rejoue le screener dans le passé (Swing sur 1 à 3 ans, Investissement sur 5 ans), avec stop et objectif, et compare au marché. Montre aussi si les scores élevés ont réellement annoncé de meilleures suites.

## Apparence

Fond noir ou clair : menu ⋮ en haut à droite, Settings, puis Dark (sombre) ou Light (clair). La couleur d'accent se choisit dans Réglages avancés, Apparence.

## Alertes

`alerts.py` cherche les signaux forts (score de 75 ou plus) sur Swing États-Unis, Swing Europe, Investissement Monde et Day trading États-Unis, et prépare un courriel (`alert.html`). Une tâche programmée de Claude le lance matin et soir et vous l'envoie par Gmail.

## Comment le score est calculé

Cinq piliers notés de 0 à 100, pondérés selon le style :

| Pilier | Scalping / Day | Swing | Investissement |
| --- | --- | --- | --- |
| Technique (tendance EMA et Ichimoku, ADX, RSI, MACD, setups) | 50 % | 40 % | 20 % |
| Flux / volume (volume relatif, Chaikin Money Flow, VWAP, liquidité) | 30 % | 10 % | 0 % |
| Sentiment (titres de presse Yahoo, pondérés par la fraîcheur) | 20 % | 20 % | 10 % |
| Fondamental (valorisation, qualité, croissance ; frais et encours pour les ETF) | 0 % | 30 % | 50 % |
| Force relative (performance 3 à 12 mois comparée aux autres) | 0 % | 0 % | 20 % |

Pénalités : tendance contraire sur l'unité de temps supérieure (−15), résultats dans moins de 48 h (−10), ETF à levier en swing (−10).

Le stop est le plus éloigné entre « support − 0,25 ATR » et « k × ATR » (k = 1 en scalping, 1,5 en day, 2 en swing, 3 en investissement). L'objectif vise au moins 1,5 à 3 fois le risque.

## Limites à connaître

- Yahoo Finance n'est pas un service officiel : en cas de surcharge, un scan peut échouer. Attendez une minute et relancez.
- Le sentiment est un score par mots-clés sur les titres : indicatif seulement.
- Outil d'aide à la décision, pas un conseil en investissement. Validez seuils et poids par backtest avant de risquer du capital.
