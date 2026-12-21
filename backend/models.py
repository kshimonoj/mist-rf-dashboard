from sqlalchemy import BigInteger, Boolean, Column, Index, Integer, String, Float, DateTime, Text
from sqlalchemy.sql import func
from database import Base


class ApMetrics(Base):
    __tablename__ = "ap_metrics"

    id = Column(Integer, primary_key=True, index=True)
    site_id = Column(String, index=True)
    ap_id = Column(String, index=True)
    ap_name = Column(String)
    model = Column(String, nullable=True)
    mac = Column(String)
    timestamp = Column(DateTime, default=func.now(), index=True)
    num_clients = Column(Integer, default=0)
    # 2.4G
    radio_24_channel = Column(Integer, nullable=True)
    radio_24_bandwidth = Column(Integer, nullable=True)
    radio_24_utilization = Column(Float, nullable=True)
    radio_24_util_tx = Column(Float, nullable=True)
    radio_24_util_rx_in_bss = Column(Float, nullable=True)
    radio_24_util_non_wifi = Column(Float, nullable=True)
    radio_24_noise_floor = Column(Float, nullable=True)
    radio_24_tx_power = Column(Float, nullable=True)
    # 5G
    radio_5_channel = Column(Integer, nullable=True)
    radio_5_bandwidth = Column(Integer, nullable=True)
    radio_5_utilization = Column(Float, nullable=True)
    radio_5_util_tx = Column(Float, nullable=True)
    radio_5_util_rx_in_bss = Column(Float, nullable=True)
    radio_5_util_non_wifi = Column(Float, nullable=True)
    radio_5_noise_floor = Column(Float, nullable=True)
    radio_5_tx_power = Column(Float, nullable=True)
    # 6G
    radio_6_channel = Column(Integer, nullable=True)
    radio_6_bandwidth = Column(Integer, nullable=True)
    radio_6_utilization = Column(Float, nullable=True)
    radio_6_util_tx = Column(Float, nullable=True)
    radio_6_util_rx_in_bss = Column(Float, nullable=True)
    radio_6_util_non_wifi = Column(Float, nullable=True)
    radio_6_noise_floor = Column(Float, nullable=True)
    radio_6_tx_power = Column(Float, nullable=True)
    status = Column(String, default="connected")
    # フロアマップ上の位置（マップ未配置の AP は NULL）
    map_id = Column(String, nullable=True)
    x_m = Column(Float, nullable=True)
    y_m = Column(Float, nullable=True)


class ClientMetrics(Base):
    __tablename__ = "client_metrics"

    id = Column(Integer, primary_key=True, index=True)
    timestamp = Column(DateTime, default=func.now(), index=True)
    site_id = Column(String, index=True)
    site_name = Column(String, nullable=True)
    ap_id = Column(String, nullable=True)
    ap_name = Column(String, nullable=True)
    ap_mac = Column(String, nullable=True)
    mac = Column(String, index=True)
    hostname = Column(String, nullable=True)
    ip = Column(String, nullable=True)
    manufacture = Column(String, nullable=True)
    family = Column(String, nullable=True)
    model = Column(String, nullable=True)
    os = Column(String, nullable=True)
    band = Column(String, nullable=True)
    channel = Column(Integer, nullable=True)
    proto = Column(String, nullable=True)
    ssid = Column(String, nullable=True)
    bssid = Column(String, nullable=True)
    rssi = Column(Float, nullable=True)
    snr = Column(Float, nullable=True)
    idle_time = Column(Float, nullable=True)
    uptime = Column(Integer, nullable=True)
    tx_rate = Column(Float, nullable=True)
    rx_rate = Column(Float, nullable=True)
    tx_bytes = Column(Integer, nullable=True)
    rx_bytes = Column(Integer, nullable=True)
    tx_pkts = Column(Integer, nullable=True)
    rx_pkts = Column(Integer, nullable=True)
    tx_retries = Column(Integer, nullable=True)
    rx_retries = Column(Integer, nullable=True)
    tx_bps = Column(Integer, nullable=True)
    rx_bps = Column(Integer, nullable=True)
    vlan_id = Column(String, nullable=True)
    key_mgmt = Column(String, nullable=True)
    dual_band = Column(Boolean, nullable=True)
    is_guest = Column(Boolean, nullable=True)


class ApTag(Base):
    __tablename__ = "ap_tags"

    ap_id = Column(String, primary_key=True)
    site_id = Column(String, nullable=True)
    ap_name = Column(String, nullable=True)
    tags = Column(Text, nullable=True)  # カンマ区切り文字列 e.g. "APTest,Down"


class ClientTag(Base):
    __tablename__ = "client_tags"

    mac = Column(String, primary_key=True)  # コロンなし小文字
    site_id = Column(String, nullable=True)
    hostname = Column(String, nullable=True)
    tags = Column(Text, nullable=True)  # カンマ区切り文字列


class RadioConfigChange(Base):
    __tablename__ = "radio_config_changes"

    id = Column(Integer, primary_key=True, index=True)
    ap_id = Column(String, index=True)
    site_id = Column(String)
    ap_name = Column(String, nullable=True)
    detected_at = Column(DateTime, index=True)
    band = Column(String)          # '2.4G' | '5G' | '6G'
    changed_field = Column(String) # 'config_source' | 'channel' | 'bandwidth' | 'tx_power'
    old_value = Column(String, nullable=True)
    new_value = Column(String, nullable=True)
    old_source = Column(String, nullable=True)
    new_source = Column(String, nullable=True)


class RadioConfigCurrent(Base):
    __tablename__ = "radio_config_current"

    id = Column(Integer, primary_key=True, index=True)
    ap_id = Column(String, unique=True, index=True)
    site_id = Column(String, index=True)
    ap_name = Column(String)
    band_24_channel = Column(Integer, nullable=True)
    band_24_bandwidth = Column(Integer, nullable=True)
    band_24_tx_power = Column(Integer, nullable=True)
    band_24_disabled = Column(Integer, default=0)
    band_5_channel = Column(Integer, nullable=True)
    band_5_bandwidth = Column(Integer, nullable=True)
    band_5_tx_power = Column(Integer, nullable=True)
    band_5_disabled = Column(Integer, default=0)
    band_6_channel = Column(Integer, nullable=True)
    band_6_bandwidth = Column(Integer, nullable=True)
    band_6_tx_power = Column(Integer, nullable=True)
    band_6_disabled = Column(Integer, default=0)
    config_source = Column(String, nullable=True)  # overall (backwards compat)
    config_source_24 = Column(String, nullable=True)
    config_source_5 = Column(String, nullable=True)
    config_source_6 = Column(String, nullable=True)
    deviceprofile_id = Column(String, nullable=True)
    deviceprofile_name = Column(String, nullable=True)
    rftemplate_id = Column(String, nullable=True)
    rftemplate_name = Column(String, nullable=True)
    updated_at = Column(DateTime, default=func.now(), onupdate=func.now())


class Snapshot(Base):
    __tablename__ = "snapshots"

    id = Column(Integer, primary_key=True, index=True)
    filename = Column(String, unique=True)
    saved_at = Column(DateTime, default=func.now())
    triggered_by = Column(String, default="manual")
    site_count = Column(Integer, default=0)
    ap_count = Column(Integer, default=0)


class AppSettings(Base):
    __tablename__ = "app_settings"

    id = Column(Integer, primary_key=True)
    last_log_saved_at = Column(DateTime, nullable=True)
    timezone = Column(String, default="Asia/Tokyo")
    monitored_site_ids = Column(Text, nullable=True)  # JSON array string
    client_polling_interval_seconds = Column(Integer, default=600)
    last_insights_analyzed_at = Column(DateTime, nullable=True)
    metrics_retention_days = Column(Integer, default=7)
    long_history_enabled = Column(Boolean, default=False)
    log_retention_days = Column(Integer, default=30)


class Insight(Base):
    __tablename__ = "insights"

    id = Column(Integer, primary_key=True, index=True)
    first_detected_at = Column(DateTime, default=func.now())  # 初回検知時刻
    last_detected_at = Column(DateTime, default=func.now())   # 最終検知時刻
    resolved_at = Column(DateTime, nullable=True)             # 解消時刻（NULL=アクティブ）
    status = Column(String, default="active", index=True)     # 'active' / 'resolved'
    category = Column(String, index=True)   # sticky_client / band24_stuck / high_retry / co_channel / flapping
    severity = Column(String)               # critical / warning
    site_id = Column(String, index=True)
    site_name = Column(String, nullable=True)
    target_type = Column(String)            # ap / client / ap_pair
    target_id = Column(String)              # ap_id / client mac / "ap_id1|ap_id2"
    target_name = Column(String, nullable=True)  # AP名 / hostname(なければMAC) / "AP03 ↔ AP04"
    detail = Column(Text, nullable=True)
    recommendation = Column(Text, nullable=True)
    metrics_json = Column(Text, nullable=True)   # 補足データ(JSON文字列)


class ApEvent(Base):
    __tablename__ = "ap_events"

    id = Column(Integer, primary_key=True, index=True)
    event_timestamp = Column(DateTime, index=True)
    fetched_at = Column(DateTime, default=func.now())
    site_id = Column(String, index=True)
    site_name = Column(String, nullable=True)
    ap_mac = Column(String, index=True)
    ap_id = Column(String, nullable=True)
    ap_name = Column(String, nullable=True)
    event_type = Column(String, index=True)
    reason = Column(String, nullable=True)
    band = Column(String, nullable=True)
    channel = Column(Integer, nullable=True)
    pre_channel = Column(Integer, nullable=True)
    bandwidth = Column(Integer, nullable=True)
    pre_bandwidth = Column(Integer, nullable=True)
    raw_json = Column(Text, nullable=True)


Index(
    "idx_ap_events_dedup",
    ApEvent.site_id, ApEvent.ap_mac, ApEvent.event_type, ApEvent.event_timestamp,
    unique=True,
)


class Credentials(Base):
    __tablename__ = "credentials"

    id = Column(Integer, primary_key=True, autoincrement=True)
    name = Column(Text, nullable=False, default="Default")  # 環境名 e.g. "Kyobashi"
    mist_api_token = Column(Text, nullable=True)
    mist_org_id = Column(Text, nullable=True)
    mist_base_url = Column(Text, nullable=True)
    # パケットキャプチャ用（Helpdesk 権限）トークン。API では値を返さない（設定済みかどうかだけ）
    capture_api_token = Column(Text, nullable=True)
    is_active = Column(Integer, default=0)  # 1=アクティブ環境（常に1件のみ）
    created_at = Column(DateTime, default=func.now())
    updated_at = Column(DateTime, default=func.now(), onupdate=func.now())


# ---------------------------------------------------------------------------
# 5GHz パケットキャプチャ（pcap）
# ---------------------------------------------------------------------------


class PcapRun(Base):
    __tablename__ = "pcap_runs"

    id = Column(String, primary_key=True)  # uuid hex
    site_id = Column(String, index=True)
    credential_id = Column(Integer, nullable=True)
    requested_ap_macs = Column(Text, nullable=True)  # JSON（null = サイト全 AP）
    seconds = Column(Integer)
    status = Column(String, index=True)  # queued/running/completed/failed/cancelled/interrupted
    abort_reason = Column(Text, nullable=True)
    groups_total = Column(Integer, default=0)
    groups_done = Column(Integer, default=0)
    estimate_seconds = Column(Integer, nullable=True)
    active_capture_id = Column(String, nullable=True)  # 実行中の Mist capture id（後始末用）
    token_source = Column(String, nullable=True)  # 起動時に使ったトークンの種類（capture / standard）
    loop_id = Column(String, nullable=True, index=True)  # 再起動ループ検証の周回で取ったキャプチャなら、そのループ
    radios_json = Column(Text, nullable=True)  # グループ分けに使った無線の一覧
    criteria_json = Column(Text, nullable=True)  # 判定に使った条件
    created_at = Column(DateTime, default=func.now())
    started_at = Column(DateTime, nullable=True)
    finished_at = Column(DateTime, nullable=True)


class PcapGroup(Base):
    __tablename__ = "pcap_groups"

    id = Column(Integer, primary_key=True, autoincrement=True)
    run_id = Column(String, index=True)
    group_index = Column(Integer)
    ap_macs = Column(Text)  # JSON
    capture_id = Column(String, nullable=True)
    status = Column(String)  # pending/capturing/fetching/done/not_measured/skipped
    num_packets = Column(Integer, nullable=True)
    file_name = Column(String, nullable=True)
    file_bytes = Column(Integer, nullable=True)
    invalid_aps = Column(Text, nullable=True)  # JSON（Mist の invalid_aps）
    accepted_ap_macs = Column(Text, nullable=True)  # JSON
    unattributed = Column(Text, nullable=True)  # JSON
    error = Column(Text, nullable=True)


class PcapRadioCount(Base):
    __tablename__ = "pcap_radio_counts"

    id = Column(Integer, primary_key=True, autoincrement=True)
    run_id = Column(String, index=True)
    group_index = Column(Integer)
    ap_mac = Column(String)
    ap_name = Column(String, nullable=True)
    model = Column(String, nullable=True)
    radio = Column(String)
    role = Column(String)
    channel = Column(Integer, nullable=True)
    bandwidth = Column(Integer, nullable=True)
    total = Column(Integer, default=0)
    tx = Column(Integer, default=0)
    rx = Column(Integer, default=0)
    breakdown = Column(Text, nullable=True)  # JSON
    retry = Column(Integer, default=0)
    retry_rate = Column(Float, default=0.0)
    attribution = Column(Text, nullable=True)  # JSON
    heard_by = Column(Text, nullable=True)  # JSON
    listeners = Column(Text, nullable=True)  # JSON
    verdict = Column(String)
    verdict_reason = Column(Text, nullable=True)


class PcapLoop(Base):
    """再起動ループ検証（Radio Stuck Check）の 1 回の実行。"""
    __tablename__ = "pcap_loops"

    id = Column(String, primary_key=True)  # uuid hex
    site_id = Column(String, index=True)
    credential_id = Column(Integer, nullable=True)
    token_source = Column(String, nullable=True)  # capture / standard
    #: queued/running/completed（上限に到達・検出なし）/detected/failed/cancelled/interrupted
    status = Column(String, index=True)
    stop_code = Column(String, nullable=True)  # 停止理由のコード（画面で ja/en の文にする）
    stop_detail = Column(Text, nullable=True)  # JSON（AP や HTTP ステータスなど）
    phase = Column(String, nullable=True)  # restarting/booting/settling/capturing/recapturing
    phase_started_at = Column(DateTime, nullable=True)
    max_hours = Column(Integer)
    max_cycles = Column(Integer, nullable=True)  # null = 無制限
    cycles_done = Column(Integer, default=0)
    current_cycle = Column(Integer, default=0)
    #: 未計測（通信エラー）の周回がこの回数続いたら止める（null = 既定 3）
    max_unmeasured = Column(Integer, nullable=True)
    ap_count = Column(Integer, default=0)
    detected_json = Column(Text, nullable=True)  # JSON（検出した AP と周回・時刻・チャネル）
    created_at = Column(DateTime, default=func.now())
    started_at = Column(DateTime, nullable=True)
    deadline_at = Column(DateTime, nullable=True)
    finished_at = Column(DateTime, nullable=True)


class PcapLoopCycle(Base):
    """再起動ループ検証の 1 周。"""
    __tablename__ = "pcap_loop_cycles"

    id = Column(Integer, primary_key=True, autoincrement=True)
    loop_id = Column(String, index=True)
    cycle_no = Column(Integer)
    #: running/passed/detected/failed/cancelled/interrupted/unmeasured（通信エラーで結果を取れず、次の周回へ進んだ）
    status = Column(String)
    restart_sent_at = Column(DateTime, nullable=True)
    all_up_at = Column(DateTime, nullable=True)
    capture_started_at = Column(DateTime, nullable=True)
    capture_ended_at = Column(DateTime, nullable=True)
    finished_at = Column(DateTime, nullable=True)
    resent_ap_macs = Column(Text, nullable=True)  # JSON（restart を再送した AP）
    #: JSON [{ap_mac, at_seconds, evidence: {disconnect, uptime, last_seen_gap}, post_unknown}]（再送の根拠）
    resent_detail = Column(Text, nullable=True)
    retries = Column(Integer, default=0)  # この周回で通信エラーのやり直しをした回数（API の GET・ダウンロード）
    capture_redone = Column(Integer, default=0)  # 1 = 結果を取れず、周回のキャプチャを打ち直した
    pcap_run_id = Column(String, nullable=True)  # この周回のキャプチャ（pcap_runs）
    counts_json = Column(Text, nullable=True)  # JSON {ap_mac: {ap_name, channel, count, recaptured, recapture_count}}
    recaptures_json = Column(Text, nullable=True)  # JSON [{ap_mac, run_id, count}]
    files_kept = Column(Integer, default=0)  # 1 = pcapng を残した（停止した周回）
    #: 1 = 最新の合格周回の pcapng（ループごとに 1 周回だけ。次の合格周回で上書きして 0 にする。52番）
    latest_pass_kept = Column(Integer, default=0)
    error = Column(Text, nullable=True)


class PcapLoopEvidence(Base):
    """再起動ループの周回ごと・AP ごとの証拠: 実際に取れたパケット 1 件の中身（52番）。ループと一緒に消える。"""
    __tablename__ = "pcap_loop_evidence"

    id = Column(Integer, primary_key=True, autoincrement=True)
    loop_id = Column(String, index=True)
    cycle_no = Column(Integer)
    ap_mac = Column(String)
    ap_name = Column(String, nullable=True)
    kind = Column(String)  # capture / recapture / beacon_check / none
    pick = Column(String, nullable=True)  # tx / rx / beacon（選び方）
    run_id = Column(String, nullable=True)  # パケットを取ったキャプチャ（pcap_runs）
    ts_us = Column(BigInteger, nullable=True)  # pcapng のタイムスタンプ（UNIX 時刻のマイクロ秒）
    direction = Column(String, nullable=True)  # tx / rx / unknown
    frame_kind = Column(String, nullable=True)
    fc_type = Column(Integer, nullable=True)
    fc_subtype = Column(Integer, nullable=True)
    src_mac = Column(String, nullable=True)
    dst_mac = Column(String, nullable=True)
    bssid = Column(String, nullable=True)
    freq_mhz = Column(Integer, nullable=True)
    channel = Column(Integer, nullable=True)
    signal_dbm = Column(Integer, nullable=True)
    retry = Column(Integer, default=0)
    length = Column(Integer, nullable=True)
    pkt_index = Column(Integer, nullable=True)
    listeners = Column(Text, nullable=True)  # JSON [{ap_mac, ap_name}]（ビーコン確認で聞き手になった AP）


class FeatureState(Base):
    """左ナビの機能ごとの有効・無効（51番）。定義は features.py の FEATURES。"""
    __tablename__ = "feature_states"

    feature = Column(String, primary_key=True)
    enabled = Column(Integer, nullable=False, default=0)
    updated_at = Column(DateTime(timezone=True), server_default=func.now())


class FeatureInit(Base):
    """初回起動時の判定（新しい環境 = 全部無効 / 既存の環境 = 全部有効）の記録。1 行だけ持つ。"""
    __tablename__ = "feature_init"

    id = Column(Integer, primary_key=True)
    #: "new" | "existing"
    mode = Column(String, nullable=False)
    decided_at = Column(DateTime(timezone=True), server_default=func.now())
