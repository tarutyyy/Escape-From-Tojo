# ESCAPE FROM TOJO

**東武東上線からの脱出を支援するアプリケーション。**

東上線が止まったとき、そのまま運転再開を待つか、今いる場所から別の路線へ向かうか。

東武東上線の遅延を検知・予測し、現在地から目的地までの代替経路を提案するアプリを開発しています。
運転再開を待つ場合と迂回する場合の到着予想時刻を比較できるようにする予定です。

## 開発状況

現在は、公共交通オープンデータセンター（ODPT）が提供する列車位置情報と運行情報を収集し、
列車の遅れが観測されてから運行情報が発表されるまでに、どれくらいの時間差があるかを調べています。
遅延予測と経路探索はまだ実装していません。

## 架空データで試す

Python 3.13、uv、Docker Compose、Bash を使います。API キーは不要です。
リポジトリ直下で次のコマンドを実行してください。

```sh
uv sync --locked --group dev
uv run --locked pytest
scripts/compose dev up -d --wait db
scripts/compose dev exec -T db sh /opt/tojo/db/migrate.sh
scripts/compose dev up -d --wait grafana
scripts/compose dev exec -T db psql -1 -v ON_ERROR_STOP=1 -U postgres -d tojo_dev < tests/fixtures/demo.sql
uv run --locked python scripts/check-dev.py
```

[Grafana](http://127.0.0.1:13000/d/tojo-monitor) にユーザー名 `admin` でログインします。
パスワードは初回起動時に生成される `.env.dev` の `TOJO_GRAFANA_PASSWORD` です。
停止には `scripts/compose dev down` を使います。DB ボリュームを再利用する場合は `.env.dev` を保持してください。

## データの取り扱い

公開版には本番用の構成や観測記録を含めていません。
外部サービスに接続する前に、[ODPT の利用規約](https://developer.odpt.org/terms)、
[チャレンジ限定ライセンス](https://developer.odpt.org/challenge_license)、
各提供元の利用条件と利用期限を確認してください。

API キー、接続情報、実際の応答、観測結果はコミットせず、テストには架空データを使用してください。

## ライセンス

本プロジェクトのソースコードは [MIT License](LICENSE) で公開しています。外部サービスから取得する交通データには各提供元の利用条件が適用されます。

## 計画ダイヤと列車位置の照合デモ

リポジトリ直下で架空ダイヤの12例を再生できます。API キーと DB は不要です。

```sh
uv run --locked python -m tojo.timetable.demo
```

各例は独立した観測です。生成時刻の予定位置と観測位置を比べ、進行方向を正として
差を駅間数の範囲で示します。同じ駅間でも両者の正確な位置は不明なので、差は
−1〜+1 駅間になり得ます。遅延秒は観測値です。計画側だけの列車は運休と断定できません。
実際の監視装置への接続や列車別履歴の保存は行いません。

## 区間本数と発車間隔の検証

`uv run --locked pytest -q tests/unit/test_impact.py` で架空の上下列車を再生します。
[分析モジュール](src/tojo/timetable/impact.py) は照合済みの観測をメモリ上で処理します。

- `section` は進行方向順の両端駅を含む区間の本数を上下限で返します。境界駅を共有する区間は単純合算できません。観測の下限が予定の上限を超えた場合を滞留候補とします。未照合・未観測がある場合や生成時刻の差が許容値を超える場合は判定を保留します。既定では同時刻の観測だけを使います。
- `headways` は同方向の連続する停車便を比較します。`Frame.stopped` に停車を確認した便 ID を渡します。次駅の欠損だけでは停車を認定しません。発車前は経過時間のみを返します。時刻表の分精度を考慮し、実測間隔の下限が計画より1分以上長い場合に拡大と判定します。
- 欠測時には空の観測を渡します。生成・受信の間隔が指定上限を超える場合にも比較を中断します。試験では上限を30秒とし、本番値は未設定です。
