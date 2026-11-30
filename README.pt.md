# ShopLens

[简体中文](README.md) · [English](README.en.md) · [日本語](README.ja.md) · [Español](README.es.md) · [Français](README.fr.md) · [Deutsch](README.de.md) · [Русский](README.ru.md) · [Português](README.pt.md)

[![Demo video](https://img.shields.io/badge/demo%20video-1%3A45-E05D44)](docs/demo/shoplens-demo.mp4) [![Tests](https://github.com/Yuzhanbo-98/shoplens-data-agent/actions/workflows/tests.yml/badge.svg)](https://github.com/Yuzhanbo-98/shoplens-data-agent/actions/workflows/tests.yml) [![GitHub stars](https://img.shields.io/github/stars/Yuzhanbo-98/shoplens-data-agent?logo=github)](https://github.com/Yuzhanbo-98/shoplens-data-agent/stargazers) [![Python](https://img.shields.io/badge/python-3.12-3776AB?logo=python&logoColor=white)](requirements.txt)

**Um agente de análise de dados para lojas [Shopify](https://www.shopify.com) que diz "não tenho certeza" em vez de inventar números: cada número das respostas tem fonte.**

> 30 perguntas de desenvolvimento: SQL executável, resultado correto e nenhum número inventado, todos em **100%**; 11 perguntas reservadas: **88,9%** de resultados corretos, **100%** sem números inventados (versão de 2026-11-28, deepseek-chat).

> Projeto irmão: [es-support-agent](https://github.com/Yuzhanbo-98/es-support-agent), o agente de atendimento para os clientes hispanofalantes da mesma loja.

> Tradução feita com ajuda de IA a partir da versão em inglês. Em caso de divergência, vale a [versão em inglês](README.en.md); a mais completa é a [versão em chinês](README.md).

Faça uma pergunta sobre uma loja Shopify em inglês, chinês ou espanhol. O ShopLens busca as definições das métricas e a documentação das tabelas, escreve SQL, executa no DuckDB, corrige os próprios erros, desenha um gráfico e responde. **Cada número da resposta é uma referência a uma célula do resultado de uma consulta**, então o agente não consegue afirmar um número que não calculou.

Loop de ferramentas escrito à mão; sem LangChain/LangGraph e sem SDKs de fornecedores (httpx puro; modelos compatíveis com OpenAI ou da Anthropic).

> Status (2026-11-30): a CLI e o serviço HTTP funcionam, mais de 80 testes unitários passam (`python -m pytest -q`, sem chave de API); as 30 respostas de referência e os 29 exemplos de SQL foram revisados à mão; a avaliação completa com o DeepSeek está abaixo.

**Vídeo da demo (1:45)**

[![Vídeo da demo do ShopLens](docs/demo/poster.jpg)](docs/demo/shoplens-demo.mp4)

Clique para assistir ([baixar o mp4](https://github.com/Yuzhanbo-98/shoplens-data-agent/raw/main/docs/demo/shoplens-demo.mp4)). Narração em chinês com legendas embutidas em chinês e inglês; arquivos de legenda separados: [English](docs/demo/shoplens-demo.en.srt) / [中文](docs/demo/shoplens-demo.zh.srt). O vídeo mostra uma pergunta simples (vendas líquidas de outubro), uma vaga (o agente pede esclarecimento) e uma armadilha (somar a tabela bruta de pedidos, em que ele aponta pedidos de teste, cancelamentos e pedidos em USD/GBP sem conversão), e depois os resultados da avaliação. O terminal é uma reprodução de execuções reais; repita com `python cli.py --steps "<pergunta>"`.

**Design**
- **RAG antes do SQL** — BM25 escrito à mão + embeddings opcionais, combinados com RRF, vetores guardados no DuckDB (sem banco vetorial para 54 trechos); os exemplos têm links `uses` que trazem junto as definições de métricas de que dependem; base de conhecimento = YAML das métricas, documentação das tabelas, exemplos verificados de pergunta→SQL.
- **Camada de métricas** — 8 métricas com definições explícitas (`metrics/*.yaml`).
- **Citações no nível da célula** — `{{cell:q2.r0.net_sales_eur}}`; números sem citação voltam para o modelo (no máximo 2 reescritas).
- **Verificações de sanidade** — resultados vazios, multiplicação de linhas por join, valores maiores que o total da loja, taxas ou datas fora do intervalo, tabelas brutas sem tratar pedidos de teste ou câmbio.
- **Perguntas de esclarecimento** para pedidos ambíguos; proteção de SQL somente leitura com tempo limite e limite de linhas.

**Dados** — exportados de uma loja de desenvolvimento da Shopify (lumi-es-test) via Admin GraphQL API; os pedidos são simulados localmente no DuckDB com o mesmo esquema, com armadilhas de dados sujos inseridas de propósito (pedidos de teste, envios duplicados, reembolsos parciais, linhas de brinde a € 0, pedidos em USD/GBP, virada de dia entre UTC e o horário de Madri, compras como visitante, produto arquivado, cancelamentos).

**Avaliação** — 30 casos (22 em chinês / 5 em inglês / 3 em espanhol) em 9 categorias; L1 o SQL executa / L2 o resultado bate com a referência / L3 nenhum número inventado, além de acerto de comportamento, recall@3 da recuperação e ablações.

| | primeira avaliação completa | agora |
|---|---|---|
| L1 o SQL executa | 100% | **100%** |
| L2 o resultado bate com a referência | 80,8% | **100%** |
| L3 nenhum número inventado | ~85% | **100%** |
| Pede esclarecimento / recusa quando deve | 25% | **100%** |
| Recall@3 da recuperação | ~68% | **87,0%** |
| Tempo / tokens médios por caso | 7,4 s / ~13,5 mil | 4,1 s / ~9 mil |

deepseek-chat, 30 casos × 3 execuções (`evals/results/20261128-2133_deepseek-chat.json`). A maioria das falhas iniciais eram falsos positivos do avaliador (intervalos de datas, números em nomes de produtos, formatos de chave de mês); a correção real no agente foi perguntar em vez de chutar diante de perguntas vagas. A recuperação subiu de 71% para 87% principalmente por dar lugares separados às definições e aos exemplos e por ligar os exemplos às suas definições (+13 pontos numa ablação offline; aumentar os exemplos de 12 para 29 acrescentou cerca de 4 pontos).

Ressalva: eu mesmo escrevi os 30 casos e corrigi o avaliador durante o desenvolvimento, então 100% significa que uma suíte de regressão passa, não 100% em perguntas inéditas.

**Conjunto reservado** — 11 perguntas novas (`evals/holdout.yaml`; 7 em chinês / 3 em inglês / 1 em espanhol, incluindo uma que exige esclarecimento e outra que exige recusa), escritas depois de congelar o agente, executadas uma única vez, sem ajustes, com respostas de referência revisadas à mão: L1 100%, **L2 88,9%**, L3 100%, comportamento 100%, **recall@3 76,7%** (contra 87,0% no conjunto de desenvolvimento, ou seja, a recuperação tem algum sobreajuste). A única falha em L2 (X07, participação da Espanha nas vendas líquidas de outubro) tinha o número certo, 56,81%, mas devolveu uma tabela por país que o avaliador não conseguiu comparar. Ela também revelou um problema real: em 2 de 3 execuções, a resposta continha "wait, that's Mexico…" e apresentava a célula do México como o total. As citações de célula garantem que cada número existe em um resultado, não que seja descrito corretamente; verificar o significado de cada citação é o próximo passo.

**A que versão estes números se referem:** as duas tabelas vêm do código de 2026-11-28. Desde 11-29, `final_answer` também executa uma verificação semântica das citações baseada em regras (`agent/stream_verify.py`, voltada para o X07), o que muda o comportamento padrão; a avaliação **ainda não foi refeita** nessa versão. Streaming, divisão em trechos pai-filho, Skills, memória de longo prazo e o serviço HTTP são opcionais e ficam desligados por padrão, então os números acima não os cobrem.

```bash
pip install -r requirements.txt && cp .env.example .env
python -m data.generate && python cli.py
python -m pytest -q && python -m evals.run_evals --runs 3
```
