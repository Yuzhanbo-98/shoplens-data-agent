# ShopLens

[简体中文](README.md) · [English](README.en.md) · [日本語](README.ja.md) · [Español](README.es.md) · [Français](README.fr.md) · [Deutsch](README.de.md) · [Русский](README.ru.md) · [Português](README.pt.md)

[![Demo video](https://img.shields.io/badge/demo%20video-1%3A45-E05D44)](docs/demo/shoplens-demo.mp4) [![Tests](https://github.com/Yuzhanbo-98/shoplens-data-agent/actions/workflows/tests.yml/badge.svg)](https://github.com/Yuzhanbo-98/shoplens-data-agent/actions/workflows/tests.yml) [![GitHub stars](https://img.shields.io/github/stars/Yuzhanbo-98/shoplens-data-agent?logo=github)](https://github.com/Yuzhanbo-98/shoplens-data-agent/stargazers) [![Python](https://img.shields.io/badge/python-3.12-3776AB?logo=python&logoColor=white)](requirements.txt)

**数値をでっち上げず「わかりません」と言える、[Shopify](https://www.shopify.com) ストア向けのデータ分析 Agent。回答の数値にはすべて出典があります。**

> 開発用 30 問：SQL 実行可能・結果が正解・数値の捏造なしがいずれも **100%**。ホールドアウト 11 問：結果の正解率 **88.9%**、捏造なし **100%**（2026-11-28 版、deepseek-chat）。

> 姉妹プロジェクト：[es-support-agent](https://github.com/Yuzhanbo-98/es-support-agent)。同じストアのスペイン語圏の顧客向けのカスタマーサポート Agent です。

> この翻訳は英語版をもとに AI の支援で作成しました。内容に食い違いがある場合は[英語版](README.en.md)を正とします。いちばん詳しいのは[中国語版](README.md)です。

Shopify ストアについて、英語・中国語・スペイン語で質問できます。ShopLens は指標の定義とテーブルの説明を検索し、SQL を書いて DuckDB で実行し、自分の誤りを直し、グラフを描いて答えます。**回答に出てくる数値はすべてクエリ結果のセルへの参照**なので、Agent は自分で計算していない数値を口にできません。

ツールループは手書きです。LangChain / LangGraph もベンダー SDK も使っていません（素の httpx。OpenAI 互換モデルまたは Anthropic モデル）。

> 状況（2026-11-30）：CLI と HTTP サービスが動作し、80 個以上の単体テストが通ります（`python -m pytest -q`、API キー不要）。30 問の正解と 29 個の SQL 例はすべて手作業で確認済み。DeepSeek での評価結果は下にあります。

**デモ動画（1:45）**

[![ShopLens デモ動画](docs/demo/poster.jpg)](docs/demo/shoplens-demo.mp4)

クリックで再生（[mp4 をダウンロード](https://github.com/Yuzhanbo-98/shoplens-data-agent/raw/main/docs/demo/shoplens-demo.mp4)）。中国語ナレーション、中国語と英語の字幕を焼き込み済み。字幕ファイルは別にもあります：[English](docs/demo/shoplens-demo.en.srt) / [中文](docs/demo/shoplens-demo.zh.srt)。普通の質問（10 月の純売上）、あいまいな質問（Agent が聞き返す）、わな（生の注文テーブルをそのまま合計すると、テスト注文・キャンセル・未換算の USD/GBP 注文を指摘する）を見せたあと、評価結果を示します。ターミナル画面は実際の実行のリプレイで、`python cli.py --steps "<質問>"` で再現できます。

**設計**
- **SQL の前に RAG** — 手書きの BM25 と、オプションの埋め込みベクトルを RRF で融合。ベクトルは DuckDB に保存（54 チャンクにベクトル DB は不要）。SQL 例は `uses` リンクを持ち、依存する指標の定義も一緒に引き出す。知識ベース＝指標の YAML、テーブルの説明、検証済みの「質問→SQL」例。
- **指標レイヤー** — 定義を明示した 8 つの指標（`metrics/*.yaml`）。
- **セル単位の引用** — `{{cell:q2.r0.net_sales_eur}}`。引用のない数値は差し戻し（書き直しは最大 2 回）。
- **妥当性チェック** — 空の結果、join による行の膨張、ストア全体より大きい値、範囲外の率や日付、テスト注文や為替を処理していない生テーブルの使用。
- あいまいな依頼には**聞き返す**。読み取り専用の SQL ガード、タイムアウトと行数上限つき。

**データ** — Shopify 開発ストア（lumi-es-test）から Admin GraphQL API でエクスポート。注文は同じスキーマでローカルの DuckDB に生成し、汚れたデータのわなを意図的に仕込んである（テスト注文、二重送信、一部返金、0 ユーロのおまけ行、USD/GBP 注文、UTC とマドリード時間の日付のずれ、ゲスト購入、アーカイブ済み商品、キャンセル）。

**評価** — 9 カテゴリ 30 問（中国語 22 / 英語 5 / スペイン語 3）。L1 実行可能 / L2 結果が正解と一致 / L3 数値の捏造なし、に加えて振る舞いの正確さ、検索の recall@3、アブレーション。

| | 初回の全体評価 | 現在 |
|---|---|---|
| L1 SQL が実行できる | 100% | **100%** |
| L2 結果が正解と一致 | 80.8% | **100%** |
| L3 数値の捏造なし | ~85% | **100%** |
| 聞き返し／回答拒否が正しい | 25% | **100%** |
| 検索 recall@3 | ~68% | **87.0%** |
| 1 問あたりの平均時間 / トークン | 7.4 秒 / ~1.35 万 | 4.1 秒 / ~9 千 |

deepseek-chat、30 問 × 3 回（`evals/results/20261128-2133_deepseek-chat.json`）。初期の失敗の大半は採点側の誤判定（日付範囲、商品名に含まれる数字、月キーの形式）でした。Agent 側の本当の修正は、あいまいな質問で推測せずに聞き返すようにしたことです。検索が 71% から 87% に上がった主な理由は、定義と例に別々の枠を割り当て、例を定義にリンクしたことです（オフラインのアブレーションで +13 ポイント。例を 12 → 29 個に増やして約 +4 ポイント）。

注意：30 問は私が書いたもので、開発中に採点スクリプトも直しています。したがって 100% は回帰テストに通ったという意味であり、未知の質問で 100% という意味ではありません。

**ホールドアウトセット** — Agent を固定してから書いた新しい 11 問（`evals/holdout.yaml`。中国語 7 / 英語 3 / スペイン語 1、聞き返すべき問題と回答を拒否すべき問題を 1 問ずつ含む）。1 回だけ実行し、調整はしていません。正解は手作業で確認済み：L1 100%、**L2 88.9%**、L3 100%、振る舞い 100%、**recall@3 76.7%**（開発セットの 87.0% より低く、検索がある程度過学習している）。L2 で唯一落とした X07（10 月の純売上に占めるスペインの割合）は、数値 56.81% 自体は正しかったものの、国別の表をまるごと返したため採点スクリプトが照合できませんでした。同時に本当の弱点も見つかりました。3 回中 2 回、回答に "wait, that's Mexico…" という自己訂正が入り、メキシコのセルを合計として説明していたのです。セル引用が保証するのは「すべての数値が結果の中に存在すること」であって、「正しく説明されていること」ではありません。各引用の意味の確認が次の課題です。

**これらの数値がどのバージョンのものか：** 2 つの表はどちらも 2026-11-28 のコードの結果です。11-29 以降、`final_answer` は引用に対するルールベースの意味チェック（`agent/stream_verify.py`、X07 対策）も実行するようになり、デフォルトの挙動が変わりました。このバージョンでの評価は**まだ再実行していません**。ストリーミング、親子チャンク分割、Skills、長期記憶、HTTP サービスはオプションで、デフォルトでは無効なので、上の数値には含まれていません。

```bash
pip install -r requirements.txt && cp .env.example .env
python -m data.generate && python cli.py
python -m pytest -q && python -m evals.run_evals --runs 3
```
