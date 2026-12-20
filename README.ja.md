# mist-rf-dashboard

[English](README.md)

Juniper Mist の無線ネットワークを、リアルタイムで監視しトラブルシュートするためのダッシュボードです。
AP のメトリクス、無線の設定、クライアントの体感品質（SLE）を可視化し、全サイトの Wi-Fi の問題を
自動で検出します。

![Site Overview](docs/screenshots/01-home.png)

## 機能

### 監視
- **サイト一覧**: 全サイトの AP のオンライン／オフラインとオンライン率をひと目で確認
- **サイト詳細**: SLE の概要と、並べ替えできる AP 一覧・クライアント一覧（サイトごとのタブ）
- **AP 詳細**: 接続クライアント数、チャネル使用率（全体、TX、BSS 内の RX、バンドごとの Non-WiFi）、
  ノイズフロア、送信電力、チャネル、帯域幅の時系列グラフ（1h/6h/24h/72h と、任意で 30 日表示）
- **クライアント一覧／クライアント詳細**: クライアントごとの RSSI、SNR、TX/RX レート、スループット、
  ローミングの印付きのバンド／チャネル履歴
- **フロアマップ**: AP を重ねて表示する操作可能なフロアプラン。チャネルごとの色分けと、
  バンドごとの同一チャネル干渉のまとめ
- **フロアピーク**: 期間内でサイトが最も混んだ瞬間を選び、フロアごとに接続クライアント数の上位 20 台の
  AP をグラフにする（[フロアピーク分析](#フロアピーク分析-フロアごとの最も混んだ瞬間) を参照）
- **RRM**: サイトをまたいで RRM／レーダーによるチャネル変更を数え、RADAR / POST_RADAR / RRM に分け、
  変更の直前と直後のメトリクスを表示する
  （[RRM / RADAR チャネル変更分析](#rrm--radar-チャネル変更分析) を参照）
- **パケットキャプチャ**: サイトの AP に短い 5GHz のキャプチャを打ち、フレームを 1 件も取れなかった
  無線をハイライトする。5GHz 無線が止まっている兆候です
  （[パケットキャプチャ (5GHz 無線の確認)](#パケットキャプチャ-5ghz-無線の確認) を参照）

![Site Detail with SLE](docs/screenshots/02-site-detail.png)

### クライアントの体感品質 (SLE)
- Capacity / Throughput / Coverage / Time to Connect / Roaming / AP Availability を、
  サイト単位と AP 単位の両方で表示
- Capacity の分類内訳（Wi-Fi 干渉、Wi-Fi 以外の干渉、クライアント数、クライアントの使用量）で、
  スコアが低い *理由* を絞り込める

### 無線の設定
- バンドごとの設定の階層を判定: Org / Site（RF テンプレート）/ デバイスプロファイル / デバイス
- 変更の自動検出と履歴（チャネル、帯域幅、送信電力、有効／無効）

![AP Detail](docs/screenshots/03-ap-detail.png)

### インサイト — 問題の自動検出
- **Sticky Client**: ローミングせず、信号の弱い AP に留まり続けるクライアント
- **2.4GHz stuck**: 2.4GHz に張り付いたデュアルバンドのクライアント（バンドステアリングの失敗）
- **High Retry**: クライアントごとの異常な TX リトライ率
- **同一チャネル干渉**: 同じチャネルで互いの干渉が大きい AP の組
- **ローミングのばたつき**: AP の間を頻繁に行き来するクライアント
- **設定変更の影響**: 無線の設定変更のたびに前後を自動で比較し（SLE、使用率、リトライ率）、
  改善／悪化／変化なしを判定
- **推奨**: AP ごとのルールベースの最適化の提案（例: 同一チャネルの衝突に対する空きチャネルの提案）
- アクティブ／履歴の表示 — ある時点の切り取りではなく、最初の検出から解消までを追跡する

![Insights](docs/screenshots/04-insights.png)

### 運用
- **タグ**: AP とクライアントに自由なタグを付け、タグで絞り込んだ専用の画面で見る
- **スナップショット**: 72 時間分のメトリクスを任意の時点で固定して再生する。最大 2 枠まで保存でき、
  `.db` ファイルをダウンロード／アップロードすれば、ライブのデータが消えた後でも、オフラインや別のマシンで
  同じグラフを確認できる
- **CSV エクスポート**: 1 時間ごとの自動エクスポート（AP メトリクス、SLE メトリクス、クライアントメトリクス、
  フロアマップのまとめ）と手動の「今すぐ保存」。検索・絞り込みのできる履歴ページ
- **仮名化ダウンロード**: CSV ログと Hang AP の分析結果を、AP 名、サイト名、MAC、IP、時刻を一貫して
  置き換えた形でダウンロードする。その場で変換するので 2 つ目のコピーは保存されず、仮名化したファイルは
  後から **復元** できる（[仮名化ダウンロード](#仮名化ダウンロード) を参照）
- **複数の環境**: 複数の Mist org（お客様やサイトごとなど）を登録し、GUI から切り替える。
  コンテナの再起動は不要
- **設定 (GUI)**: API の認証情報、リージョン、ポーリング間隔、ログの保持期間、タイムゾーン、
  監視するサイトの絞り込みを、すべてブラウザから設定できる
- **ダーク／ライトモード** と、すべての時刻のタイムゾーン対応

![Snapshots](docs/screenshots/05-snapshots.png)

![CSV Logs History](docs/screenshots/05b-history-csv.png)

## 必要なもの

- Docker と Docker Compose
- API トークンを発行できる Juniper Mist のアカウント

## セットアップ

1. リポジトリを clone する:
   ```bash
   git clone git@github.com:kshimonoj/mist-rf-dashboard.git
   cd mist-rf-dashboard
   ```

2. アプリを起動する:
   ```bash
   docker compose up -d
   ```

3. ブラウザで `http://localhost:3007` を開く。

4. 設定ページで認証情報を設定する（下の [設定 (GUI)](#設定-gui) を参照）。

### 任意: .env で設定する

GUI ではなく環境変数で認証情報を設定する場合:

```bash
cp .env.example .env
```

`.env` に Mist の認証情報を書く:
```
MIST_API_TOKEN=your_api_token
MIST_ORG_ID=your_org_id
MIST_BASE_URL=https://api.mist.com/api/v1
POLLING_INTERVAL_SECONDS=300
TIMEZONE=Asia/Tokyo
API_URL=http://localhost:8008
CORS_ORIGINS=http://localhost:3007
SETTINGS_SECRET=
```

> **注**: `.env` の値は初回起動時にデータベースへ取り込まれます。それ以降は GUI の設定が優先されます。
> `.env` を読み直すには `docker compose down && docker compose up -d` を使います（`restart` ではありません）。

> **注**: `API_URL` は、ブラウザから見たバックエンドの URL です:
> - ローカルのマシン: `http://localhost:8008`
> - リモートのサーバー: `http://<SERVER_IP>:8008`

> **注**: `CORS_ORIGINS` は、許可するオリジンのカンマ区切りの一覧です。リモートのブラウザから
> アクセスする場合は、サーバーの IP を追加します（例: `http://localhost:3007,http://192.168.1.100:3007`）。

## 設定 (GUI)

ヘッダの **Settings** ボタンから設定パネルを開きます。

![Settings](docs/screenshots/06-settings.png)

### 環境 (複数の org への対応)

Mist の環境（org + トークン + リージョン）を 1 つ以上登録し、いつでも有効な環境を切り替えられます。
切り替えると、新しい環境をきれいな状態で始めるために、ローカルにキャッシュしたメトリクスとインサイトを
消去します。タグは環境をまたいで残ります。

### API の認証情報

| 項目 | 説明 |
|-------|-------------|
| API Token | Mist の API トークン。空欄なら既存のトークンをそのまま使います。 |
| Org ID | Mist の organization ID（UUID 形式）。 |
| Region | organization の所在に合う Mist のリージョンを選びます。 |

変更は再起動なしで、**次のポーリング** から反映されます。

#### リージョンの調べ方

リージョンは、Mist ポータルの URL で見分けられます:

| ポータルの URL | リージョン |
|------------|--------|
| `manage.mist.com` | Global 01 |
| `manage.gc1.mist.com` | Global 02 (GC1) |
| `manage.ac2.mist.com` | Global 03 / APAC (AC2) |
| `manage.eu.mist.com` | EMEA 01 (EU) |

リージョンの全一覧は、公式ドキュメントを参照してください:
[Juniper Mist API Endpoint URLs and Global Regions](https://www.juniper.net/documentation/jp/ja/software/mist/automation-integration/topics/topic-map/api-endpoint-url-global-regions.html)

### その他の設定

| 設定 | 説明 |
|---------|-------------|
| Polling Interval | Mist API から AP のデータを取得する間隔（30〜3600 秒） |
| Client Polling Interval | クライアント一覧を取得する間隔（最小 5 分） |
| Log Auto-Save Interval | CSV ログを自動保存する間隔（1〜1440 分） |
| Log Retention Days | CSV ログファイルを保持する日数（1〜365 日） |
| **30-Day Metrics History** | 既定はオフ。オンにすると、SLE と AP 詳細のグラフの選択肢に `30d` が加わり、ローカルのメトリクスの保持期間が延びます（下記を参照） |
| Timezone | すべての時刻のタイムゾーン（例: `Asia/Tokyo`、`UTC`） |
| Monitored Sites | 表示とデータ収集の対象にするサイトの絞り込み |

### メトリクスの保持期間と 30 日の履歴

`mist.db` に保存する AP／クライアントの生のメトリクスは、「Log Retention Days」の対象 **外** です
（その設定はエクスポートした CSV ファイルにだけ効きます）。既定では、データベースを小さく保つために、
生のメトリクスは毎晩（03:00）**7 日** を過ぎたものを削除します。

設定で **30-Day Metrics History** をオンにすると、次の 2 つが変わります:

1. ローカルのメトリクスの保持期間が 30 日になる（毎晩の削除で 7 日ではなく直近 30 日を残す）
2. 次の画面で、`1h / 6h / 24h / 72h` の隣に `30d` ボタンが出る:
   - SLE のカード（サイト詳細と AP 詳細）— Mist API にその場で問い合わせるので、ローカルの保存量は
     増えない
   - AP 詳細の METRICS HISTORY のグラフ — ローカルのデータベースから取得する。30 日のグラフを速く
     表示するため、生のサンプルではなく **1 時間ごとの平均** で自動的に返す（チャネルと帯域幅は平均ではなく
     1 時間ごとの最新の値）

> **注**: オンにすると、特に AP が多くポーリング間隔が短い場合に、データベースが大きくなります。
> オンにする前に確認のダイアログが出ます。オフに戻すと、次の夜の削除で保持期間が 7 日に戻ります。
> 残したい CSV ログは、戻す前にエクスポートしてください。

## 環境 (Mist org) の切り替え

設定の GUI（Environments の欄）から、再起動なしで別の Mist organization に切り替えられます。
`.env` を編集して読み直すこともできます:

```bash
docker compose down
docker compose up -d
```

> **重要**: `docker compose restart` では `.env` を読み直しません。必ず `down` + `up` を使います。

## ポート

| サービス | ホストのポート | コンテナのポート |
|---------|-----------|----------------|
| Frontend (Next.js) | 3007 | 3000 |
| Backend (FastAPI) | 8008 | 8000 |

## Hang AP 検出 (ログのオフライン分析)

`backend/hangap/` は、エクスポートした Mist のログをオフラインで分析します（ネットワークへのアクセスも
LLM の呼び出しもしません）:

- `hangap.loader.load()` は、分割された CSV / XLSX のログファイルを結合して正規化し、重複と
  **欠測**（サンプリングが抜けた期間）を報告します。
- `hangap.detector.detect()` は、クライアント数ゼロの区間 — AP が `connected` のままクライアント数が
  ゼロに留まる区間 — を見つけ、各区間の終わりの前後（既定で ±30 分）の AP イベントを突き合わせます。
- `hangap.neighbors.build_context()` は **周辺 AP の列** を足し、ゼロの区間を「そこに誰もいなかった」
  場合と見分けられるようにします（下記を参照）。

```python
from hangap import detect, load

res = load("/path/to/logs/2026-08-09")
df = detect(res.metrics, res.events, res.gaps,
            rf_neighbors=res.rf_neighbors,
            window_start="2026-08-09 16:00", window_end="2026-08-09 21:00")
```

`gaps` は必ず渡してください。渡さないと、ゼロの区間が欠測の期間をまたいで黙ってつながり、ゼロの
サンプル数が大きくなりすぎます。エラーにはならないので、間違いに気づきにくくなります。実際に抜けた
サンプルがゼロの欠測（サンプリングの揺らぎ。例: 300 秒間隔で 460 秒の空き）では区間を打ち切りません。
打ち切るのは、少なくとも 1 サンプルが抜けた欠測だけです。

区間が始まる条件はただ 1 つ、**直前のサンプルが `num_clients >= 1`** で、このサンプルがゼロのときです。
この規則は欠測の前後でも変わりません — 欠測で打ち切られた区間は、欠測の向こう側で再開しません。欠測の
直後の最初のサンプルは、直前がゼロだからです。欠測をまたぐハングも、欠測の手前の `打ち切り(欠測)` の
区間として報告されます。この規則が無いと、単にずっとゼロの AP が欠測のたびに 1 回ずつ出力されます。
デモ環境では、実際の 479 区間が 2345 区間に膨らみました。

`window_start` / `window_end` はどちらも任意です。どちらかを指定すると、分析は `[window_start, window_end)`
の中のサンプルに限られます。区間の終わり、回復の確認、その後のクライアント数、`AP最大clients`、
サイト全体の合計は、その外を見ません。`window_end` の時点でまだ続いているゼロは `継続中` として報告するので、
ゼロのサンプル数は期間で上限がかかります（5 分間隔で 6 時間の期間なら最大 72 サンプル）。この上限が無いと、
区間は読み込んだデータの許す限り、指定した期間を越えて伸びます — 1 週間分のスタジアムのログに 6 時間の
期間を指定したら、6 日後に終わるゼロの区間が出ました。

イベントの突き合わせだけは例外です: イベントは `zero-end ± event_window` で照合するので、`window_end` より
後のイベントも拾います。イベントはメトリクスとは別のログで、照合の範囲は `event_window` で限られるため、
際限なく広がることはありません。

その結果として、期間の先頭のサンプルには期間内に直前のサンプルが無いので、`window_start` の直後に
ゼロへ落ちた区間は検出されません。これは仕様なので警告にはせず、毎回の実行の分析条件の行に書いています。
それらの区間が必要なら、期間を少し早めに始めてください。

読み込んだデータが指定した期間を実際には覆っていない場合（1 時間ごとの History Log のファイルをつなぐときに
よく起きる）、`detect()` は `UserWarning` を出します — エラーにはしません:

- データの始まりが `window_start` より（少なくともサンプリング間隔 1 つ分）後 → 指定した期間の一部に
  サンプルがまったく無い
- データが `window_end` に届いていない → 末尾の区間は、ログがもっとあれば回復していたかもしれないのに
  「継続中」と誤って分類されることがある
- イベントの収集がメトリクスより遅れている — `metrics-end − events-end` が `log_save_interval` より大きい
  → イベントの収集が止まっている可能性があり、イベントの突き合わせが欠けることがある

イベントの確認では、イベントが期間に届いているかを、わざと **確かめません**。「最後のイベントの時刻」は、
収集がどれだけ新しいかを何も示さないからです: イベントはまばらで（実際のサイトで 11 日に 55 件）、健全な
収集でも最後のイベントが何時間も前なのは普通で、その検査は収集が完全に最新のときにも警告を出していました。
メトリクスの終わりと比べればうまくいくのは、メトリクスにはどの AP にも常にデータがあり、その終わりが収集の
進んだところを本当に示すからです。メトリクスがまったく無ければ比べる相手が無いので、警告は出しません。

### `min_zero_samples` は時間ではなくサンプル数を数える

**サンプリング間隔は環境ごとに違います**（実測: デモ環境で 30 秒、お客様のサイトで 5 分）。そのため既定の
`min_zero_samples=5` は、5 分間隔なら 25 分ですが、30 秒間隔ではわずか **2.5 分** です。間隔が分からないか
混在している場合は、代わりに `min_zero_duration`（時間の長さ）を使ってください — こちらが `min_zero_samples`
より優先されます。`hangap.loader` は AP ごとに推定した間隔を報告するので、まずそれを確認してください。

継続中の区間（`継続中`）とサイト全体の退場の候補（`退場疑い=True`）は、わざと結果に残しています。
絞り込みは呼び出す側に任せます。

### トラフィックの多い AP には短いしきい値 (`検知理由`)

混雑したイベントの最中は周辺のどの AP にもクライアントがいるので、周辺 AP の判定はほぼすべての区間で
通ってしまいます。落ちる直前のクライアント数（と AP のピーク）の方が良い手がかりだと分かりました。
そこで **既定でオン** として、`min_zero_samples` に届かない区間でも、ゼロのサンプルが
`min_zero_samples_high_traffic`（既定 3）以上 **かつ** 直前か直後のクライアント数が `high_traffic_clients`
（既定 5）以上なら報告します。開始の条件、打ち切り、欠測の扱いは変わりません — すでに切り出した区間の
どれを残すかを決めるだけです。`high_traffic_rule=False`（CLI `--no-high-traffic-rule`、API
`"high_traffic_rule": false`）で無効にできます。

最後の列 `検知理由` は、どの規則でその行が残ったかを示します（互いに排他で、最初に当てはまったものが勝ちます）:

| 値 | 条件 |
|---|---|
| `連続ゼロ5回以上` | 通常の規則を満たす（`min_zero_samples` / `min_zero_duration`。ラベルは固定） |
| `高トラフィック(直前)` | そうでなく、直前のクライアント数 >= `high_traffic_clients`（両側が満たすときはこちら） |
| `高トラフィック(直後)` | そうでなく、直後のクライアント数 >= `high_traffic_clients` |
| `高トラフィック(暫定)` | そうでなく、まだ「直後」が無い（`継続中` / `打ち切り`）ので判断を保留している |

`継続中` の区間の `高トラフィック(暫定)` は、より広い期間で実行し直すと決まります（`直後` になるか、外れます）。
**`打ち切り(欠測)` / `打ち切り(AP停止)` では決して決まりません** — 区間がそこで切れているので、直後の
クライアント数がこの先も得られないからです。`min_zero_samples_high_traffic` のしきい値も時間ではなく
サンプル数を数え（3 サンプルは 30 秒間隔では 1.5 分）、`min_zero_duration` を指定してもサンプル数のままです。

### 周辺 AP は RF の隣接ではなく距離で決める

これが無いと、クライアント数ゼロの区間を「単にそこに誰もいなかった」場合と見分けられません。
X の周辺 AP とは、**同じ `map_id`** で、`x_m` / `y_m` のユークリッド距離が近い順に `neighbor_count` 台、
かつ `max_distance_m` 以内の AP です。別のマップの AP は決して周辺になりません（座標系が違うので距離が
存在しません）。上限の内側に AP が無い場合や、AP に座標がまったく無い場合（例: 古い 33 列の
`ap_metrics_v1` 形式のログ）は、判定は `判定不能` になります。これは周辺 AP がゼロ台という意味では
**ありません**。

これは仮定ではなく実測に基づいています。実際の 250 台 / 7 マップのサイトで: RF の隣接の 49.8 % は別の
マップにあり、RSSI の上位 N と距離の上位 N が一致したのは 46.2 % だけ（N=4）、RSSI の上位 N は平均 18.9 m
離れていたのに対し距離の上位 N は 11.9 m、RF の隣接のうち両方向で観測されたのは 28.7 % だけでした。
答えたいのは「*その場所に* 人がいたか」であり、物理的な近さの方がよく答えます。`周辺AP RF隣接数` は
**参考の列** です — 距離で選んだ周辺 AP のうち、何台が `rf_neighbors` にも現れるかを示します。判定には
影響せず、`rf_neighbors` を読み込んでいないときは空欄になります（エラーにはなりません）。

結果には 8 列が追加されます。既存の 22 列の名前と順序は変わりません。`周辺AP端末数` は、各周辺 AP の
**区間中（ゼロの始まりからゼロの終わりまで）の `num_clients` の平均** で、`周辺AP判定` は
`周辺AP端末数合計 >= neighbor_client_threshold` のとき `周辺に端末あり` になります。`継続中` や `退場疑い` と
同じく、この判定は行を絞り込みません — 読む人が判断するための材料です。

**周辺のクライアント数はすべて実測で、推定はしません。** AP のポーリングの位相はそろっていないので、短い
区間では周辺 AP のサンプルが期間のすぐ外に落ちることがあります。そのため照合の期間を、両側に **その AP の
推定サンプリング間隔の半分** だけ広げます — 半分なのは、それより広げると隣のポーリング周期に届き、本当に
区間外の値が平均に混ざるからです。広げた期間にも周辺 AP のサンプルが無ければ、前の値で埋めずに `実測なし`
として報告し、`周辺AP端末数合計` からは除きます（0 として足すと「周りに誰もいなかった」と読めてしまうため）。
`周辺AP実測なし数` は、それが何台の周辺 AP で起きたかを示します。`--explain` は数値の代わりに `実測なし` を
表示するので、画面に出る理由は常に実際の測定までたどれます。

> **既定値は暫定です。** `neighbor_count=4`、`max_distance_m=25`、`neighbor_client_threshold=1.0` は、
> 実際のサイトのデータに合わせて調整するための出発点で、確定した値ではありません。`--explain <AP_NAME>`
> （繰り返し指定できます）で区間ごとの理由を表示し、しきい値があなたのデータで成り立つか確認してください。

### 打ち切られた区間についてのデータ品質の警告

検出した区間のうち `--truncated-warn-ratio`（既定 0.3）を超える割合が `打ち切り(欠測)` で終わった場合、
`analyze` はその割合を含む警告を表示し、出力ファイル（xlsx の警告行と CSV の `_summary.txt`）にも記録します。
結果だけを受け取った人が読み違えないようにするためです。割合が高いのはログの収集が途切れがちだったことを
意味し、その結果は分析の根拠になりません — 件数だけではそれが分かりません。

```bash
python -m hangap analyze /path/to/logs --out ./out \
    --neighbor-count 4 --max-distance-m 25 --neighbor-client-threshold 1.0 \
    --truncated-warn-ratio 0.3 --explain AP04
```

### 分析するサイトの選び方

`--site <site_id|site_name>`（繰り返し指定できます）で分析をそれらのサイトに限ります。省略するとログにある
全サイトが対象です。選択はローダーで、間隔の推定と検出の **前に** 適用するので、レポートと結果は同じデータを
説明します。サイトを選んでも派生の列は変わりません: サイト全体の傾向（`退場疑い`）は `site_name` ごと、
周辺 AP の判定は `map_id` ごとに集計しており、どちらもすでにサイトの範囲に収まっているからです。`ap_events`
は絞り込みません — イベントは AP 名で AP ごとに照合するので、他のサイトのイベントが結果に入ることはありません。
ログに無いサイトは入力エラーになり、見つからなかったサイトを示します。選んだサイトは分析条件に記録されるので、
保存した結果でも何を対象にしたかが分かります。Hang AP のページでは、サイト（または「全サイト」）を選ぶまで
実行ボタンは押せません — 選択の目的は他のサイトの区間で表が水増しされるのを防ぐことなので、暗黙には何も
分析しません。ログにサイトが 1 つしか無いときは自動で選ばれます。

`GET /api/hangap/sites` は、ログに実際に含まれるサイト — `site_id`、`site_name`、AP の台数、覆っている期間 —
を一覧にするので、UI はそれを選択肢として出せます。これは **`/api/sites` からではなくログから** 作ります:
環境を切り替えた後も `data/logs` にはもう監視していないサイトが残っており、監視中の一覧から選択肢を作ると
それらのログを分析できなくなるからです。各 `ap_metrics` ファイルから必要な 4 列だけを読み、結果をプロセス内に
キャッシュします（ファイルの追加や変更で無効になります。`?refresh=true` で読み直しを強制します）。

```bash
python -m hangap analyze /path/to/logs --out ./out --site "Head Office" --site "Branch A"
curl -s localhost:8008/api/hangap/sites
curl -s -X POST localhost:8008/api/hangap/analyze -H 'Content-Type: application/json' \
     -d '{"sites": ["<site_id>"]}'
```

### 「データがまったく無い」は「何も検出しなかった」ではない

ローダーが **`ap_metrics` の行を 1 行も** 読めなかった場合、その実行はエラーです — `analyze` は終了コード 1 で
終わり、API のジョブは `failed` で終わります。メトリクスを読めたうえでハングを検出しなかった場合は、通常の
結果のままです（終了コード 0 / `done`、0 行）。件数だけでは両者は同じに見え、ログのディレクトリが無いことを
「ハングなし」と読む間違いの方が起きやすいからです。

### API からのオンデマンド分析

同じ分析を、このダッシュボード自身の `data/logs` に対して `/api/hangap` で実行できます。要求があったときだけ
始まり、スケジュールでは何も分析しません。5,000 以上のファイルを読むのはリクエストよりはるかに時間がかかるので、
進捗をポーリングする非同期のジョブで、**同時に動くジョブは 1 つだけ** です（2 つ目の要求には、動いている
`job_id` とともに 409 を返します）。結果はプロセス内にだけ持ち、`mist.db` には入れません: 最大 3 ジョブで、
終わってから 1 時間で破棄します。ジョブの作業ファイルは `tempfile` のディレクトリに置き、`data/logs` には
決して置きません — そこに書くと、次の分析が自分の出力を入力として読んでしまうからです。

```bash
curl -s -X POST localhost:8008/api/hangap/analyze -H 'Content-Type: application/json' -d '{}'
curl -s localhost:8008/api/hangap/jobs/<job_id>            # status / phase / summary / warnings
curl -s 'localhost:8008/api/hangap/jobs/<job_id>/result?offset=0&limit=100&status=回復&sort=ゼロ開始&order=desc'
curl -s 'localhost:8008/api/hangap/jobs/<job_id>/download?format=xlsx' -o result.xlsx
curl -s -X DELETE localhost:8008/api/hangap/jobs/<job_id>
```

結果の行は、`filter=<column>:<operator>:<value>` を繰り返し指定して列ごとに絞り込めます。演算子は列によって
決まります（`hangap.table` が 31 列のすべてを分類し、応答はその分類を `column_kinds` / `enum_choices` として
返すので、UI が定義し直すことはありません）: テキストは `contains`、値の集合が決まっている列は `in`
（繰り返すと複数選択 — 同じ列は OR）、数値は `min` / `max`、時刻は `from` / `to`、真偽値は `is` です。
異なる列は AND で、絞り込みはサーバー側で行うので、ページングや並べ替えと組み合わせられます。
**ダウンロードは絞り込みをまったく反映しません** — 分析が書いたファイルを、常に全行・全 31 列で返します。

```bash
curl -s -G 'localhost:8008/api/hangap/jobs/<job_id>/result' \
  --data-urlencode 'filter=ap_name:contains:AP-01' --data-urlencode 'filter=回復状況:in:継続中' \
  --data-urlencode 'filter=連続ゼロ回数:min:5' --data-urlencode 'filter=退場疑い:is:true'
```

リクエストの本文は CLI と同じ条件を受け付けます（`from`、`to`、`sites`、`min_zero_samples`、
`min_zero_duration`、`high_traffic_rule`、`min_zero_samples_high_traffic`、`high_traffic_clients`、
`event_window_minutes`、`exodus_threshold`、`gap_factor`、`neighbor_count`、
`max_distance_m`、`neighbor_client_threshold`、`truncated_warn_ratio`）。どの項目も任意で、既定値は CLI と
同じです。どちらの経路も `hangap.analysis` を呼ぶので、ダウンロードしたファイルは CLI が書くものとバイト単位で
同じです — xlsx の条件・警告・回復した行の塗りも含めて。

### 保存した分析結果

`done` で終わったジョブは、タイムスタンプを共有する 3 ファイルの **セット**
`hangap_result_<YYYYMMDD_HHMMSS>.{xlsx,csv,json}` として、自動で `data/hangap_results/` に保存されます。
xlsx と csv はジョブが書いたもののコピー（ダウンロードと同じバイト）で、json にはファイル名に入らないもの —
区間の件数、回復／周辺 AP の内訳、分析条件、警告の件数、データの期間 — を入れます。`failed` で終わった
ジョブ（タイムアウト、`ap_metrics` がゼロ）は何も保存しません。Hang AP のページはセットを新しい順に並べ、
行をクリックすると、新しい結果と同じ表のコンポーネントでその結果を表示します — ページング、並べ替え、
絞り込み、列の順序がすべて使え、過去の結果を新しいものと取り違えないよう、保存した時刻を表示します。

`results/<name>/rows` は保存した csv を読み戻し — **分析を実行し直すことはありません** —
`jobs/<job_id>/result` と同じ形で返すので、UI に専用の分岐は要りません。

```bash
curl -s localhost:8008/api/hangap/results
curl -s 'localhost:8008/api/hangap/results/hangap_result_20260816_101500/rows?offset=0&limit=100'
curl -s 'localhost:8008/api/hangap/results/hangap_result_20260816_101500/download?format=xlsx' -o result.xlsx
curl -s -X DELETE localhost:8008/api/hangap/results/hangap_result_20260816_101500
```

ローテートは保存のたびに直後に動き、わざと自己完結にしています: 読むのも消すのも `data/hangap_results/` の
中だけで、合計サイズの計算に入れるのは自分が消せるファイルだけ、最も新しいセットは決して消しません。
セットは古い順に、**セット単位で** 消していき、両方の上限を満たすまで続けます。

| 変数 | 既定値 | 意味 |
|---|---|---|
| `HANGAP_RESULTS_MAX_FILES` | `50` | 残す結果の **セット** の数（xlsx+csv+json = 1 セット） |
| `HANGAP_RESULTS_MAX_TOTAL_MB` | `500` | `data/hangap_results/` の合計サイズの上限 |

`data/hangap_results/` はログの走査から除外しているので（`hangap.loader.EXCLUDED_DIR_NAMES`）、保存した結果が
次の分析の入力として読まれることはありません。

## フロアピーク分析 (フロアごとの最も混んだ瞬間)

`backend/floorpeak/` は Hang AP とは別の問いに答えます: **あるサイトの期間内で、最も混んだのはどの瞬間で、
その瞬間にフロアのどの AP がクライアントを抱えていたか。** 収集した同じ CSV ログをオフラインで読み
（ネットワークへのアクセスも LLM の呼び出しもしません）、`ap_metrics` を読むために `hangap.loader` を
再利用する以外は `hangap` とコードを共有しません — 同じログを 2 通りに解釈してはならないからです。

### ピークの選び方

サンプルは **合計する前にバケットに分けます**。AP のタイムスタンプは実際にはほぼそろっていますが、数秒の
揺らぎがあります。生のタイムスタンプで合計すると「たまたま最も多くの AP が同じ秒に落ちたサンプル」が勝ち、
本当のピークを取り逃がします。バケットの幅は `hangap.loader` が推定するサンプリング間隔（この環境では 300 秒）
です。推定できなければ floorpeak は 300 秒にフォールバックし、**警告でそれを伝えます**。バケット内では AP ごとに
最新の行を使い、合計が同点なら **最も早い** バケットを選び、期間は半開区間 `[from, to)` です。停止している AP は
0 として数え、特別扱いしません。

`--at` は、代わりに指定した瞬間に最も近いバケットを選びます。選んだバケットが `3 × bucket_seconds` より離れて
いれば、エラーではなく警告です。**`--at` は `--from` / `--to` を無視します**（先に期間を狭めると「最も近い
バケット」が期間の端に張り付き、選択を説明できなくなるため）。無視したことは分析に警告として記録されます。

### フロア名の解決

`ap_metrics` には `map_id` はあっても読めるフロア名は無く、その CSV のスキーマは変えません（Hang AP の分析と
仮名化はどちらもヘッダの完全一致でファイルの種類を判定するため）。フロア名は 1 時間ごとの
`floormap_*_summary.csv` から取ります。その行は（map_name × バンド × チャネル）で、`ap_list` にはそのバンド／
チャネルの AP だけが入っています。

1. ピークに最も近い `floormap_*_summary.csv` を **1 つだけ** 読みます（1 時間ごとの収集なのでずれは最大 30 分
   ほどで、フロアの配置は分単位では変わりません）。候補はファイル名のタイムスタンプで選び、ファイル自身の
   `timestamp` 列で確かめます。
2. 行を `site_name` で絞り込み（そのファイルには `site_id` がありません）、すべての `ap_list` を分割して
   `ap_name → map_name` を作ります。**バンドでは絞り込みません** — そうしないと、片方のバンドにしか現れない
   AP が落ちてしまいます。
3. その対応をピークの瞬間の `ap_metrics` と突き合わせて `map_id → map_name` を導き、**各 AP のフロアは最終的に
   その `map_id` で決めます。** これが設計の要点です: 無線がすべて止まっている AP はどの `ap_list` にも現れ
   ませんが、それでも正しいフロアに入ります。
4. 1 つの `map_id` が複数の名前を指す場合は多数決をとり、警告します。空や未知の `map_id` は `（未割当）` に
   なります — 独立したフロアとして残し、落とさず、警告で件数を示します。ピークから 24 時間より離れた
   フロアマップはまったく使いません: すべての AP が `（未割当）` になり、警告で理由を伝えます。

### CLI

```bash
python -m floorpeak analyze --logs /path/to/logs --site <site_id> \
  --from '2026-08-18 08:00' --to '2026-08-18 20:00' --out ./out
python -m floorpeak analyze --logs /path/to/logs --site 'Head Office' \
  --at '2026-08-18 14:00' --floor 'Head Office 5F' --out ./out
```

サイトは **必須で 1 つだけ** です — 「サイト全体のピーク」は複数のサイトをまたぐと定義できません。出力は
`floorpeak_result_<stamp>.{xlsx,csv}` と `_summary.txt` です。csv にはサイトの全 AP（約 250 行）が入ります。
フロアを選んで上位 20 台に絞るのは表示の仕事で、分析の仕事ではないからです。列名は ASCII（`ap_name, mac,
model, num_clients, status, map_id, map_name, x_m, y_m, rank_in_floor`）なので、後で仮名化の対象に加えても
非 ASCII の漏れ検査に引っかかりません。`rank_in_floor` はフロアごとの `num_clients` の降順で、同点は `ap_name`
で決めるので、実行のたびに順序が入れ替わることはありません。

xlsx には 2 つのシートがあります。**`chart`** は選んだフロアの上位 20 台を横棒の `BarChart` で描きます。棒は
1 系列で、AP の機種ごとにデータ点の色を変えます。Excel の凡例は 1 系列では機種名を出せないので、凡例は
グラフの隣に塗ったセルで描きます。**`data`** には全フロアの全行と、条件と警告が入ります。ファイルはフロアごとに
分けません — どのフロアのグラフかはシートに書いてあります。

### API

```bash
curl -s localhost:8008/api/floorpeak/sites
curl -s -X POST localhost:8008/api/floorpeak/analyze -H 'Content-Type: application/json' \
  -d '{"site":"<site_id>","from":"2026-08-18 08:00","to":"2026-08-18 20:00"}'
curl -s localhost:8008/api/floorpeak/jobs/<job_id>            # status / phase / meta / warnings
curl -s localhost:8008/api/floorpeak/jobs/<job_id>/result     # rows + meta + warnings
curl -s 'localhost:8008/api/floorpeak/jobs/<job_id>/download?format=xlsx&floor=<map_name>' -o peak.xlsx
curl -s localhost:8008/api/floorpeak/results
curl -s localhost:8008/api/floorpeak/results/floorpeak_result_20260818_140000/rows
curl -s -X DELETE localhost:8008/api/floorpeak/results/floorpeak_result_20260818_140000
```

本文は `site`（必須）、`from`、`to`、`at` を受け付けます。未知の項目は黙って無視せず 400 にします。同時に動く
ジョブは 1 つだけ（それ以外は 409）、結果はプロセス内にだけ持ち、CLI と API はどちらも `floorpeak.analysis` を
通るので、ダウンロードした csv は CLI が書くものとバイト単位で同じです。その場で作るのは `?floor=` だけです —
xlsx のグラフは 1 フロアしか出せないので、ダウンロード時に見ているフロアでそのシートを描き直します。指定しな
ければ保存済みのファイルが返ります。`results/<name>/rows` は保存した csv と json を読み戻し、**分析を実行し直す
ことはなく**、`jobs/<job_id>/result` と同じ形で返します。

`meta` には、推測なしでグラフを読むのに必要なものがすべて入ります: サイト、指定した期間、`selected_by`
（`auto` / `manual`）、ピークの時刻とそのバケット内の実際のサンプルの範囲、サイト全体のクライアント数の合計、
`bucket_seconds`、使ったフロアマップのファイルとピークからの離れ具合、フロアの一覧、UI が塗りに使う機種→色の
表（バックエンドで 1 か所だけ定義）。

結果は `data/floorpeak_results/` に `floorpeak_result_<YYYYMMDD_HHMMSS>.{xlsx,csv,json}` として保存し、Hang AP と
同じセット単位のローテートを、**独自の** 上限で行います。そのため、どちらの分析も相手の記録をローテートで
消すことはありません。`floorpeak_results` は `hangap.loader.EXCLUDED_DIR_NAMES` に入っているので、保存した
結果が入力として読み戻されることはありません。

| 変数 | 既定値 | 意味 |
|---|---|---|
| `FLOORPEAK_RESULTS_MAX_FILES` | `50` | 残す結果の **セット** の数（xlsx+csv+json = 1 セット） |
| `FLOORPEAK_RESULTS_MAX_TOTAL_MB` | `500` | `data/floorpeak_results/` の合計サイズの上限 |

## RRM / RADAR チャネル変更分析

`backend/rrm/` は、**`ap_events` を主なデータ源として扱う** 最初の分析です（Hang AP は補助としてしか使って
いませんでした）。期間内のサイトの集合について、次に答えます: **RRM はどれくらいの頻度で、なぜチャネルを
変えたか、そのとき AP にクライアントが何台いたか。** 収集した同じ CSV ログをオフラインで読み（ネットワークへの
アクセスも LLM の呼び出しもしません）、ログを読むために `hangap.loader` を再利用する以外は `hangap` /
`floorpeak` とコードを共有しません。

### チャネル変更として数えるもの

`pre_channel != channel` の `AP_RRM_ACTION` の行だけです。3 つの分類に分けます:

| 分類 | 規則 |
|---|---|
| `RADAR` | `reason = radar-detected` |
| `POST_RADAR` | `reason = post-radar` |
| `RRM` | それ以外のすべての理由（`scheduled-site-rrm`、`interference-*`、`auto-channel-selection` など） |

`post-radar` を独立した分類にしたのは、他の 2 つのどちらに入れても実態を誤って伝えるからです — それは
レーダー検出の後の後始末で、検出そのものでも通常の RRM でもありません。

`pre_channel == channel` の行はチャネル変更では **ありません**。定期的な RRM が状況を評価し、今のチャネルを
維持すると決めたもので、正常な動作であり故障ではありません。分類ごとに **no-op** として別に数え、詳細の表には
残します。隠すと、RRM が動いていること自体が見えなくなるからです。

### レーダー検出は独立して数える

`AP_RADAR_DETECTED` には独自の `pre_channel → channel` があり、実際のログでは一部の検出に **対応する
`AP_RRM_ACTION` がまったくありません**。そのため `AP_RRM_ACTION` だけを数えるとレーダーのイベントを取りこぼし
ます。まとめには、検出の件数、そのうちチャネルが変わった件数、対応する動作が無かった件数（同じ AP で、
±300 秒以内に `reason = radar-detected` の `AP_RRM_ACTION` があるか）を出します。近くに動作が 3 件ある検出も
**1 件** の検出です — 照合は検出ごとに決め、動作ごとには決めません。

`AP_CONFIG_CHANGED_BY_RRM` には `reason` が無く、`AP_RRM_ACTION` とほぼ同じ件数で現れるので、分析には **使い
ません**。それでも件数は参考値として表示し、今後の判断の材料になるようにしています。

### 前後のメトリクス

各イベントについて、同じ AP（`ap_mac` で照合）の `ap_metrics` から **直前の 1 サンプルと直後の 1 サンプル** を
取ります — 平均はとりません。平均をとると、変更がもたらしたものそのものがならされてしまうからです。「前」は
イベントより厳密に早い最後のサンプル、「後」はイベントと同時かそれより後の最初のサンプルです。サンプリング
間隔は `hangap.loader` の推定（この環境では 30 秒）を使い、推定できなければ 300 秒にフォールバックして
**警告でそれを伝えます**。

`match_status` は、行を照合できなかった理由を記録します: `no_before`、`no_after`、`too_far`（サンプルが間隔の
3 倍以上離れている）、`no_ap`（その AP にサンプルがまったく無い）。これらの行は空きが見えるように生の値と
タイムスタンプを残しますが、**差分は空にし**、まとめでは *未照合* として数えます。何も落としません。

同じ AP の別のチャネル変更のイベント（`AP_RRM_ACTION` か `AP_RADAR_DETECTED`、どのバンドでも）が前→後の
間に入る行には `contaminated` の印を付けます。使用率は 3 バンドすべてについて出すので、別のバンドの変更も
数値を動かすからです。汚染された行は **残して印を付け**、削除しません — 目的は、どの行を信用できないかを
示すことです。

`impact_clients` は `clients_before`、つまりチャネルが変わる直前に AP に接続していたクライアントの数です。
影響の集計の合計は、実際にチャネルが変わった行だけを数えます。

### 出力

csv/xlsx の列は固定です（ASCII なので、将来の仮名化のスキーマに加えても非 ASCII の漏れ検査に引っかかりません）:

```
event_timestamp, classification, reason, site_name, ap_name, ap_mac, band,
pre_channel, post_channel, channel_changed,
before_timestamp, after_timestamp, match_status, contaminated,
clients_before, clients_after, clients_delta,
util_24_before, util_24_after, util_24_delta,
util_5_before,  util_5_after,  util_5_delta,
util_6_before,  util_6_after,  util_6_delta,
impact_clients
```

**チャネルの差分** の列はわざと設けていません: 36→52 の「+16」には物理的な意味が無いので、代わりに
`pre_channel` と `post_channel` を並べて表示します。

xlsx には 3 つのシートがあります — `chart`（1 時間ごとのチャネル変更の積み上げ棒と、分類ごとの影響）、`data`
（すべての詳細の行）、`summary`（分類ごと、サイトごと、AP ごとと、1 時間ごとの全系列）。グラフに読みやすく
収まる数より 1 時間のバケットが多い場合は、グラフを最近のものに限り、**シートにそう書きます**。全系列は
`summary` と csv に残ります。

### CLI

```bash
python -m rrm analyze --logs /path/to/logs --out ./out            # every site
python -m rrm analyze --logs /path/to/logs --out ./out   --site 'Site A' --site 'Site B'   --from '2026-08-20 00:00' --to '2026-08-22 00:00'
```

`--site` は繰り返し指定でき、`site_id` か `site_name` を受け付けます。省略すると全サイトを分析します。
フロアピークと違ってサイトを 1 つに限る必要はありません。ここでは「サイトのピーク」のようにサイトごとに定義
されるものが無いからです。終了コード: `0` 正常、`1` 入力エラー（未知のサイト、読めないログ、`ap_events` が
まったく無い）、`2` 出力エラー。

### API

```bash
curl -s localhost:8008/api/rrm/sites
curl -s -X POST localhost:8008/api/rrm/analyze -H 'Content-Type: application/json' \
  -d '{"sites":["<site_id>"],"from":"2026-08-20 00:00","to":"2026-08-22 00:00"}'
curl -s localhost:8008/api/rrm/jobs/<job_id>            # status / phase / meta / warnings
curl -s localhost:8008/api/rrm/jobs/<job_id>/result     # rows + meta + warnings
curl -s 'localhost:8008/api/rrm/jobs/<job_id>/download?format=xlsx' -o rrm.xlsx
curl -s localhost:8008/api/rrm/results
curl -s localhost:8008/api/rrm/results/rrm_result_20260822_231245/rows
curl -s -X DELETE localhost:8008/api/rrm/results/rrm_result_20260822_231245
```

CLI と API は `rrm.analysis` を通るので、ダウンロードした csv は CLI が書くものとバイト単位で同じです。
`results/<name>/rows` は保存した csv と json を読み戻し、**分析を実行し直すことはなく**、`jobs/<job_id>/result`
と同じ形で返します。同時に動くジョブは 1 つだけです（2 つ目の POST には、動いている `job_id` とともに 409 を
返します）。

空の期間は **失敗ではなく結果** です: 期間中に RRM が動かなければ、ジョブは 0 行で完了し、その旨の警告を出します。
「ログに `ap_events` がまったく無い」は失敗です。分析するものが何も無かったことを意味するからです。

結果は `data/rrm_results/` に `rrm_result_<YYYYMMDD_HHMMSS>.{xlsx,csv,json}` として保存し、Hang AP やフロアピークと
同じセット単位のローテートを、**独自の** 上限で行います。そのため、どの分析も他の分析の記録をローテートで消す
ことはありません。`rrm_results` は `hangap.loader.EXCLUDED_DIR_NAMES` に入っているので、保存した結果が入力として
読み戻されることはありません。

| 変数 | 既定値 | 意味 |
|---|---|---|
| `RRM_RESULTS_MAX_FILES` | `50` | 残す結果の **セット** の数（xlsx+csv+json = 1 セット） |
| `RRM_RESULTS_MAX_TOTAL_MB` | `500` | `data/rrm_results/` の合計サイズの上限 |

## パケットキャプチャ (5GHz 無線の確認)

**パケットキャプチャ** のページ（`/pcap`）は、特定の 1 つの故障を探します: AP はオンラインなのに、**5GHz 無線が
完全に止まっている** ために端末が接続できない状態です。そうなった無線はフレームを 1 件も取れず、たいていは
再起動で戻ります。このページは Mist API で短い 5GHz の radiotap キャプチャを打ち、AP の無線ごと・フレームの
種別ごとに件数を数え、何も取れなかった無線をハイライトします。

### 必要なもの

- **Helpdesk 以上の権限の Mist トークン。** 読み取り専用のトークンではキャプチャを起動できません
  （Mist が 403 を返します）。用意の方法は 2 つです:
  - **推奨:** 標準のトークンは読み取り専用のままにし、ページで別の **キャプチャ用トークン**（Helpdesk）を
    登録する。標準のトークンはポーリングで常に使い、`data/mist.db` に保存されるので、書き込みの権限は
    持たせない方が安全です。
  - または、環境の標準のトークンを Helpdesk 権限のものにする。キャプチャ用トークンは任意で、未設定なら
    標準のトークンを使います。
    キャプチャ用トークンはキャプチャの起動・停止・状態の確認にだけ使い、ファイルの一覧とダウンロード、
    AP の統計の取得には標準のトークンを使います。
- **`SETTINGS_SECRET` の設定が必要です**（[管理パスワード (`SETTINGS_SECRET`)](#管理パスワード-settings_secret) を参照）。
  設定が無いと、実行の開始・キャンセル・削除と、キャプチャ用トークンの登録・削除は拒否されます。

トークンに権限が無い場合、実行は「キャプチャには Helpdesk 以上の権限のトークンが必要です」という案内とともに
中止されます。何も起動していないので、止めるものもありません。

### AP の選び方は 2 通り

1. **サイト全体** — 選んだサイトのすべての AP。
2. **端末がいない AP** — 過去 24 時間の中から時間帯を（1 時間単位で）選び、その間 **5GHz の端末がいなかった**
   AP を一覧にし、チェックしたものだけをキャプチャします。判定には、収集したクライアントのメトリクスを
   10 分ごとのバケットで使います。収集がバケットの半分に満たない AP は「判定不可」と表示し、既定ではチェック
   しません。サイト全体で端末の記録が無い時間帯は判定に使いません。そのときは収集そのものが動いていなかった
   からです。

### 実行の流れ

- 5GHz のチャネルが重なる AP は **別のグループ** に分け、グループを順にキャプチャします。こうすると、取れた
  フレームをどれも 1 本の無線に帰属できます。1 回の実行の所要時間はおよそ `グループ数 × (秒数 + 5)` 秒です。
- キャプチャの長さ: **既定 10 秒**、3〜30 秒を指定できます。
- **1 つのサイトで同時に動かせるキャプチャは 1 本だけ** です（Mist の制限）。他の人のキャプチャがすでに動いて
  いれば、実行は中止します — そのキャプチャを **止めることはありません**。
- このアプリが起動したキャプチャは、このアプリが止めます。停止を確かめられなかったキャプチャは次の起動時に
  止め、Mist 自身も 60 秒後に止めます。
- 実行はページからキャンセルできます。

### 結果の読み方

| 色 | 判定 | 意味 |
|---|---|---|
| 赤 | 停止の疑い | 0 件、**かつ** 他のグループで同じ主チャネルの AP のどれも、この無線のビーコンを受信していない |
| 黄 | 要確認 | 0 件だが、他の AP がビーコンを受信している、または相互確認できる同じ主チャネルの AP が無い |
| 灰 | 判定不可／未計測 | 実行中にチャネルが変わった、またはそのグループのキャプチャが失敗した |
| （なし） | 正常 | フレームを取れた |

AP 自身のビーコンは、その AP 自身のキャプチャには **入りません**。そのため、静かなチャネル（端末がおらず、
同じチャネルの隣接 AP も無い）にある正常な無線でも 0 件になることがあります — だから 0 件だけでは黄にとどめ、
赤にするには他の AP による相互確認を必要としています。

各判定の理由は日本語か英語で表示します。この変更より前に保存した結果は、保存されていたままの理由（英語）を
表示します。

### その他

- 私たちの試験では、キャプチャ中に目立った端末の切断は見られませんでしたが、影響が無いことを保証するもの
  ではありません。
- dual-5GHz の AP の 2 本目の無線は、グループ分けと帰属にだけ使い、判定からは除きます。
- キャプチャのファイル（pcapng）は `data/pcaps/` に **7 日間**、合計 **2 GB** を上限に保存します
  （`PCAP_RETENTION_DAYS`、`PCAP_MAX_TOTAL_BYTES`）。ファイルには実際の MAC アドレスが入っているので、
  デモ用マスクがオンの間は画面のダウンロードボタンを無効にします。API 自体はマスクを確かめず、下記の
  `SETTINGS_SECRET` の規則に従います。
- 保存したファイルはオフラインでも分析できます: `python -m pcap analyze <file.pcapng> --radios <radios.json>`
  （`backend/` で実行。`radios.json` は AP の無線とそのチャネルの一覧）。

## データの保存

データはすべて `./data/` ディレクトリに保存します:
```
data/
├── mist.db           # SQLite データベース（メトリクス、設定、認証情報、タグ、インサイト）
├── logs/             # 自動保存した CSV ログ（AP / SLE / クライアントのメトリクス、フロアマップのまとめ）
├── hangap_results/   # 保存した Hang AP の分析結果（実行ごとに xlsx + csv + json、ローテートあり）
├── floorpeak_results/ # 保存したフロアピークの分析結果（実行ごとに xlsx + csv + json、ローテートあり）
├── rrm_results/      # 保存した RRM / RADAR の分析結果（実行ごとに xlsx + csv + json、ローテートあり）
├── pcaps/            # パケットキャプチャのファイル（pcapng、7 日 / 2 GB）
└── snapshots/        # スナップショットのデータベースファイル（最大 2 枠）
```

### CSV ログのローテート (`data/logs/`)

ローテートは自動保存のジョブのたびに動き、ファイルシステムだけで完結します: 数えるファイルは、ちょうど消せる
ファイル — `data/logs/` の **直下** のすべてのファイル — です（`data/hangap_results/` のようなサブディレクトリは
走査も変更もしません）。ファイルは mtime の古い順に、まず経過日数で、次にサイズの上限で消し、種類
（`ap_metrics`、`sle_metrics`、`client_metrics`、`floormap`、`ap_events`、`rf_neighbors`）ごとに最新の `10`
ファイルは決して消しません。`ap_metrics` のファイルを消すとその `Snapshot` の行も消え、`Snapshot` の行が無い
ファイルもローテートの対象です。

**削除は既定で無効です。** ジョブは消す *予定の* ものをログに出すだけで止まります。有効にする前に、その
`[ROTATE][DRY-RUN]` の行を確認してください。

| 変数 | 既定値 | 意味 |
|---|---|---|
| `LOG_ROTATE_DRY_RUN` | `1` | `1` = 削除の予定をログに出すだけ。実際に消すには `0` にする |
| `LOG_MAX_TOTAL_MB` | `5000` | `data/logs/` 直下のファイルの合計サイズの上限 |

保持期間は、設定の GUI の **log retention**（既定 30 日）で決まります。

## 仮名化ダウンロード

CSV ログ（履歴ページ）と保存した Hang AP の分析結果は、ベンダーとの共有や資料作成のために **仮名化** した形で
ダウンロードできます。

- 履歴: ファイルを 1 つ以上選び、**仮名化ダウンロード**（複数のファイルは ZIP で返り、1 回の要求で最大 50 件）。
- Hang AP → 保存した結果: 各行の **仮名化 csv**。`xlsx` には対応して *いません* — 先頭の 3 行は、サイト名、
  `site_id`、タイムスタンプを含む自由形式のタイトル／条件／警告の文で、列のホワイトリストでは覆えないからです。

変換は **ダウンロードのとき** に行い、仮名化したコピーを `data/logs` に書くことはありません。AP 名、サイト名、
MAC アドレス、IP、SSID、ホスト名、フロアマップ名は安定した仮名（`AP_0001`、`SITE_001` など）に置き換え、
すべてのタイムスタンプは一定のオフセットでずらします。出力は返す前に検証します（漏れ検査）: 変換されていない
ものが見つかれば、要求は `422` で失敗し、**ファイルは返しません**。

**これは仮名化であって、匿名化ではありません。** AP の台数、クライアント数、イベントのパターンは残るので、
再識別のリスクはゼロではありません。

### ソルトと対応表がすべての要

一貫性（「同じ AP には常に同じ仮名」）は 2 つのファイルで保証しています:

```
data/.pseudonym_salt.json    # salt + time offset, mode 0600
data/.pseudonym_map.json     # original value -> sequence number, mode 0600
```

これらは `data/` に置いています — わざと **`data/logs` の外** なので、ログの API から一覧に出たり取得されたり
することはありません。`data/` は git の管理外で、両方のファイル名も名前で除外しています。

**これらのファイルを失うと復旧できません。** 新しいファイルが作られ、同じ AP に別の仮名が付くので、以前に共有
したものと以後に共有するものを突き合わせられなくなります。リポジトリの外の安全な場所にバックアップしてください。

### 復元 (再識別)

仮名化してローカルで加工・結合したファイルは、実際の値に戻せます: 履歴タブの **仮名化を復元**（加工した
ファイルをアップロード）、または

```bash
cd backend
python -m pseudonymizer restore merged.csv --out ~/restored
```

入力はすでに加工されたファイルなので、列のホワイトリストは使えません。復元は `data/.pseudonym_map.json` に
基づく単純なテキストの置換（長い仮名から順に、単語の境界で）と、時刻のずらしの逆変換です。対応表に無い値 —
加工の過程で作った集計やラベル — はそのまま通します。`vlan_id` は復元できません: その仮名はただの整数で、実際の
データと見分けられないからです（必要なら `--keep-vlan` を付けて仮名化してください）。実行のたびに置換の件数の
レポートを出し、仮名らしい文字列が残っていれば — 値ではなく件数と位置で — 警告します。古い対応表や、別の
ソルトで仮名化したファイルには、これで気づけます。

アップロードは一時ディレクトリで処理して、その後に削除します。`data/` の下には何も書きません。**復元した
ファイルには実際の名前、MAC、IP、実際のタイムスタンプが入っています** — 元のログと同じように扱ってください。

詳細、列ごとの規則、CLI での同等の操作: [`backend/pseudonymizer/README.md`](backend/pseudonymizer/README.md)。

## セキュリティに関する注意

- `.env` は `.gitignore` で git の管理から除外しています — **コミットしないでください**
- `data/`（SQLite データベース、CSV ログ、仮名化のソルト／対応表）も除外しています — **コミットしないでください**
- API トークンや Org ID をコードや README に直接書くことは **絶対に** しないでください
- データベースに保存した API トークンは、GUI と API の応答では伏せて（`abcd****`）表示します
- `mist_base_url` は、SSRF やトークンの持ち出しを防ぐため `*.mist.com` に制限しています
- 環境ごとの `.env` ファイル（例: `.env.prod`）を使い、ローカルにだけ置いてください

### 管理パスワード (`SETTINGS_SECRET`)

`SETTINGS_SECRET` は **このダッシュボードの管理パスワード** です。Mist の API トークンとは関係ありません。

**設定の方法**

1. `.env` に長いランダムな値を書きます:
   ```env
   SETTINGS_SECRET=<long random value>   # e.g. the output of: openssl rand -hex 32
   ```
2. 反映します: `docker compose up -d`
3. ブラウザで、サイドバーの左下の **管理パスワード（SETTINGS_SECRET）** に同じ値を入力します。値は
   **ブラウザのタブごと** に保持し、タブを閉じると消えるので、使うタブごとに 1 回入力してください。

ブラウザはこの値を `X-Settings-Key` ヘッダで送ります。

**必要になる操作**

| 操作 | `SETTINGS_SECRET` を設定した場合 | `SETTINGS_SECRET` が未設定の場合 |
|---|---|---|
| ページの閲覧 | 不要 | できる |
| パケットキャプチャ: 実行の開始・キャンセル・削除 | 管理パスワードが必要 | **拒否** |
| キャプチャ用トークン: 登録・削除 | 管理パスワードが必要 | **拒否** |
| 環境: 追加・編集・削除・切替 | 管理パスワードが必要 | できる |
| パケットキャプチャ: pcapng のダウンロード | 管理パスワードが必要 | できる |
| その他の書き込み（ログや分析結果の削除、設定の変更、スナップショットのアップロードなど） | **保護しない** | **保護しない** |

**守れるもの、守れないもの**

- 守るのは、上の表で示した操作 **だけ** です: トークンと環境の変更、パケットキャプチャ。その他の書き込みは、
  API に届く人なら誰でもできます。
- サーバーにログインできる人からは **守れません**: その人は `.env` を読めます。
- ポート 8008 と 3007 はすべてのインターフェースで公開しています。信頼できないネットワークでは動かさないで
  ください。

## トラブルシューティング

### Settings > ENVIRONMENTS が "Loading..." のまま終わらない

別のマシンからダッシュボードにアクセスしている場合（例: `http://192.168.x.x:3007`）は、`.env` の
`CORS_ORIGINS` にサーバーの IP を追加します:

```
CORS_ORIGINS=http://localhost:3007,http://192.168.x.x:3007
```

その後、バックエンドのコンテナを再起動します:
```bash
docker compose restart backend
```

### `git pull` の後、バックエンドが `no such column: ...` で失敗する

新しいリリースで既存のテーブルに列が追加されています。マイグレーションを手動で実行します:

```bash
docker compose exec backend python3 -c "from database import migrate_db; migrate_db(); print('done')"
```

コンテナがまだ動いていなければ、先に起動してから上のコマンドを実行します。

## Mist API リファレンス

このダッシュボードは、すべて Juniper Mist の REST API の上に作っています。参考までに、使っているエンドポイントは
次のとおりです:

### Org / Site
| エンドポイント | 用途 |
|---|---|
| `GET /orgs/{org_id}/sites` | サイトの一覧 |
| `GET /orgs/{org_id}/rftemplates` | RF テンプレート（無線の設定の階層の判定用） |
| `GET /orgs/{org_id}/deviceprofiles` | デバイスプロファイル（無線の設定の階層の判定用） |
| `GET /sites/{site_id}/setting` | サイトの設定（RF テンプレートの割り当て） |

### Access Points
| エンドポイント | 用途 |
|---|---|
| `GET /sites/{site_id}/devices?type=ap&limit=1000` | AP の設定の一括取得（`X-Page-Total` でページング） |
| `GET /sites/{site_id}/devices/{ap_id}` | 1 台の AP の設定の詳細 |
| `GET /sites/{site_id}/stats/devices?type=ap` | AP のリアルタイムの統計（チャネル、使用率、ノイズフロアなど） |
| `GET /sites/{site_id}/devices/events/search?duration=` | AP のイベント（再起動、DFS など） |

### Clients
| エンドポイント | 用途 |
|---|---|
| `GET /sites/{site_id}/stats/clients` | 接続中のクライアントと、リアルタイムの RSSI/SNR/レート。**注**: `limit` と `ap_mac` のクエリパラメータはドキュメントにありますが、実際には絞り込みもページングもせず、常にサイト全体の一覧を返します。 |
| `GET /sites/{site_id}/clients/search` | クライアントの接続履歴の検索。こちらは `limit` と `ap_mac` の絞り込みが正しく効きますが、RSSI/SNR/レートの項目は含まれません。 |

### SLE (Service Level Experience)
| エンドポイント | 用途 |
|---|---|
| `GET /sites/{site_id}/sle/site/{site_id}/metric/{metric}/summary?duration=` | サイト単位の SLE（capacity、throughput、coverage、time-to-connect、roaming、ap-availability） |
| `GET /sites/{site_id}/sle/ap/{ap_id}/metric/{metric}/summary?duration=` | AP 単位の SLE（同じ 6 指標） |
| `GET /sites/{site_id}/sle/site/{site_id}/metric/{metric}/classifier/{classifier}/summary?duration=` | 分類の内訳（例: capacity 指標の wifi-interference、non-wifi-interference） |

### Packet Capture
| エンドポイント | 用途 |
|---|---|
| `POST /sites/{site_id}/pcaps/capture` | 5GHz の radiotap キャプチャを起動する（Helpdesk 以上） |
| `GET /sites/{site_id}/pcaps/capture` | キャプチャが動いているかを確認する（Helpdesk 以上） |
| `DELETE /sites/{site_id}/pcaps/capture` | 動いているキャプチャを止める（Helpdesk 以上） |
| `GET /sites/{site_id}/pcaps` | キャプチャの一覧とダウンロード URL |

> すべてのエンドポイントは `Authorization: Token <api_token>` で呼び出します。パラメータの詳細は
> [公式の Mist API リファレンス](https://www.juniper.net/documentation/us/en/software/mist/api/http/api/introduction)
> を参照してください。

## 技術スタック

- **Frontend**: Next.js 14, TypeScript, Tailwind CSS, Recharts, SWR
- **Backend**: FastAPI, SQLAlchemy, APScheduler, httpx
- **Database**: SQLite
- **Infrastructure**: Docker Compose

## ライセンス

MIT License。詳細は [LICENSE](LICENSE) を参照してください。
