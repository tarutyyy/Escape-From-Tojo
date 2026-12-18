# Escape-From-Tojo

東武東上線の運行状況を観測し、列車の遅れとデータ収集の欠測を区別するためのプロジェクトです。
Python で収集・集計し、PostgreSQL に記録して Grafana で可視化します。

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
