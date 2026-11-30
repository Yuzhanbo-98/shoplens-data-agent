# ShopLens

[简体中文](README.md) · [English](README.en.md) · [日本語](README.ja.md) · [Español](README.es.md) · [Français](README.fr.md) · [Deutsch](README.de.md) · [Русский](README.ru.md) · [Português](README.pt.md)

[![Demo video](https://img.shields.io/badge/demo%20video-1%3A45-E05D44)](docs/demo/shoplens-demo.mp4) [![Tests](https://github.com/Yuzhanbo-98/shoplens-data-agent/actions/workflows/tests.yml/badge.svg)](https://github.com/Yuzhanbo-98/shoplens-data-agent/actions/workflows/tests.yml) [![GitHub stars](https://img.shields.io/github/stars/Yuzhanbo-98/shoplens-data-agent?logo=github)](https://github.com/Yuzhanbo-98/shoplens-data-agent/stargazers) [![Python](https://img.shields.io/badge/python-3.12-3776AB?logo=python&logoColor=white)](requirements.txt)

**Un agent d'analyse de données pour les boutiques [Shopify](https://www.shopify.com) qui dit « je ne suis pas sûr » au lieu d'inventer des chiffres : chaque nombre de ses réponses est sourcé.**

> 30 questions de développement : SQL exécutable, résultat correct et aucun nombre inventé, tous à **100 %** ; 11 questions réservées : **88,9 %** de résultats corrects, **100 %** sans nombre inventé (version du 2026-11-28, deepseek-chat).

> Projet associé : [es-support-agent](https://github.com/Yuzhanbo-98/es-support-agent), l'agent de service client pour les acheteurs hispanophones de la même boutique.

> Traduction réalisée avec l'aide de l'IA à partir de la version anglaise. En cas de divergence, la [version anglaise](README.en.md) fait foi ; la plus complète est la [version chinoise](README.md).

Posez une question sur une boutique Shopify en anglais, en chinois ou en espagnol. ShopLens recherche les définitions des indicateurs et la documentation des tables, écrit du SQL, l'exécute sur DuckDB, corrige ses propres erreurs, trace un graphique et répond. **Chaque nombre de la réponse est une référence à une cellule d'un résultat de requête**, l'agent ne peut donc pas avancer un chiffre qu'il n'a pas calculé.

Boucle d'outils écrite à la main ; pas de LangChain/LangGraph ni de SDK de fournisseur (httpx brut ; modèles compatibles OpenAI ou Anthropic).

> État (2026-11-30) : la CLI et le service HTTP fonctionnent, plus de 80 tests unitaires passent (`python -m pytest -q`, sans clé d'API) ; les 30 réponses de référence et les 29 exemples SQL ont été relus à la main ; l'évaluation complète avec DeepSeek figure ci-dessous.

**Vidéo de démo (1:45)**

[![Vidéo de démo de ShopLens](docs/demo/poster.jpg)](docs/demo/shoplens-demo.mp4)

Cliquez pour la lire ([télécharger le mp4](https://github.com/Yuzhanbo-98/shoplens-data-agent/raw/main/docs/demo/shoplens-demo.mp4)). Voix off en chinois, sous-titres chinois et anglais incrustés ; fichiers de sous-titres séparés : [English](docs/demo/shoplens-demo.en.srt) / [中文](docs/demo/shoplens-demo.zh.srt). Elle montre une question simple (ventes nettes d'octobre), une question vague (l'agent demande une précision) et un piège (additionner la table brute des commandes, où il signale les commandes de test, les annulations et les commandes en USD/GBP non converties), puis les résultats de l'évaluation. Le terminal est une rediffusion d'exécutions réelles ; à reproduire avec `python cli.py --steps "<question>"`.

**Conception**
- **RAG avant le SQL** — BM25 écrit à la main + embeddings optionnels fusionnés par RRF, vecteurs stockés dans DuckDB (pas de base vectorielle pour 54 fragments) ; les exemples portent des liens `uses` qui ramènent les définitions d'indicateurs dont ils dépendent ; base de connaissances = YAML des indicateurs, documentation des tables, exemples question→SQL vérifiés.
- **Couche d'indicateurs** — 8 indicateurs aux définitions explicites (`metrics/*.yaml`).
- **Citations au niveau de la cellule** — `{{cell:q2.r0.net_sales_eur}}` ; les nombres non cités sont renvoyés au modèle (2 réécritures au maximum).
- **Contrôles de cohérence** — résultats vides, explosion du nombre de lignes après un join, valeurs supérieures au total de la boutique, taux ou dates hors plage, tables brutes sans traitement des commandes de test ni des taux de change.
- **Questions de clarification** pour les demandes ambiguës ; garde SQL en lecture seule avec délai maximal et plafond de lignes.

**Données** — exportées d'une boutique de développement Shopify (lumi-es-test) via l'Admin GraphQL API ; les commandes sont simulées localement dans DuckDB avec le même schéma, avec des pièges de données sales insérés volontairement (commandes de test, doubles soumissions, remboursements partiels, lignes cadeau à 0 €, commandes en USD/GBP, changement de jour entre UTC et l'heure de Madrid, achats en tant qu'invité, produit archivé, annulations).

**Évaluation** — 30 cas (22 en chinois / 5 en anglais / 3 en espagnol) répartis en 9 catégories ; L1 le SQL s'exécute / L2 le résultat correspond à la référence / L3 aucun nombre inventé, plus la justesse du comportement, le recall@3 de la recherche et des ablations.

| | première évaluation complète | aujourd'hui |
|---|---|---|
| L1 le SQL s'exécute | 100 % | **100 %** |
| L2 le résultat correspond à la référence | 80,8 % | **100 %** |
| L3 aucun nombre inventé | ~85 % | **100 %** |
| Demande une précision / refuse à bon escient | 25 % | **100 %** |
| Recall@3 de la recherche | ~68 % | **87,0 %** |
| Temps / tokens moyens par cas | 7,4 s / ~13,5k | 4,1 s / ~9k |

deepseek-chat, 30 cas × 3 passages (`evals/results/20261128-2133_deepseek-chat.json`). La plupart des échecs initiaux étaient des faux positifs du correcteur (plages de dates, chiffres dans les noms de produits, formats de clé de mois) ; la vraie correction côté agent a été de demander au lieu de deviner face aux questions vagues. La recherche est passée de 71 % à 87 % surtout en donnant des places séparées aux définitions et aux exemples, et en reliant les exemples à leurs définitions (+13 points dans une ablation hors ligne ; passer de 12 à 29 exemples a ajouté environ 4 points).

Mise en garde : j'ai écrit les 30 cas et corrigé le correcteur pendant le développement, donc 100 % signifie qu'une suite de régression passe, pas 100 % sur des questions inédites.

**Jeu réservé** — 11 nouvelles questions (`evals/holdout.yaml` ; 7 en chinois / 3 en anglais / 1 en espagnol, dont une qui exige une clarification et une qui exige un refus), écrites après avoir figé l'agent, exécutées une seule fois, sans ajustement, réponses de référence relues à la main : L1 100 %, **L2 88,9 %**, L3 100 %, comportement 100 %, **recall@3 76,7 %** (contre 87,0 % sur le jeu de développement, signe d'un certain surapprentissage de la recherche). Le seul échec en L2 (X07, part de l'Espagne dans les ventes nettes d'octobre) avait le bon chiffre, 56,81 %, mais renvoyait un tableau par pays que le correcteur ne pouvait pas comparer. Il a aussi révélé une vraie faiblesse : dans 2 passages sur 3, la réponse contenait « wait, that's Mexico… » et présentait la cellule du Mexique comme le total. Les citations de cellules garantissent que chaque nombre existe dans un résultat, pas qu'il est correctement décrit ; vérifier le sens de chaque citation est la prochaine étape.

**À quelle version correspondent ces chiffres :** les deux tableaux viennent du code du 2026-11-28. Depuis le 11-29, `final_answer` exécute aussi un contrôle sémantique des citations à base de règles (`agent/stream_verify.py`, visant X07), ce qui modifie le comportement par défaut ; les évaluations **n'ont pas encore été relancées** sur cette version. Le streaming, le découpage parent-enfant, les Skills, la mémoire à long terme et le service HTTP sont optionnels et désactivés par défaut : les chiffres ci-dessus ne les couvrent pas.

```bash
pip install -r requirements.txt && cp .env.example .env
python -m data.generate && python cli.py
python -m pytest -q && python -m evals.run_evals --runs 3
```
