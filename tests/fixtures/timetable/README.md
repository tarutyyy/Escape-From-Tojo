# P1 東上線ダイヤ照合の入力契約

以下は比較機能が必要とする入力。API の必須属性を宣言するものではない。
既存の [Train モデル](../../../src/tojo/collector/schemas.py) を通った観測を使う。
時刻は JST、時刻表は分精度。営業日と暦日は別に扱う。

| 入力 | 必須と欠損時の扱い | 任意と欠損時の扱い |
|---|---|---|
| Train | owl:sameAs、railway、fromStation、delay、dc:date、dct:valid。既存検査で不正な行や期限切れは比較しない | toStation がなければ駅のみ。モデルの destination はこの次駅側の値。終着駅 destinationStation は別項目 |
| Train の照合情報 | 追加必須項目なし。受信時刻と取得成否は収集側で付与。失敗・空応答・全行無効は判定不能 | 時刻表参照、operator、trainNumber、railDirection、destinationStation。欠損・不正で既存集計を変えない。参照なしなら営業日・事業者・路線・番号・方向が揃う場合に候補を検索し、行先があれば絞る。競合や複数候補は確定しない |
| TrainTimetable | 識別子、路線、calendar、trainTimetableObject の駅と対応する発着時刻。適用日・版が不明なら比較停止。区間を挟む時刻がなければ位置不明 | 番号・方向・事業者・行先の欠損時は上記の照合制限に従う。始発の着、終着の発は不要。通過時刻を補完しない |
| Railway | 路線 ID と stationOrder。欠損・重複時は駅順に基づく差分を出さない | 表示名がなければ ID を使用 |
| Station | 駅 ID。参照不能な駅を含む区間は判定不能 | 表示名、接続路線は不要 |
| TrainInformation・公式サイト | 照合には不要 | 取得失敗・発表時刻なしは告知比較を保留。運休判定には使わない |

検証時は Train の継承元を含む必須属性、toStation の別名、任意性をモデルと照合する。
