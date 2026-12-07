import logging
import os
import sqlite3
import time

from pi_gw_panel.auth.tokens import SCOPES
from pi_gw_panel.config import NETWORK_KEYS


logger = logging.getLogger(__name__)

# The scope vocabulary as a SQL literal list, derived from `auth.tokens.SCOPES` so the CHECK
# constraint and the API's scope gates can never drift apart. The values are module constants,
# not input — the shape check keeps it that way if someone adds a scope later.
if not all(scope.isalpha() for scope in SCOPES):
    raise ValueError("token scopes must be plain identifiers to be inlined as SQL literals")
_SCOPES_SQL = ",".join(f"'{scope}'" for scope in SCOPES)


def _secure_path(path: str, mode: int, *, kind: str) -> None:
    try:
        os.chmod(path, mode)
    except OSError as exc:
        logger.warning("could not secure %s %s to %03o: %s", kind, path, mode, exc)


def connect(db_path: str, check_same_thread: bool = True) -> sqlite3.Connection:
    parent = os.path.dirname(db_path)
    if parent:
        os.makedirs(parent, mode=0o700, exist_ok=True)
        _secure_path(parent, 0o700, kind="database directory")
    # Create and secure the credential-bearing file before SQLite opens it. Relying on a
    # post-connect chmod leaves a window where the process umask controls its permissions.
    if db_path != ":memory:" and not db_path.startswith("file:"):
        fd = os.open(db_path, os.O_CREAT | os.O_RDWR, 0o600)
        os.close(fd)
        _secure_path(db_path, 0o600, kind="database")
    conn = sqlite3.connect(
        db_path, check_same_thread=check_same_thread, isolation_level=None)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    # Tuned for the Pi's SD card: WAL + synchronous=NORMAL skips the per-commit fsync (readers
    # also stop blocking the writer), busy_timeout avoids spurious "database is locked", and a
    # memory temp store keeps sort/scratch off the card. WAL persists; the rest are per-connection.
    conn.execute("PRAGMA journal_mode = WAL")
    conn.execute("PRAGMA synchronous = NORMAL")
    conn.execute("PRAGMA busy_timeout = 5000")
    conn.execute("PRAGMA temp_store = MEMORY")
    # WAL/SHM sidecars may be created by the PRAGMAs above; secure any that exist.
    for p in (db_path, db_path + "-wal", db_path + "-shm"):
        if os.path.exists(p):
            _secure_path(p, 0o600, kind="database")
    return conn


def init_schema(conn: sqlite3.Connection) -> None:
    _assert_supported_schema(conn)
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS nodes (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT NOT NULL,
            address TEXT NOT NULL,
            port INTEGER NOT NULL,
            uuid TEXT NOT NULL,
            transport TEXT NOT NULL DEFAULT 'vision',
            sni TEXT NOT NULL DEFAULT '',
            public_key TEXT NOT NULL DEFAULT '',
            short_id TEXT NOT NULL DEFAULT '',
            fingerprint TEXT NOT NULL DEFAULT 'chrome',
            flow TEXT NOT NULL DEFAULT 'xtls-rprx-vision'
        )
        """
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS settings (
            key TEXT PRIMARY KEY,
            value TEXT NOT NULL
        )
        """
    )
    conn.commit()
    migrate(conn)


def _migration_1(conn: sqlite3.Connection) -> None:
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS subscriptions (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT NOT NULL,
            url TEXT NOT NULL,
            injection_json TEXT NOT NULL DEFAULT '{}',
            interval_sec INTEGER NOT NULL DEFAULT 0,
            last_fetched TEXT,
            last_status TEXT,
            last_path TEXT
        )
        """
    )
    cols = {r["name"] for r in conn.execute("PRAGMA table_info(nodes)").fetchall()}
    if "subscription_id" not in cols:
        conn.execute(
            "ALTER TABLE nodes ADD COLUMN subscription_id INTEGER REFERENCES subscriptions(id)")
    if "stale" not in cols:
        conn.execute("ALTER TABLE nodes ADD COLUMN stale INTEGER NOT NULL DEFAULT 0")


def _migration_2(conn: sqlite3.Connection) -> None:
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS tuning_profiles (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT NOT NULL,
            fingerprint TEXT NOT NULL DEFAULT 'chrome',
            frag_enabled INTEGER NOT NULL DEFAULT 0,
            frag_packets TEXT NOT NULL DEFAULT 'tlshello',
            frag_length TEXT NOT NULL DEFAULT '100-200',
            frag_interval TEXT NOT NULL DEFAULT '10-20',
            mux_enabled INTEGER NOT NULL DEFAULT 0,
            doh_enabled INTEGER NOT NULL DEFAULT 1,
            doh_url TEXT NOT NULL DEFAULT '',
            quic TEXT NOT NULL DEFAULT 'allow'
        )
        """
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS routing_rules (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            position INTEGER NOT NULL,
            type TEXT NOT NULL,
            value TEXT NOT NULL,
            action TEXT NOT NULL
        )
        """
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS node_health (
            node_id INTEGER PRIMARY KEY,
            last_tcp_ok INTEGER, last_tcp_ms INTEGER,
            last_real_ok INTEGER, last_real_ms INTEGER,
            egress_ip TEXT, checked_at TEXT,
            fail_count INTEGER NOT NULL DEFAULT 0
        )
        """
    )
    cols = {r["name"] for r in conn.execute("PRAGMA table_info(nodes)").fetchall()}
    if "tuning_profile_id" not in cols:
        conn.execute(
            "ALTER TABLE nodes ADD COLUMN tuning_profile_id INTEGER REFERENCES tuning_profiles(id)")

    def g(key: str, default: str) -> str:
        row = conn.execute("SELECT value FROM settings WHERE key=?", (key,)).fetchone()
        return row["value"] if row else default

    # Seed a 'default' profile from the Wave-1 global toggle settings (so nothing changes).
    # Guarded (WHERE NOT EXISTS) so re-applying a partially-run migration can't duplicate it.
    conn.execute(
        """INSERT INTO tuning_profiles
           (name, fingerprint, frag_enabled, frag_packets, frag_length, frag_interval,
            mux_enabled, doh_enabled, doh_url, quic)
           SELECT 'default','chrome',?,?,?,?,?,?,?,'allow'
           WHERE NOT EXISTS (SELECT 1 FROM tuning_profiles WHERE name='default')""",
        (1 if g("frag_enabled", "0") == "1" else 0, g("frag_packets", "tlshello"),
         g("frag_length", "100-200"), g("frag_interval", "10-20"),
         1 if g("mux_enabled", "0") == "1" else 0, 1 if g("doh_enabled", "1") == "1" else 0,
         g("doh_url", "")))
    pid = conn.execute("SELECT id FROM tuning_profiles WHERE name='default'").fetchone()["id"]
    conn.execute(
        "INSERT INTO settings(key,value) VALUES('default_profile_id',?) "
        "ON CONFLICT(key) DO UPDATE SET value=excluded.value", (str(pid),))


def _migration_3(conn: sqlite3.Connection) -> None:
    # XHTTP-over-TLS stream fields + per-node subscription order.
    cols = {r["name"] for r in conn.execute("PRAGMA table_info(nodes)").fetchall()}
    for name, ddl in (
        ("network", "TEXT NOT NULL DEFAULT 'tcp'"),
        ("security", "TEXT NOT NULL DEFAULT 'reality'"),
        ("path", "TEXT NOT NULL DEFAULT ''"),
        ("host", "TEXT NOT NULL DEFAULT ''"),
        ("mode", "TEXT NOT NULL DEFAULT ''"),
        ("alpn", "TEXT NOT NULL DEFAULT ''"),
        ("position", "INTEGER NOT NULL DEFAULT 0"),
    ):
        if name not in cols:
            conn.execute(f"ALTER TABLE nodes ADD COLUMN {name} {ddl}")


def _migration_4(conn: sqlite3.Connection) -> None:
    # Separate HTTPS-handshake health from the through-tunnel "real" health.
    cols = {r["name"] for r in conn.execute("PRAGMA table_info(node_health)").fetchall()}
    for name in ("last_http_ok", "last_http_ms"):
        if name not in cols:
            conn.execute(f"ALTER TABLE node_health ADD COLUMN {name} INTEGER")


def _migration_5(conn: sqlite3.Connection) -> None:
    # Subscription lifecycle + provider metadata: enable/disable, a per-sub default tuning
    # profile new nodes inherit, full last-error text, and Subscription-Userinfo quota/expiry.
    # (subscriptions is created in migration 1; guard so it's a no-op if 1 hasn't run.)
    if not conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name='subscriptions'"
    ).fetchone():
        return
    cols = {r["name"] for r in conn.execute("PRAGMA table_info(subscriptions)").fetchall()}
    for name, ddl in (
        ("enabled", "INTEGER NOT NULL DEFAULT 1"),
        ("default_profile_id", "INTEGER REFERENCES tuning_profiles(id)"),
        ("last_error", "TEXT"),
        ("up_bytes", "INTEGER"),
        ("down_bytes", "INTEGER"),
        ("total_bytes", "INTEGER"),
        ("expire_at", "INTEGER"),
    ):
        if name not in cols:
            conn.execute(f"ALTER TABLE subscriptions ADD COLUMN {name} {ddl}")


def _migration_6(conn: sqlite3.Connection) -> None:
    # Per-node latency history (JSON array of recent HTTPS-handshake ms) for the sparkline.
    cols = {r["name"] for r in conn.execute("PRAGMA table_info(node_health)").fetchall()}
    if "lat_history" not in cols:
        conn.execute("ALTER TABLE node_health ADD COLUMN lat_history TEXT NOT NULL DEFAULT '[]'")


def _migration_7(conn: sqlite3.Connection) -> None:
    # Per-rule enable/disable + label (routing_rules is created in migration 2).
    if not conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name='routing_rules'"
    ).fetchone():
        return
    cols = {r["name"] for r in conn.execute("PRAGMA table_info(routing_rules)").fetchall()}
    if "enabled" not in cols:
        conn.execute("ALTER TABLE routing_rules ADD COLUMN enabled INTEGER NOT NULL DEFAULT 1")
    if "label" not in cols:
        conn.execute("ALTER TABLE routing_rules ADD COLUMN label TEXT NOT NULL DEFAULT ''")


def _migration_9(conn: sqlite3.Connection) -> None:
    # Per-node free-text operator note / label (searchable in the Nodes panel).
    cols = {r["name"] for r in conn.execute("PRAGMA table_info(nodes)").fetchall()}
    if "note" not in cols:
        conn.execute("ALTER TABLE nodes ADD COLUMN note TEXT NOT NULL DEFAULT ''")


def _migration_10(conn: sqlite3.Connection) -> None:
    # Per-node IPv6 egress (shown alongside the v4 egress on the dashboard + Nodes tab).
    cols = {r["name"] for r in conn.execute("PRAGMA table_info(node_health)").fetchall()}
    if "egress_ip6" not in cols:
        conn.execute("ALTER TABLE node_health ADD COLUMN egress_ip6 TEXT")


def _migration_11(conn: sqlite3.Connection) -> None:
    # API tokens (read / read-write) for programmatic REST access. The secret is a 256-bit random
    # value shown once at creation; only its SHA-256 hash is stored. `prefix` is a non-secret slice
    # for identifying a row in the token list.
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS api_tokens (
            id           INTEGER PRIMARY KEY AUTOINCREMENT,
            name         TEXT    NOT NULL,
            token_hash   TEXT    NOT NULL UNIQUE,
            scope        TEXT    NOT NULL,
            prefix       TEXT    NOT NULL DEFAULT '',
            created_at   INTEGER NOT NULL,
            last_used_at INTEGER
        )
        """
    )


def _migration_8(conn: sqlite3.Connection) -> None:
    # Anti-DPI tuning knobs: freedom noises, xhttp padding/xmux, mux concurrency/xudp, tls alpn/version.
    if not conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name='tuning_profiles'"
    ).fetchone():
        return
    cols = {r["name"] for r in conn.execute("PRAGMA table_info(tuning_profiles)").fetchall()}
    for name, ddl in (
        ("noise_enabled", "INTEGER NOT NULL DEFAULT 0"),
        ("noises_json", "TEXT NOT NULL DEFAULT '[]'"),
        ("xhttp_padding", "TEXT NOT NULL DEFAULT ''"),
        ("xmux_max_concurrency", "TEXT NOT NULL DEFAULT ''"),
        ("xmux_max_connections", "TEXT NOT NULL DEFAULT ''"),
        ("mux_concurrency", "TEXT NOT NULL DEFAULT ''"),
        ("xudp_proxy_udp443", "TEXT NOT NULL DEFAULT ''"),
        ("alpn", "TEXT NOT NULL DEFAULT ''"),
        ("tls_min", "TEXT NOT NULL DEFAULT ''"),
        ("tls_max", "TEXT NOT NULL DEFAULT ''"),
    ):
        if name not in cols:
            conn.execute(f"ALTER TABLE tuning_profiles ADD COLUMN {name} {ddl}")


def _migration_12(conn: sqlite3.Connection) -> None:
    # Mutation audit log (N2): who (session user / token prefix) did what (method+path) when.
    # Bounded by the store (oldest rows pruned on insert), so no retention policy needed here.
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS audit_log (
            id     INTEGER PRIMARY KEY AUTOINCREMENT,
            ts     INTEGER NOT NULL,
            actor  TEXT    NOT NULL,
            method TEXT    NOT NULL,
            path   TEXT    NOT NULL,
            status INTEGER NOT NULL
        )
        """
    )


def _migration_13(conn: sqlite3.Connection) -> None:
    # Durable traffic history (N4): proxy bytes per minute (ts_min = unix//60), feeding the
    # Dashboard's 24h/7d windows and monthly data-used reports. Pruned to ~90 days on insert.
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS traffic_minutes (
            ts_min     INTEGER PRIMARY KEY,
            up_bytes   INTEGER NOT NULL DEFAULT 0,
            down_bytes INTEGER NOT NULL DEFAULT 0
        )
        """
    )


# Columns an operator fills in by hand, as opposed to values derived from the node link or
# its subscription. They decide which duplicate survives the identity dedup below, and are
# merged onto the survivor when it has none of its own.
_V14_OPERATOR_COLS = ("note", "tuning_profile_id")
_V14_NODE_ARCHIVE = "nodes_premigration_v14"
_V14_HEALTH_ARCHIVE = "node_health_premigration_v14"


def _v14_filled(value: object) -> bool:
    """True when a column carries operator-entered content (not NULL, not blank)."""
    return value is not None and str(value).strip() != ""


def _migration_14(conn: sqlite3.Connection) -> None:
    """Enforce the identities and ownership relationships used by runtime code."""
    active_row = conn.execute(
        "SELECT value FROM settings WHERE key='active_node_id'").fetchone()
    try:
        active_id = int(active_row["value"]) if active_row else None
    except (TypeError, ValueError):
        active_id = None

    node_cols = {r["name"] for r in conn.execute("PRAGMA table_info(nodes)").fetchall()}
    operator_cols = [c for c in _V14_OPERATOR_COLS if c in node_cols]

    duplicate_groups = conn.execute(
        """SELECT GROUP_CONCAT(id) AS ids
           FROM nodes
           GROUP BY COALESCE(subscription_id, -1), address, port, uuid, path, sni, short_id
           HAVING COUNT(*) > 1""").fetchall()
    archived = 0
    superseded: dict[int, int] = {}   # removed id -> surviving id (same identity)
    for group in duplicate_groups:
        ids = sorted(int(value) for value in group["ids"].split(","))
        marks = ",".join("?" for _ in ids)
        rows = {int(r["id"]): r for r in conn.execute(
            f"SELECT * FROM nodes WHERE id IN ({marks})", ids).fetchall()}

        def score(node_id: int, rows: dict = rows) -> int:
            return sum(1 for c in operator_cols if _v14_filled(rows[node_id][c]))

        # Keep the row carrying the most operator-entered data — the oldest id is only the
        # tie-break, never the rule. The active node still wins outright: dropping it would
        # break the pointer that runtime code follows.
        keep = active_id if active_id in ids else min(ids, key=lambda nid: (-score(nid), nid))
        remove = [node_id for node_id in ids if node_id != keep]
        marks = ",".join("?" for _ in remove)

        # Archive before destroying. This runs inside the migration's transaction (see
        # migrate()), so the copy and the delete commit or roll back together.
        conn.execute(
            f"CREATE TABLE IF NOT EXISTS {_V14_NODE_ARCHIVE} AS "
            "SELECT n.*, 0 AS archived_at, 0 AS superseded_by FROM nodes n WHERE 0")
        conn.execute(
            f"CREATE TABLE IF NOT EXISTS {_V14_HEALTH_ARCHIVE} AS "
            "SELECT * FROM node_health WHERE 0")
        conn.execute(
            f"""INSERT INTO {_V14_NODE_ARCHIVE}
                SELECT n.*, CAST(strftime('%s','now') AS INTEGER), ?
                FROM nodes n WHERE n.id IN ({marks})""", [keep, *remove])
        conn.execute(
            f"INSERT INTO {_V14_HEALTH_ARCHIVE} "
            f"SELECT * FROM node_health WHERE node_id IN ({marks})", remove)
        archived += len(remove)

        # Merge, don't drop: an empty survivor inherits operator data from the rows that are
        # about to disappear, newest first (the most recent thing the operator typed).
        for col in operator_cols:
            if _v14_filled(rows[keep][col]):
                continue
            for node_id in sorted(remove, reverse=True):
                if _v14_filled(rows[node_id][col]):
                    conn.execute(f"UPDATE nodes SET {col}=? WHERE id=?",
                                 (rows[node_id][col], keep))
                    break

        conn.execute(f"DELETE FROM node_health WHERE node_id IN ({marks})", remove)
        conn.execute(f"DELETE FROM nodes WHERE id IN ({marks})", remove)
        superseded.update({node_id: keep for node_id in remove})
        logger.warning("deduplicated node identities: kept id=%s, removed ids=%s", keep, remove)

    if superseded:
        logger.warning(
            "identity dedup: %s duplicate group(s), %s node row(s) archived to %s "
            "(their health rows to %s) before deletion — recover from there if needed",
            len(duplicate_groups), archived, _V14_NODE_ARCHIVE, _V14_HEALTH_ARCHIVE)
        # active_node_id is protected by keeping its row; prev_active_node_id (the Rollback
        # target) is a second node pointer and must not be left dangling at a deleted id.
        prev_row = conn.execute(
            "SELECT value FROM settings WHERE key='prev_active_node_id'").fetchone()
        try:
            prev_id = int(prev_row["value"]) if prev_row and prev_row["value"] else None
        except (TypeError, ValueError):
            prev_id = None
        if prev_id in superseded:
            conn.execute("UPDATE settings SET value=? WHERE key='prev_active_node_id'",
                         (str(superseded[prev_id]),))
            logger.warning("repointed prev_active_node_id from removed id=%s to id=%s",
                           prev_id, superseded[prev_id])

    # Normalize legacy duplicate/gapped positions before adding the invariant.
    for position, row in enumerate(conn.execute(
            "SELECT id FROM routing_rules ORDER BY position, id").fetchall()):
        conn.execute("UPDATE routing_rules SET position=? WHERE id=?", (position, row["id"]))

    conn.execute(
        """CREATE UNIQUE INDEX IF NOT EXISTS uq_nodes_identity
           ON nodes(COALESCE(subscription_id, -1), address, port, uuid, path, sni, short_id)""")
    conn.execute(
        "CREATE UNIQUE INDEX IF NOT EXISTS uq_routing_rules_position ON routing_rules(position)")

    # SQLite cannot add an FK to an existing table, so rebuild it transactionally.
    conn.execute(
        """CREATE TABLE node_health_new (
            node_id INTEGER PRIMARY KEY REFERENCES nodes(id) ON DELETE CASCADE,
            last_tcp_ok INTEGER, last_tcp_ms INTEGER,
            last_real_ok INTEGER, last_real_ms INTEGER,
            egress_ip TEXT, checked_at TEXT,
            fail_count INTEGER NOT NULL DEFAULT 0,
            last_http_ok INTEGER, last_http_ms INTEGER,
            lat_history TEXT NOT NULL DEFAULT '[]',
            egress_ip6 TEXT
        )""")
    conn.execute(
        """INSERT INTO node_health_new
           (node_id,last_tcp_ok,last_tcp_ms,last_real_ok,last_real_ms,egress_ip,checked_at,
            fail_count,last_http_ok,last_http_ms,lat_history,egress_ip6)
           SELECT h.node_id,h.last_tcp_ok,h.last_tcp_ms,h.last_real_ok,h.last_real_ms,
                  h.egress_ip,h.checked_at,h.fail_count,h.last_http_ok,h.last_http_ms,
                  h.lat_history,h.egress_ip6
           FROM node_health h JOIN nodes n ON n.id=h.node_id""")
    conn.execute("DROP TABLE node_health")
    conn.execute("ALTER TABLE node_health_new RENAME TO node_health")

    # Scope CHECK and expiry also require a table rebuild on SQLite. The accepted scopes come
    # from `auth.tokens.SCOPES` (see _SCOPES_SQL) — spelling them here as well is how the DB
    # and the API's scope gates drift apart.
    conn.execute(
        f"""CREATE TABLE api_tokens_new (
            id           INTEGER PRIMARY KEY AUTOINCREMENT,
            name         TEXT    NOT NULL,
            token_hash   TEXT    NOT NULL UNIQUE,
            scope        TEXT    NOT NULL CHECK(scope IN ({_SCOPES_SQL})),
            prefix       TEXT    NOT NULL DEFAULT '',
            created_at   INTEGER NOT NULL,
            last_used_at INTEGER,
            expires_at   INTEGER
        )""")
    invalid = conn.execute(
        f"SELECT COUNT(*) AS n FROM api_tokens WHERE scope NOT IN ({_SCOPES_SQL})"
    ).fetchone()["n"]
    if invalid:
        logger.warning("discarding %s API token(s) with invalid legacy scopes", invalid)
    conn.execute(
        f"""INSERT INTO api_tokens_new
           (id,name,token_hash,scope,prefix,created_at,last_used_at,expires_at)
           SELECT id,name,token_hash,scope,prefix,created_at,last_used_at,NULL
           FROM api_tokens WHERE scope IN ({_SCOPES_SQL})""")
    conn.execute("DROP TABLE api_tokens")
    conn.execute("ALTER TABLE api_tokens_new RENAME TO api_tokens")


def _migration_15(conn: sqlite3.Connection) -> None:
    """Make fail-closed explicit for new installs without overriding an operator choice.

    A fresh database reaches this migration before setup and therefore has no password hash.
    An already-claimed legacy database that never stored the flag keeps its historical fail-open
    behavior; any explicit 0/1 value is always preserved.
    """
    if conn.execute(
            "SELECT 1 FROM settings WHERE key='kill_switch_enabled'").fetchone() is not None:
        return
    claimed = conn.execute(
        "SELECT 1 FROM settings WHERE key='auth_password_hash'").fetchone() is not None
    conn.execute(
        "INSERT INTO settings(key,value) VALUES('kill_switch_enabled',?)",
        ("0" if claimed else "1",))


def _migration_16(conn: sqlite3.Connection) -> None:
    # What the last refresh dropped, per protocol — a VLESS-only panel reading a mixed feed
    # otherwise just yields fewer nodes with no explanation anywhere.
    if not conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name='subscriptions'"
    ).fetchone():
        return
    cols = {r["name"] for r in conn.execute("PRAGMA table_info(subscriptions)").fetchall()}
    if "last_skipped" not in cols:
        conn.execute(
            "ALTER TABLE subscriptions ADD COLUMN last_skipped TEXT NOT NULL DEFAULT '{}'")


def _migration_17(conn: sqlite3.Connection) -> None:
    # A3: which geo dataset a geoip/geosite rule reads ("" = the stock files, "ru" = the
    # runetfreedom ones addressed with xray's ext: syntax). Existing rules keep the stock data.
    cols = {r["name"] for r in conn.execute("PRAGMA table_info(routing_rules)").fetchall()}
    if "dataset" not in cols:
        conn.execute("ALTER TABLE routing_rules ADD COLUMN dataset TEXT NOT NULL DEFAULT ''")


def _migration_18(conn: sqlite3.Connection) -> None:
    # A4: DHCP reservations — the segment's pinned devices. `mac` and `ip` are both unique: two
    # rows claiming either would render two dhcp-host lines dnsmasq resolves by its own rules
    # rather than by what the operator meant.
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS dhcp_reservations (
            id         INTEGER PRIMARY KEY AUTOINCREMENT,
            mac        TEXT NOT NULL UNIQUE,
            ip         TEXT NOT NULL UNIQUE,
            name       TEXT NOT NULL DEFAULT '',
            created_at INTEGER NOT NULL DEFAULT 0
        )
        """
    )


def _migration_19(conn: sqlite3.Connection) -> None:
    # B1: per-device traffic, one row per (device, minute) — the same shape and retention as the
    # gateway-wide `traffic_minutes`. Keyed by IP, which is exactly what the reservation pins.
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS device_minutes (
            ip         TEXT NOT NULL,
            ts_min     INTEGER NOT NULL,
            up_bytes   INTEGER NOT NULL DEFAULT 0,
            down_bytes INTEGER NOT NULL DEFAULT 0,
            PRIMARY KEY (ip, ts_min)
        )
        """
    )


def _migration_20(conn: sqlite3.Connection) -> None:
    # A9: connection events as a table instead of a 40-entry ring in the settings k/v. The ring
    # answered "why did my egress change?" for the last few minutes and nothing older; an
    # incident history needs a month. The existing ring is carried over, then dropped.
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS conn_events (
            id     INTEGER PRIMARY KEY AUTOINCREMENT,
            ts     INTEGER NOT NULL,
            kind   TEXT NOT NULL,
            detail TEXT NOT NULL DEFAULT ''
        )
        """
    )
    conn.execute("CREATE INDEX IF NOT EXISTS conn_events_ts ON conn_events(ts)")
    row = conn.execute("SELECT value FROM settings WHERE key='conn_events'").fetchone()
    if row:
        import json as _json
        try:
            carried = _json.loads(row["value"]) or []
        except (ValueError, TypeError):
            carried = []
        for event in carried if isinstance(carried, list) else []:
            if isinstance(event, dict) and isinstance(event.get("kind"), str):
                conn.execute(
                    "INSERT INTO conn_events(ts, kind, detail) VALUES(?, ?, ?)",
                    (int(event.get("ts") or 0), event["kind"][:64], str(event.get("detail") or "")[:512]))
        conn.execute("DELETE FROM settings WHERE key='conn_events'")


def _migration_21(conn: sqlite3.Connection) -> None:
    # B4: nodes stop being VLESS-only. `protocol` names what the row is; `password` is the
    # Trojan/Shadowsocks credential (VLESS keeps using `uuid`) and `method` the Shadowsocks
    # cipher. Explicit columns, not a JSON blob, because that is how this table already models
    # the VLESS fields — and because a query like "which nodes are Shadowsocks" should be one.
    cols = {r["name"] for r in conn.execute("PRAGMA table_info(nodes)").fetchall()}
    for column, default in (("protocol", "'vless'"), ("password", "''"), ("method", "''")):
        if column not in cols:
            conn.execute(f"ALTER TABLE nodes ADD COLUMN {column} TEXT NOT NULL DEFAULT {default}")


def _move_network_keys(conn: sqlite3.Connection) -> None:
    keys = sorted(NETWORK_KEYS)
    marks = ",".join("?" for _ in keys)
    conn.execute(f"INSERT INTO network_settings(network_id, key, value) "
                 f"SELECT 1, key, value FROM settings WHERE key IN ({marks}) "
                 f"ON CONFLICT(network_id, key) DO UPDATE SET value = excluded.value", keys)
    conn.execute(f"DELETE FROM settings WHERE key IN ({marks})", keys)


def _migration_22(conn: sqlite3.Connection) -> None:
    # Several client networks. Per-network settings move to `network_settings` keyed by network
    # id; today's setup becomes network 1 with the exact same values, so nothing reads a stale
    # global copy. One-way: migrate() leaves a pre-v3 copy of the file for a downgrade.
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS networks (
            id INTEGER PRIMARY KEY CHECK (id BETWEEN 1 AND 16),
            name TEXT NOT NULL,
            accent TEXT NOT NULL DEFAULT 'g2',
            vlan_id INTEGER UNIQUE,
            iface TEXT NOT NULL DEFAULT '',
            enabled INTEGER NOT NULL DEFAULT 1,
            gateway_access INTEGER NOT NULL DEFAULT 0,
            hwid_salt TEXT NOT NULL DEFAULT '',
            position INTEGER NOT NULL DEFAULT 0,
            created_at INTEGER NOT NULL DEFAULT 0
        )
        """
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS network_settings (
            network_id INTEGER NOT NULL REFERENCES networks(id) ON DELETE CASCADE,
            key TEXT NOT NULL,
            value TEXT NOT NULL,
            PRIMARY KEY (network_id, key)
        )
        """
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS network_access (
            src INTEGER NOT NULL REFERENCES networks(id) ON DELETE CASCADE,
            dst TEXT NOT NULL,
            PRIMARY KEY (src, dst)
        )
        """
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS subscription_networks (
            sub_id INTEGER NOT NULL REFERENCES subscriptions(id) ON DELETE CASCADE,
            network_id INTEGER NOT NULL REFERENCES networks(id) ON DELETE CASCADE,
            enabled INTEGER NOT NULL DEFAULT 1,
            injection_json TEXT,
            fetch_via TEXT NOT NULL DEFAULT 'own',
            PRIMARY KEY (sub_id, network_id)
        )
        """
    )
    # Guarded like the earlier migrations: tests (and a restored backup) can rewind user_version.
    def cols(table: str) -> set[str]:
        return {r["name"] for r in conn.execute(f"PRAGMA table_info({table})").fetchall()}

    if "per_network" not in cols("subscriptions"):
        conn.execute("ALTER TABLE subscriptions ADD COLUMN per_network INTEGER NOT NULL DEFAULT 0")
    if "network_id" not in cols("routing_rules"):
        conn.execute("ALTER TABLE routing_rules ADD COLUMN network_id INTEGER NOT NULL DEFAULT 1")
    conn.execute("DROP INDEX IF EXISTS uq_routing_rules_position")
    conn.execute("CREATE UNIQUE INDEX IF NOT EXISTS uq_routing_rules_net_position "
                 "ON routing_rules(network_id, position)")

    if "network_id" not in cols("traffic_minutes"):
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS traffic_minutes_v22 (
                network_id INTEGER NOT NULL DEFAULT 1,
                ts_min     INTEGER NOT NULL,
                up_bytes   INTEGER NOT NULL DEFAULT 0,
                down_bytes INTEGER NOT NULL DEFAULT 0,
                PRIMARY KEY (network_id, ts_min)
            )
            """
        )
        conn.execute("INSERT INTO traffic_minutes_v22(network_id, ts_min, up_bytes, down_bytes) "
                     "SELECT 1, ts_min, up_bytes, down_bytes FROM traffic_minutes")
        conn.execute("DROP TABLE traffic_minutes")
        conn.execute("ALTER TABLE traffic_minutes_v22 RENAME TO traffic_minutes")

    # NULL = shared (one fetch for every network); a value = fetched for that network only.
    if "network_id" not in cols("nodes"):
        conn.execute("ALTER TABLE nodes ADD COLUMN network_id INTEGER")
    conn.execute("DROP INDEX IF EXISTS uq_nodes_identity")
    conn.execute(
        """CREATE UNIQUE INDEX uq_nodes_identity
           ON nodes(COALESCE(network_id, 0), COALESCE(subscription_id, -1), address, port, uuid,
                    path, sni, short_id)""")
    if "network_id" not in cols("conn_events"):
        conn.execute("ALTER TABLE conn_events ADD COLUMN network_id INTEGER")  # NULL = gateway-wide

    row = conn.execute("SELECT value FROM settings WHERE key='segment_iface'").fetchone()
    # No stored row means the interface comes from the environment, which a migration cannot
    # see: leave it unset rather than guess (vlan_id is UNIQUE). The network layer resolves an
    # empty iface on network 1 from the loaded Settings.
    iface = row["value"] if row else ""
    head, dot, tail = iface.rpartition(".")
    vlan_id = int(tail) if dot and head and tail.isdigit() else None
    conn.execute(
        "INSERT OR IGNORE INTO networks(id, name, accent, vlan_id, iface, gateway_access, created_at) "
        "VALUES(1, 'Home', 'g2', ?, ?, 1, ?)", (vlan_id, iface, int(time.time())))
    _move_network_keys(conn)
    lan = conn.execute("SELECT value FROM network_settings WHERE network_id=1 AND "
                       "key='lan_access_enabled'").fetchone()
    if not (lan and lan["value"] == "0"):
        conn.execute("INSERT OR IGNORE INTO network_access(src, dst) VALUES(1, 'lan')")


def _write_pre_v3_copy(conn: sqlite3.Connection) -> None:
    """Snapshot the file once before the one-way multi-network migration (VACUUM INTO)."""
    row = conn.execute("PRAGMA database_list").fetchone()
    path = row["file"] if row else ""
    if not path:
        return  # :memory: — nothing to restore from
    copy = os.path.join(os.path.dirname(path), "pi_gw_panel.pre-v3.sqlite")
    if os.path.exists(copy):
        return
    # Written under a temporary name and renamed: a power cut mid-copy must not leave a
    # truncated file that a later boot mistakes for the finished snapshot.
    tmp = copy + ".tmp"
    if os.path.exists(tmp):
        os.remove(tmp)
    conn.execute("VACUUM INTO ?", (tmp,))
    _secure_path(tmp, 0o600, kind="database")
    fd = os.open(tmp, os.O_RDONLY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)
    os.replace(tmp, copy)


def _migration_23(conn: sqlite3.Connection) -> None:
    # Per-device exceptions on a pinned device: direct TCP destinations and A-only domains, each
    # a comma-separated list ('' = none).
    cols = {r["name"] for r in conn.execute("PRAGMA table_info(dhcp_reservations)").fetchall()}
    for name in ("direct", "a_only"):
        if name not in cols:
            conn.execute(f"ALTER TABLE dhcp_reservations ADD COLUMN {name} TEXT NOT NULL DEFAULT ''")


# (version, fn) ascending; each runs once when user_version < version.
_MIGRATIONS = [(1, _migration_1), (2, _migration_2), (3, _migration_3), (4, _migration_4),
               (5, _migration_5), (6, _migration_6), (7, _migration_7), (8, _migration_8),
               (9, _migration_9), (10, _migration_10), (11, _migration_11),
               (12, _migration_12), (13, _migration_13), (14, _migration_14),
               (15, _migration_15), (16, _migration_16), (17, _migration_17),
               (18, _migration_18), (19, _migration_19),
               (20, _migration_20), (21, _migration_21), (22, _migration_22),
               (23, _migration_23)]


def _assert_supported_schema(conn: sqlite3.Connection) -> int:
    version = int(conn.execute("PRAGMA user_version").fetchone()[0])
    latest = _MIGRATIONS[-1][0]
    if version > latest:
        raise RuntimeError(
            f"newer database schema {version} is not supported by this binary (max {latest}); "
            "back up the database and upgrade pi-gw-panel")
    return version


def migrate(conn: sqlite3.Connection) -> None:
    version = _assert_supported_schema(conn)
    if 0 < version < 22 and _MIGRATIONS[-1][0] >= 22:
        _write_pre_v3_copy(conn)
    for v, fn in _MIGRATIONS:
        if version < v:
            # Run each migration + its user_version bump in ONE explicit transaction (SQLite
            # DDL is transactional) so a crash mid-migration rolls back cleanly and user_version
            # only advances after fn() fully succeeds. Without the explicit BEGIN the sqlite3
            # module auto-opens a tx only before DML, letting a leading CREATE/ALTER commit on
            # its own and leave a half-applied schema with user_version unchanged.
            conn.execute("BEGIN")
            try:
                fn(conn)
                conn.execute(f"PRAGMA user_version = {int(v)}")
                conn.commit()
            except Exception:
                conn.rollback()
                raise
