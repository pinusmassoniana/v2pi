from pi_gw_panel.db import connect, init_schema


def test_migration2_tables_and_seeded_default_profile(tmp_path):
    conn = connect(str(tmp_path / "t.sqlite"))
    init_schema(conn)
    tables = {r["name"] for r in conn.execute(
        "SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
    def refresh_tables():
        return {r["name"] for r in conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
    assert {"tuning_profiles", "routing_rules", "node_health"} <= tables
    cols = {r["name"] for r in conn.execute("PRAGMA table_info(nodes)").fetchall()}
    assert "tuning_profile_id" in cols
    assert {"network", "security", "path", "host", "mode", "alpn", "position"} <= cols  # migration 3
    hcols = {r["name"] for r in conn.execute("PRAGMA table_info(node_health)").fetchall()}
    assert {"last_http_ok", "last_http_ms"} <= hcols  # migration 4
    scols = {r["name"] for r in conn.execute("PRAGMA table_info(subscriptions)").fetchall()}
    assert {"enabled", "default_profile_id", "last_error",
            "up_bytes", "down_bytes", "total_bytes", "expire_at"} <= scols  # migration 5
    hcols2 = {r["name"] for r in conn.execute("PRAGMA table_info(node_health)").fetchall()}
    assert "lat_history" in hcols2  # migration 6
    rcols = {r["name"] for r in conn.execute("PRAGMA table_info(routing_rules)").fetchall()}
    assert {"enabled", "label"} <= rcols  # migration 7
    pcols = {r["name"] for r in conn.execute("PRAGMA table_info(tuning_profiles)").fetchall()}
    assert {"noise_enabled", "noises_json", "xhttp_padding", "alpn"} <= pcols  # migration 8
    assert "note" in cols  # migration 9 — per-node operator note
    hcols3 = {r["name"] for r in conn.execute("PRAGMA table_info(node_health)").fetchall()}
    assert "egress_ip6" in hcols3  # migration 10 — per-node IPv6 egress
    assert "api_tokens" in tables  # migration 11 — API tokens
    tcols = {r["name"] for r in conn.execute("PRAGMA table_info(api_tokens)").fetchall()}
    assert {"name", "token_hash", "scope", "prefix", "created_at", "last_used_at"} <= tcols
    assert "audit_log" in tables  # migration 12 — mutation audit log
    acols = {r["name"] for r in conn.execute("PRAGMA table_info(audit_log)").fetchall()}
    assert {"ts", "actor", "method", "path", "status"} <= acols
    assert "traffic_minutes" in tables  # migration 13 — durable per-minute traffic history
    mcols = {r["name"] for r in conn.execute("PRAGMA table_info(traffic_minutes)").fetchall()}
    assert {"ts_min", "up_bytes", "down_bytes"} <= mcols
    scols = {r["name"] for r in conn.execute("PRAGMA table_info(subscriptions)").fetchall()}
    assert "last_skipped" in scols   # migration 16 — what the last refresh dropped, per protocol
    rcols = {r["name"] for r in conn.execute("PRAGMA table_info(routing_rules)").fetchall()}
    assert "dataset" in rcols        # migration 17 — which geo dataset a geoip/geosite rule reads
    tables = refresh_tables()
    assert "dhcp_reservations" in tables   # migration 18 — pinned devices
    assert "device_minutes" in tables       # migration 19 — per-device traffic
    assert "conn_events" in tables          # migration 20 — events, off the settings ring
    ncols = {r["name"] for r in conn.execute("PRAGMA table_info(nodes)").fetchall()}
    assert {"protocol", "password", "method"} <= ncols   # migration 21 — nodes beyond VLESS
    assert "network_settings" in refresh_tables()   # migration 22 — several client networks
    rcols = {r["name"] for r in conn.execute("PRAGMA table_info(dhcp_reservations)").fetchall()}
    assert {"direct", "a_only"} <= rcols   # migration 23 — per-device exceptions
    assert conn.execute("PRAGMA user_version").fetchone()[0] == 23
    prof = conn.execute("SELECT * FROM tuning_profiles WHERE name='default'").fetchone()
    assert prof is not None
    did = conn.execute(
        "SELECT value FROM network_settings WHERE network_id=1 AND key='default_profile_id'").fetchone()["value"]
    assert int(did) == prof["id"]


def test_migration2_seeds_default_profile_from_wave1_toggles(tmp_path):
    # Simulate an upgrade from a v1 DB that had Wave-1 toggle settings set.
    conn = connect(str(tmp_path / "u.sqlite"))
    conn.execute("CREATE TABLE nodes (id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL, "
                 "address TEXT NOT NULL, port INTEGER NOT NULL, uuid TEXT NOT NULL, "
                 "transport TEXT NOT NULL DEFAULT 'vision', sni TEXT NOT NULL DEFAULT '', "
                 "public_key TEXT NOT NULL DEFAULT '', short_id TEXT NOT NULL DEFAULT '', "
                 "fingerprint TEXT NOT NULL DEFAULT 'chrome', flow TEXT NOT NULL DEFAULT 'xtls-rprx-vision')")
    conn.execute("CREATE TABLE settings (key TEXT PRIMARY KEY, value TEXT NOT NULL)")
    conn.execute("CREATE TABLE subscriptions (id INTEGER PRIMARY KEY AUTOINCREMENT, "
                 "name TEXT NOT NULL, url TEXT NOT NULL, injection_json TEXT NOT NULL DEFAULT '{}', "
                 "interval_sec INTEGER NOT NULL DEFAULT 0, last_fetched TEXT, last_status TEXT, "
                 "last_path TEXT)")
    conn.execute("ALTER TABLE nodes ADD COLUMN subscription_id INTEGER REFERENCES subscriptions(id)")
    conn.execute("ALTER TABLE nodes ADD COLUMN stale INTEGER NOT NULL DEFAULT 0")
    conn.execute("PRAGMA user_version = 1")  # pretend migration 1 already ran
    conn.execute("INSERT INTO settings(key,value) VALUES('frag_enabled','1'),('mux_enabled','1')")
    conn.commit()
    init_schema(conn)  # applies migration 2
    prof = conn.execute("SELECT * FROM tuning_profiles WHERE name='default'").fetchone()
    assert prof["frag_enabled"] == 1 and prof["mux_enabled"] == 1
