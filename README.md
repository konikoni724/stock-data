# stock-data

ウォッチ銘柄の株価データを、GitHub Actions で平日1日4回自動取得して保存する場所です。
Claude の予約レポート（寄り付き前・前引け後・大引け後）は、ここのデータを読んで分析します。
パソコンを閉じていても動きます。

## 中身
| 場所 | 内容 |
|---|---|
| `tickers.txt` | ウォッチ銘柄の一覧。行を足す・消すだけで対象を変えられます |
| `data/latest.json` | 最新の取得結果（更新時刻、各銘柄の最新値、市場指標、約定回数ランキング、エラー） |
| `data/daily/コード.csv` | 各銘柄の日足（約1年分） |
| `data/market/*.csv` | 日経平均・ドル円・SOX指数・米10年金利・TOPIX（ETF 1306で代用）・17業種（TOPIX-17業種ETF 1617〜1633で代用） |
| `scripts/fetch_prices.py` | 取得プログラム |
| `scripts/pullback_level.py` | 押し目の水準と取り消しの期限を出す（2026-12-26決定の「押し目の決まり」。使い方は `docs/report_common.md` の7） |
| `.github/workflows/fetch.yml` | 自動実行の設定（レポート係が直前に手動実行＋予備の予約実行） |
| `data/smallcap/observations.csv` | 小型株デイトレ観察。グロース・スタンダードの9:30の値上がり率上位5銘柄に、決まった式の仮のIFDOCO注文を5分足で当てはめた結果（お金は使わない観察用） |
| `scripts/fetch_smallcap.py` ／ `.github/workflows/smallcap.yml` | 小型株観察の取得プログラムと自動実行（平日16:21ごろ。手動で mode=backfill にすると過去約60日分） |

## 手動で動かすには
GitHub の「Actions」タブ →「株価データの取得」→「Run workflow」。

※ 公開データのみを保存しています。保有株や買値などの個人情報は置きません。
