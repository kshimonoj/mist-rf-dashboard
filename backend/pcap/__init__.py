"""5GHz パケットキャプチャ（Mist radiotap）の実行・解析・判定。

- parser:   pcapng + radiotap + 802.11 ヘッダの読み取り（依存なし）
- radios:   Mist の AP 統計から 5GHz 無線の一覧を作る
- grouping: 同じグループ内で使用帯域が重ならないように AP を分ける
- analysis: 無線ごとの集計・相互確認（heard_by）・判定
- mist_api: キャプチャの起動・停止・状態・一覧・ダウンロード（HTTP）
- runner:   グループごとのキャプチャ実行（停止の保証・パイプライン）
- store:    DB 保存とローテート
"""
