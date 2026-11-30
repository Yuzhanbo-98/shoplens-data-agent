# ShopLens

[简体中文](README.md) · [English](README.en.md) · [日本語](README.ja.md) · [Español](README.es.md) · [Français](README.fr.md) · [Deutsch](README.de.md) · [Русский](README.ru.md) · [Português](README.pt.md)

[![Demo video](https://img.shields.io/badge/demo%20video-1%3A45-E05D44)](docs/demo/shoplens-demo.mp4) [![Tests](https://github.com/Yuzhanbo-98/shoplens-data-agent/actions/workflows/tests.yml/badge.svg)](https://github.com/Yuzhanbo-98/shoplens-data-agent/actions/workflows/tests.yml) [![GitHub stars](https://img.shields.io/github/stars/Yuzhanbo-98/shoplens-data-agent?logo=github)](https://github.com/Yuzhanbo-98/shoplens-data-agent/stargazers) [![Python](https://img.shields.io/badge/python-3.12-3776AB?logo=python&logoColor=white)](requirements.txt)

**Ein Datenanalyse-Agent für [Shopify](https://www.shopify.com)-Shops, der „Ich bin mir nicht sicher“ sagt, statt Zahlen zu erfinden: Jede Zahl in seinen Antworten hat eine Quelle.**

> 30 Entwicklungsfragen: ausführbares SQL, korrektes Ergebnis und keine erfundenen Zahlen jeweils **100 %**; 11 zurückgehaltene Fragen: **88,9 %** korrekte Ergebnisse, **100 %** ohne erfundene Zahlen (Stand 2026-11-28, deepseek-chat).

> Schwesterprojekt: [es-support-agent](https://github.com/Yuzhanbo-98/es-support-agent), der Kundenservice-Agent für die spanischsprachigen Kunden desselben Shops.

> Diese Übersetzung wurde mit KI-Unterstützung aus der englischen Fassung erstellt. Bei Abweichungen gilt die [englische Fassung](README.en.md); am ausführlichsten ist die [chinesische Fassung](README.md).

Stellen Sie eine Frage zu einem Shopify-Shop auf Englisch, Chinesisch oder Spanisch. ShopLens sucht die Kennzahl-Definitionen und Tabellenbeschreibungen heraus, schreibt SQL, führt es auf DuckDB aus, korrigiert eigene Fehler, zeichnet ein Diagramm und antwortet. **Jede Zahl in der Antwort ist ein Verweis auf eine Zelle eines Abfrageergebnisses**, der Agent kann also keine Zahl nennen, die er nicht berechnet hat.

Handgeschriebene Tool-Schleife; kein LangChain/LangGraph und keine Hersteller-SDKs (reines httpx; OpenAI-kompatible oder Anthropic-Modelle).

> Stand (2026-11-30): CLI und HTTP-Dienst funktionieren, über 80 Unit-Tests laufen durch (`python -m pytest -q`, ohne API-Schlüssel); alle 30 Referenzantworten und 29 SQL-Beispiele sind von Hand geprüft; die vollständige DeepSeek-Evaluierung steht unten.

**Demo-Video (1:45)**

[![ShopLens-Demo-Video](docs/demo/poster.jpg)](docs/demo/shoplens-demo.mp4)

Zum Abspielen anklicken ([mp4 herunterladen](https://github.com/Yuzhanbo-98/shoplens-data-agent/raw/main/docs/demo/shoplens-demo.mp4)). Chinesischer Sprecher mit eingebrannten chinesischen und englischen Untertiteln; separate Untertiteldateien: [English](docs/demo/shoplens-demo.en.srt) / [中文](docs/demo/shoplens-demo.zh.srt). Gezeigt werden eine einfache Frage (Nettoumsatz im Oktober), eine unklare (der Agent fragt nach) und eine Falle (Summieren der Rohtabelle der Bestellungen, wobei er Testbestellungen, Stornierungen und nicht umgerechnete USD/GBP-Bestellungen anmerkt), danach die Evaluierungsergebnisse. Das Terminal ist eine Wiedergabe echter Läufe; nachvollziehbar mit `python cli.py --steps "<Frage>"`.

**Design**
- **RAG vor SQL** — handgeschriebenes BM25 + optionale Embeddings, per RRF fusioniert, Vektoren in DuckDB gespeichert (keine Vektordatenbank für 54 Chunks); Beispiele tragen `uses`-Verweise, die die Kennzahl-Definitionen mitholen, auf denen sie beruhen; Wissensbasis = Kennzahl-YAML, Tabellenbeschreibungen, geprüfte Frage→SQL-Beispiele.
- **Kennzahlenschicht** — 8 Kennzahlen mit expliziten Definitionen (`metrics/*.yaml`).
- **Zitate auf Zellebene** — `{{cell:q2.r0.net_sales_eur}}`; Zahlen ohne Zitat gehen zurück an das Modell (höchstens 2 Überarbeitungen).
- **Plausibilitätsprüfungen** — leere Ergebnisse, Zeilenvervielfachung durch Joins, Werte größer als der Gesamtumsatz des Shops, Quoten oder Datumswerte außerhalb des gültigen Bereichs, Rohtabellen ohne Behandlung von Testbestellungen oder Wechselkursen.
- **Rückfragen** bei unklaren Anfragen; schreibgeschützter SQL-Wächter mit Zeitlimit und Zeilenobergrenze.

**Daten** — aus einem Shopify-Entwicklungsshop (lumi-es-test) per Admin GraphQL API exportiert; Bestellungen werden lokal in DuckDB mit demselben Schema simuliert, mit absichtlich eingebauten Datenfallen (Testbestellungen, doppelte Übermittlungen, Teilerstattungen, Geschenkpositionen zu 0 €, USD/GBP-Bestellungen, Tagesgrenzen UTC vs. Madrid, Gastbestellungen, archiviertes Produkt, Stornierungen).

**Evaluierung** — 30 Fälle (22 Chinesisch / 5 Englisch / 3 Spanisch) in 9 Kategorien; L1 SQL ist ausführbar / L2 Ergebnis stimmt mit der Referenz überein / L3 keine erfundenen Zahlen, dazu Verhaltensgenauigkeit, Retrieval-Recall@3 und Ablationen.

| | erster vollständiger Lauf | jetzt |
|---|---|---|
| L1 SQL ist ausführbar | 100 % | **100 %** |
| L2 Ergebnis stimmt mit der Referenz überein | 80,8 % | **100 %** |
| L3 keine erfundenen Zahlen | ~85 % | **100 %** |
| Fragt nach / lehnt ab, wenn es richtig ist | 25 % | **100 %** |
| Retrieval-Recall@3 | ~68 % | **87,0 %** |
| Ø Zeit / Tokens pro Fall | 7,4 s / ~13,5k | 4,1 s / ~9k |

deepseek-chat, 30 Fälle × 3 Läufe (`evals/results/20261128-2133_deepseek-chat.json`). Die meisten frühen Fehler waren Fehlalarme des Bewertungsskripts (Datumsbereiche, Zahlen in Produktnamen, Formate von Monatsschlüsseln); die eigentliche Korrektur am Agenten war, bei unklaren Fragen nachzufragen statt zu raten. Das Retrieval stieg von 71 % auf 87 %, vor allem weil Definitionen und Beispiele getrennte Plätze bekamen und Beispiele mit ihren Definitionen verknüpft wurden (+13 Punkte in einer Offline-Ablation; die Erweiterung von 12 auf 29 Beispiele brachte etwa +4 Punkte).

Einschränkung: Ich habe die 30 Fälle selbst geschrieben und das Bewertungsskript während der Entwicklung korrigiert. 100 % bedeuten also, dass eine Regressionstest-Suite durchläuft, nicht 100 % bei unbekannten Fragen.

**Zurückgehaltener Testsatz** — 11 neue Fragen (`evals/holdout.yaml`; 7 Chinesisch / 3 Englisch / 1 Spanisch, darunter eine, bei der nachgefragt, und eine, bei der abgelehnt werden muss), geschrieben nach dem Einfrieren des Agenten, nur einmal ausgeführt, nicht nachjustiert, Referenzantworten von Hand geprüft: L1 100 %, **L2 88,9 %**, L3 100 %, Verhalten 100 %, **Recall@3 76,7 %** (gegenüber 87,0 % im Entwicklungssatz, also eine gewisse Überanpassung des Retrievals). Der einzige L2-Fehler (X07, Spaniens Anteil am Nettoumsatz im Oktober) hatte die richtige Zahl, 56,81 %, gab aber eine Tabelle pro Land zurück, die das Bewertungsskript nicht abgleichen konnte. Er deckte auch eine echte Lücke auf: In 2 von 3 Läufen enthielt die Antwort „wait, that's Mexico…“ und bezeichnete Mexikos Zelle als Gesamtwert. Zellzitate garantieren, dass jede Zahl in einem Ergebnis existiert, nicht dass sie richtig beschrieben wird; die Bedeutung jedes Zitats zu prüfen ist der nächste Schritt.

**Auf welche Version sich diese Zahlen beziehen:** Beide Tabellen stammen vom Code vom 2026-11-28. Seit dem 11-29 führt `final_answer` zusätzlich eine regelbasierte semantische Prüfung der Zitate aus (`agent/stream_verify.py`, gegen X07), was das Standardverhalten ändert; die Evaluierung wurde für diese Version **noch nicht neu ausgeführt**. Streaming, Parent-Child-Chunking, Skills, Langzeitgedächtnis und der HTTP-Dienst sind optional und standardmäßig ausgeschaltet, die Zahlen oben decken sie also nicht ab.

```bash
pip install -r requirements.txt && cp .env.example .env
python -m data.generate && python cli.py
python -m pytest -q && python -m evals.run_evals --runs 3
```
