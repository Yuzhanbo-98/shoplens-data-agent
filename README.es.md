# ShopLens

[简体中文](README.md) · [English](README.en.md) · [日本語](README.ja.md) · [Español](README.es.md) · [Français](README.fr.md) · [Deutsch](README.de.md) · [Русский](README.ru.md) · [Português](README.pt.md)

[![Demo video](https://img.shields.io/badge/demo%20video-1%3A45-E05D44)](docs/demo/shoplens-demo.mp4) [![Tests](https://github.com/Yuzhanbo-98/shoplens-data-agent/actions/workflows/tests.yml/badge.svg)](https://github.com/Yuzhanbo-98/shoplens-data-agent/actions/workflows/tests.yml) [![GitHub stars](https://img.shields.io/github/stars/Yuzhanbo-98/shoplens-data-agent?logo=github)](https://github.com/Yuzhanbo-98/shoplens-data-agent/stargazers) [![Python](https://img.shields.io/badge/python-3.12-3776AB?logo=python&logoColor=white)](requirements.txt)

**Un agente de análisis de datos para tiendas [Shopify](https://www.shopify.com) que dice "no estoy seguro" en vez de inventarse números: cada cifra de sus respuestas lleva su fuente.**

> 30 preguntas de desarrollo: SQL ejecutable, resultado correcto y ningún número inventado, todo al **100%**; 11 preguntas reservadas: **88,9%** de resultados correctos y **100%** sin números inventados (versión del 2026-11-28, deepseek-chat).

> Proyecto hermano: [es-support-agent](https://github.com/Yuzhanbo-98/es-support-agent), el agente de atención al cliente para los compradores hispanohablantes de la misma tienda.

> Traducción hecha con ayuda de IA a partir de la versión inglesa. Si hay diferencias, vale la [versión inglesa](README.en.md); la más completa es la [versión en chino](README.md).

Haz una pregunta sobre una tienda Shopify en inglés, chino o español. ShopLens busca las definiciones de las métricas y la documentación de las tablas, escribe SQL, lo ejecuta en DuckDB, corrige sus propios errores, dibuja un gráfico y responde. Además, **cada número de la respuesta es una referencia a una celda del resultado de una consulta**, así que el agente no puede dar un número que no haya calculado.

Bucle de herramientas escrito a mano; sin LangChain/LangGraph y sin SDK de proveedores (httpx directo; modelos compatibles con OpenAI o de Anthropic).

> Estado (2026-11-30): la CLI y el servicio HTTP funcionan, pasan más de 80 tests unitarios (`python -m pytest -q`, sin API key); las 30 respuestas de referencia y los 29 ejemplos de SQL están revisados a mano; la evaluación completa con DeepSeek está más abajo.

**Vídeo de la demo (1:45)**

[![Vídeo de la demo de ShopLens](docs/demo/poster.jpg)](docs/demo/shoplens-demo.mp4)

Haz clic para reproducirlo ([descargar mp4](https://github.com/Yuzhanbo-98/shoplens-data-agent/raw/main/docs/demo/shoplens-demo.mp4)). Narración en chino con subtítulos incrustados en chino e inglés; también hay ficheros de subtítulos aparte: [English](docs/demo/shoplens-demo.en.srt) / [中文](docs/demo/shoplens-demo.zh.srt). Muestra una pregunta normal (ventas netas de octubre), una ambigua (el agente pregunta antes de responder) y una trampa (sumar la tabla de pedidos en bruto, donde señala pedidos de prueba, cancelaciones y pedidos en USD/GBP sin convertir), y después los resultados de la evaluación. La terminal es una reproducción de ejecuciones reales; puedes repetirla con `python cli.py --steps "<pregunta>"`.

**Diseño**
- **RAG antes del SQL**: BM25 escrito a mano + embeddings opcionales, fusionados con RRF; los vectores se guardan en DuckDB (para 54 fragmentos no hace falta una base de datos vectorial); los ejemplos llevan enlaces `uses` que traen consigo las definiciones de métricas en las que se basan; base de conocimiento = YAML de métricas, documentación de tablas y ejemplos verificados de pregunta→SQL.
- **Capa de métricas**: 8 métricas con definiciones explícitas (`metrics/*.yaml`).
- **Citas a nivel de celda**: `{{cell:q2.r0.net_sales_eur}}`; los números sin cita se devuelven al modelo (máximo 2 reescrituras).
- **Comprobaciones de coherencia**: resultados vacíos, filas duplicadas por un join, valores mayores que el total de la tienda, tasas o fechas fuera de rango, tablas en bruto sin tratar pedidos de prueba ni tipos de cambio.
- **Preguntas aclaratorias** ante peticiones ambiguas; guarda de SQL de solo lectura con tiempo límite y máximo de filas.

**Datos**: exportados de una tienda de desarrollo de Shopify (lumi-es-test) con la Admin GraphQL API; los pedidos se simulan localmente en DuckDB con el mismo esquema, con trampas de datos sucios puestas a propósito (pedidos de prueba, envíos duplicados, reembolsos parciales, líneas de regalo a 0 €, pedidos en USD/GBP, cambio de día entre UTC y la hora de Madrid, compras como invitado, producto archivado, cancelaciones).

**Evaluación**: 30 casos (22 en chino / 5 en inglés / 3 en español) en 9 categorías; L1 el SQL se ejecuta / L2 el resultado coincide con la referencia / L3 sin números inventados, además de acierto en el comportamiento, recall@3 de la recuperación y ablaciones.

| | primera evaluación completa | ahora |
|---|---|---|
| L1 el SQL se ejecuta | 100% | **100%** |
| L2 el resultado coincide con la referencia | 80.8% | **100%** |
| L3 sin números inventados | ~85% | **100%** |
| Pregunta / se niega cuando debe | 25% | **100%** |
| Recall@3 de la recuperación | ~68% | **87.0%** |
| Tiempo / tokens medios por caso | 7,4 s / ~13,5k | 4,1 s / ~9k |

deepseek-chat, 30 casos × 3 ejecuciones (`evals/results/20261128-2133_deepseek-chat.json`). La mayoría de los fallos iniciales eran falsos positivos del corrector (rangos de fechas, números en nombres de productos, formatos de clave de mes); la corrección real del agente fue preguntar en lugar de adivinar ante preguntas ambiguas. La recuperación pasó del 71% al 87% sobre todo al dar huecos separados a las definiciones y a los ejemplos, y al enlazar los ejemplos con sus definiciones (+13 puntos en una ablación offline; pasar de 12 a 29 ejemplos sumó unos 4 puntos).

Aviso: escribí yo los 30 casos y corregí el script de evaluación durante el desarrollo, así que el 100% significa que pasa una batería de regresión, no un 100% en preguntas nuevas.

**Conjunto reservado**: 11 preguntas nuevas (`evals/holdout.yaml`; 7 en chino / 3 en inglés / 1 en español, incluida una que exige preguntar y otra que exige negarse) escritas después de congelar el agente, ejecutadas una sola vez, sin ajustar nada, con respuestas de referencia revisadas a mano: L1 100%, **L2 88,9%**, L3 100%, comportamiento 100%, **recall@3 76,7%** (frente al 87,0% del conjunto de desarrollo, es decir, la recuperación está algo sobreajustada). El único fallo en L2 (X07, la cuota de España en las ventas netas de octubre) tenía el número correcto, 56,81%, pero devolvió una tabla por países que el corrector no pudo comparar. También destapó un problema real: en 2 de 3 ejecuciones la respuesta incluía "wait, that's Mexico…" y presentaba la celda de México como el total. Las citas a nivel de celda garantizan que cada número existe en un resultado, no que se describa correctamente; comprobar el significado de cada cita es el siguiente paso.

**A qué versión corresponden estos números:** las dos tablas salen del código del 2026-11-28. Desde el 11-29, `final_answer` también ejecuta una comprobación semántica de las citas basada en reglas (`agent/stream_verify.py`, pensada para X07), lo que cambia el comportamiento por defecto; la evaluación **aún no se ha repetido** con esa versión. El streaming, el troceado padre-hijo, las Skills, la memoria a largo plazo y el servicio HTTP son opcionales y están desactivados por defecto, así que los números de arriba no los cubren.

```bash
pip install -r requirements.txt && cp .env.example .env
python -m data.generate && python cli.py
python -m pytest -q && python -m evals.run_evals --runs 3
```
