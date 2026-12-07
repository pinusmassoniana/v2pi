import copy
import json
import logging
import sqlite3
import threading
import time
from pi_gw_panel.config import NETWORK_KEYS
from pi_gw_panel.models import (Node, NodeHealth, Reservation, RoutingRule, Subscription,
                                TuningProfile)


logger = logging.getLogger(__name__)


class TransactionRolledBack(RuntimeError):
    """A transaction was discarded even though its outermost block completed normally.

    Raised when an inner `with store.transaction():` failed and the caller swallowed that
    exception: the writes are gone, so returning normally would report data loss as success."""


class _Result:
    """Materialized result of one locked execute, so callers keep the existing
    `execute(...).fetchone()/.fetchall()/.lastrowid` pattern with no DB access after
    the lock is released."""
    __slots__ = ("lastrowid", "_rows")

    def __init__(self, lastrowid, rows):
        self.lastrowid = lastrowid
        self._rows = rows

    def fetchone(self):
        return self._rows[0] if self._rows else None

    def fetchall(self):
        return self._rows


class _SafeConn:
    """Serialize all access to a single sqlite connection shared across threads
    (uvicorn's pool, the probe/health executors, the traffic recorder). A bare shared
    connection raises `sqlite3.InterfaceError: bad parameter or other API misuse` under
    concurrent use; one re-entrant lock spanning execute+fetch (and commit) prevents it."""

    def __init__(self, conn: sqlite3.Connection):
        self._conn = conn
        self._lock = threading.RLock()
        self._transaction_depth = 0
        self._rollback_only = False
        self._closed = False

    def _ensure_open(self) -> None:
        if self._closed:
            raise sqlite3.ProgrammingError("Cannot operate on a closed database.")

    def execute(self, sql: str, params=()) -> _Result:
        with self._lock:
            self._ensure_open()
            cur = self._conn.execute(sql, params)
            return _Result(cur.lastrowid, cur.fetchall())

    def commit(self) -> None:
        # The underlying connection uses autocommit. Keeping this compatibility method a no-op
        # means legacy one-statement writers stay atomic while calls nested in transaction() can
        # no longer commit the caller's multi-statement unit prematurely.
        with self._lock:
            self._ensure_open()

    # transaction context (`with conn:` — used by the backup restore): hold the lock for
    # the whole transaction so it's both atomic and serialized against other threads.
    def __enter__(self):
        self._lock.acquire()
        try:
            self._ensure_open()
            if self._transaction_depth == 0:
                self._conn.execute("BEGIN")
                self._rollback_only = False
            self._transaction_depth += 1
            return self
        except Exception:
            self._lock.release()
            raise

    def __exit__(self, exc_type, exc, tb):
        try:
            if exc_type is not None:
                self._rollback_only = True
            self._transaction_depth -= 1
            if self._transaction_depth == 0:
                rollback_only, self._rollback_only = self._rollback_only, False
                if rollback_only:
                    self._conn.rollback()
                    if exc_type is None:
                        # A nested block failed and its caller swallowed the exception, so the
                        # whole unit was discarded while this block is exiting cleanly. Staying
                        # silent here reports data loss as success — raise instead.
                        raise TransactionRolledBack(
                            "transaction rolled back: a nested block failed and its exception "
                            "was handled inside the transaction")
                else:
                    self._conn.commit()
            return False
        finally:
            self._lock.release()

    def close(self) -> None:
        with self._lock:
            if self._closed:
                return
            if self._transaction_depth:
                raise RuntimeError("cannot close database during a transaction")
            self._conn.close()
            self._closed = True


def _csv(text) -> tuple[str, ...]:
    return tuple(part for part in (text or "").split(",") if part)


def _safe_json(row: sqlite3.Row, field: str, fallback, expected_type):
    raw = row[field]
    try:
        value = json.loads(raw) if raw else expected_type()
        if not isinstance(value, expected_type):
            raise ValueError(f"expected {expected_type.__name__}")
        return value
    except (json.JSONDecodeError, TypeError, ValueError) as exc:
        row_id = row["id"] if "id" in row.keys() else row["node_id"]
        logger.warning("invalid JSON in %s for row %s: %s", field, row_id, exc)
        return fallback()

_NODE_COLS = ("name", "address", "port", "uuid", "protocol", "password", "method",
              "transport", "sni",
              "public_key", "short_id", "fingerprint", "flow",
              "network", "security", "path", "host", "mode", "alpn", "note",
              "subscription_id", "stale", "tuning_profile_id", "position", "network_id")

# Scalar profile columns (attr name == column name). `noises` is stored separately as JSON.
_PROFILE_COLS = ("name", "fingerprint", "frag_enabled", "frag_packets", "frag_length",
                 "frag_interval", "mux_enabled", "doh_enabled", "doh_url", "quic",
                 "noise_enabled", "xhttp_padding", "xmux_max_concurrency", "xmux_max_connections",
                 "mux_concurrency", "xudp_proxy_udp443", "alpn", "tls_min", "tls_max")
_PROFILE_BOOL_COLS = {"frag_enabled", "mux_enabled", "doh_enabled", "noise_enabled"}
_INSERT_NODE = (
    f"INSERT INTO nodes ({', '.join(_NODE_COLS)}) "
    f"VALUES ({', '.join(['?'] * len(_NODE_COLS))})"
)


def _node_values(node: Node) -> tuple:
    return tuple(int(getattr(node, c)) if c == "stale" else getattr(node, c)
                 for c in _NODE_COLS)


def _row_to_node(row: sqlite3.Row) -> Node:
    return Node(
        id=row["id"], name=row["name"], address=row["address"], port=row["port"],
        uuid=row["uuid"], protocol=row["protocol"], password=row["password"],
        method=row["method"], transport=row["transport"], sni=row["sni"],
        public_key=row["public_key"], short_id=row["short_id"],
        fingerprint=row["fingerprint"], flow=row["flow"],
        network=row["network"], security=row["security"], path=row["path"],
        host=row["host"], mode=row["mode"], alpn=row["alpn"], note=row["note"],
        subscription_id=row["subscription_id"], stale=bool(row["stale"]),
        tuning_profile_id=row["tuning_profile_id"], position=row["position"],
        network_id=row["network_id"],
    )


def _row_to_sub(row: sqlite3.Row) -> Subscription:
    return Subscription(
        id=row["id"], name=row["name"], url=row["url"],
        injection=_safe_json(row, "injection_json", dict, dict),
        interval_sec=row["interval_sec"], enabled=bool(row["enabled"]),
        default_profile_id=row["default_profile_id"],
        last_fetched=row["last_fetched"], last_status=row["last_status"],
        last_path=row["last_path"], last_error=row["last_error"],
        up_bytes=row["up_bytes"], down_bytes=row["down_bytes"],
        total_bytes=row["total_bytes"], expire_at=row["expire_at"],
        last_skipped=_safe_json(row, "last_skipped", dict, dict),
        per_network=bool(row["per_network"]),
    )


def _profile_values(p: TuningProfile) -> tuple:
    return tuple(int(getattr(p, c)) if c in _PROFILE_BOOL_COLS else getattr(p, c)
                 for c in _PROFILE_COLS)


def _row_to_profile(row: sqlite3.Row) -> TuningProfile:
    keys = row.keys()

    def g(name, default=""):
        return row[name] if name in keys else default
    return TuningProfile(
        id=row["id"], name=row["name"], fingerprint=row["fingerprint"],
        frag_enabled=bool(row["frag_enabled"]), frag_packets=row["frag_packets"],
        frag_length=row["frag_length"], frag_interval=row["frag_interval"],
        mux_enabled=bool(row["mux_enabled"]), doh_enabled=bool(row["doh_enabled"]),
        doh_url=row["doh_url"], quic=row["quic"],
        noise_enabled=bool(g("noise_enabled", 0)),
        noises=_safe_json(row, "noises_json", list, list),
        xhttp_padding=g("xhttp_padding"), xmux_max_concurrency=g("xmux_max_concurrency"),
        xmux_max_connections=g("xmux_max_connections"), mux_concurrency=g("mux_concurrency"),
        xudp_proxy_udp443=g("xudp_proxy_udp443"), alpn=g("alpn"),
        tls_min=g("tls_min"), tls_max=g("tls_max"),
    )


def _row_to_health(row: sqlite3.Row) -> NodeHealth:
    def b(v):
        return None if v is None else bool(v)
    keys = row.keys()
    lat = _safe_json(row, "lat_history", list, list) if "lat_history" in keys else []
    return NodeHealth(
        node_id=row["node_id"], last_tcp_ok=b(row["last_tcp_ok"]), last_tcp_ms=row["last_tcp_ms"],
        last_http_ok=b(row["last_http_ok"]), last_http_ms=row["last_http_ms"],
        last_real_ok=b(row["last_real_ok"]), last_real_ms=row["last_real_ms"],
        egress_ip=row["egress_ip"], checked_at=row["checked_at"], fail_count=row["fail_count"],
        egress_ip6=(row["egress_ip6"] if "egress_ip6" in keys else None),
        lat_history=lat,
    )


class NodeStore:
    def __init__(self, conn: sqlite3.Connection):
        # wrap in a lock-serialized proxy so concurrent threads can't corrupt the
        # single shared connection (sqlite "bad parameter or other API misuse")
        self._conn = _SafeConn(conn)
        # Which client network the per-network data (NETWORK_KEYS, routing, traffic) belongs to.
        # A plain store is network 1's view, so single-network callers need no change.
        self.net_id = 1

    def scoped(self, net_id: int) -> "NodeStore":
        """The same store (shared connection and lock) viewed as network `net_id`."""
        view = copy.copy(self)
        view.net_id = int(net_id)
        return view

    def transaction(self):
        """Hold the store's single connection lock for one explicit DB transaction."""
        return self._conn

    def close(self) -> None:
        self._conn.close()

    # --- nodes ---
    def add_node(self, node: Node) -> int:
        cur = self._conn.execute(_INSERT_NODE, _node_values(node))
        self._conn.commit()
        return int(cur.lastrowid)

    def get_node(self, node_id: int) -> Node | None:
        row = self._conn.execute("SELECT * FROM nodes WHERE id = ?", (node_id,)).fetchone()
        return _row_to_node(row) if row else None

    def get_node_by_identity(self, sub_id: int | None, address: str, port: int, uuid: str,
                             path: str = "", sni: str = "", short_id: str = "",
                             network_id: int | None = None) -> Node | None:
        # Scoped to the owning subscription so two subscriptions with the same server each
        # keep their own copy instead of fighting over one row. `IS` matches NULL too, so a
        # sub-refresh scoped to a real sub_id can never steal a manual (NULL) or other-sub node.
        # sni/short_id are part of the identity so a reality feed that presents many concurrent
        # exit configs on one IP:port (differing only by SNI/shortId) keeps them as distinct nodes.
        row = self._conn.execute(
            "SELECT * FROM nodes WHERE subscription_id IS ? AND address = ? AND port = ? "
            "AND uuid = ? AND path = ? AND sni = ? AND short_id = ? AND network_id IS ?",
            (sub_id, address, port, uuid, path, sni, short_id, network_id)).fetchone()
        return _row_to_node(row) if row else None

    def list_nodes(self) -> list[Node]:
        rows = self._conn.execute("SELECT * FROM nodes ORDER BY position, id").fetchall()
        return [_row_to_node(r) for r in rows]

    def list_nodes_for_sub(self, sub_id: int, network_id: "int | None | object" = ...) -> list[Node]:
        """The subscription's nodes; with `network_id`, only that network's copies (None = the
        shared rows a per-network feed is not fetching)."""
        if network_id is ...:
            rows = self._conn.execute(
                "SELECT * FROM nodes WHERE subscription_id = ? ORDER BY position, id",
                (sub_id,)).fetchall()
        else:
            rows = self._conn.execute(
                "SELECT * FROM nodes WHERE subscription_id = ? AND network_id IS ? "
                "ORDER BY position, id", (sub_id, network_id)).fetchall()
        return [_row_to_node(r) for r in rows]

    def get_sub_networks(self, sub_id: int) -> dict[int, dict]:
        """{net_id: {enabled, injection, fetch_via}} for a per-network subscription's rows."""
        rows = self._conn.execute(
            "SELECT network_id, enabled, injection_json, fetch_via FROM subscription_networks "
            "WHERE sub_id = ?", (sub_id,)).fetchall()
        return {r["network_id"]: {"enabled": bool(r["enabled"]),
                                  "injection": json.loads(r["injection_json"]) if r["injection_json"] else None,
                                  "fetch_via": r["fetch_via"]} for r in rows}

    def set_sub_network(self, sub_id: int, net_id: int, *, enabled: bool,
                        injection: dict | None, fetch_via: str) -> None:
        self._conn.execute(
            "INSERT INTO subscription_networks(sub_id, network_id, enabled, injection_json, fetch_via) "
            "VALUES(?, ?, ?, ?, ?) ON CONFLICT(sub_id, network_id) DO UPDATE SET "
            "enabled = excluded.enabled, injection_json = excluded.injection_json, "
            "fetch_via = excluded.fetch_via",
            (sub_id, net_id, int(enabled), json.dumps(injection) if injection is not None else None,
             fetch_via))
        self._conn.commit()

    def node_counts_by_sub(self) -> dict[int, int]:
        """{subscription_id: node count} in one query (avoids an N+1 in the subs list)."""
        rows = self._conn.execute(
            "SELECT subscription_id, COUNT(*) AS n FROM nodes "
            "WHERE subscription_id IS NOT NULL GROUP BY subscription_id").fetchall()
        return {r["subscription_id"]: r["n"] for r in rows}

    def update_node(self, node: Node) -> None:
        assert node.id is not None
        sets = ", ".join(f"{c} = ?" for c in _NODE_COLS)
        self._conn.execute(f"UPDATE nodes SET {sets} WHERE id = ?",
                           (*_node_values(node), node.id))
        self._conn.commit()

    def delete_node(self, node_id: int) -> None:
        # Drop the node's health row too (no FK/ON DELETE on node_health) so deletes —
        # including the churn from every sub refresh — don't leave orphans behind.
        # One transaction so both deletes are atomic (audit P1).
        with self._conn:
            self._conn.execute("DELETE FROM node_health WHERE node_id = ?", (node_id,))
            self._conn.execute("DELETE FROM nodes WHERE id = ?", (node_id,))

    def reorder_nodes(self, node_ids: list[int]) -> None:
        """Set ``position`` = list index for the given node ids (manual-node reorder).
        Ids not in the list are left untouched."""
        # One transaction so all position updates land (or roll back) together (audit P1).
        with self._conn:
            for i, nid in enumerate(node_ids):
                self._conn.execute("UPDATE nodes SET position = ? WHERE id = ?", (i, nid))

    def detach_nodes(self, node_ids: list[int]) -> None:
        """Detach nodes from their subscription (→ manual Servers); the rows survive so a
        live/active connection is kept."""
        for nid in node_ids:
            self._conn.execute("UPDATE nodes SET subscription_id = NULL WHERE id = ?", (nid,))
        self._conn.commit()

    def mark_stale(self, node_id: int, stale: bool) -> None:
        self._conn.execute("UPDATE nodes SET stale = ? WHERE id = ?", (int(stale), node_id))
        self._conn.commit()

    # --- settings (k/v) ---
    def set_setting(self, key: str, value: str) -> None:
        if key == "lan_access_enabled":
            self.set_access(self.net_id, "lan", value == "1")   # the matrix is the truth
        if key in NETWORK_KEYS:
            self._conn.execute(
                "INSERT INTO network_settings(network_id, key, value) VALUES(?, ?, ?) "
                "ON CONFLICT(network_id, key) DO UPDATE SET value = excluded.value",
                (self.net_id, key, value))
        else:
            self._conn.execute(
                "INSERT INTO settings(key, value) VALUES(?, ?) "
                "ON CONFLICT(key) DO UPDATE SET value = excluded.value", (key, value))
        self._conn.commit()

    # --- client networks ---
    def network_ids(self) -> list[int]:
        return [r["id"] for r in self._conn.execute("SELECT id FROM networks ORDER BY id").fetchall()]

    def get_access(self, net_id: int | None = None) -> frozenset:
        """Destinations network `net_id` (default: this view's) may open: ids as text, "lan"."""
        rows = self._conn.execute("SELECT dst FROM network_access WHERE src = ?",
                                  (self.net_id if net_id is None else net_id,)).fetchall()
        return frozenset(r["dst"] for r in rows)

    def set_access(self, src: int, dst: str, allowed: bool) -> None:
        if allowed:
            self._conn.execute("INSERT OR IGNORE INTO network_access(src, dst) VALUES(?, ?)",
                               (src, dst))
        else:
            self._conn.execute("DELETE FROM network_access WHERE src = ? AND dst = ?", (src, dst))
        self._conn.commit()

    _NETWORK_COLS = ("id", "name", "accent", "vlan_id", "iface", "enabled", "gateway_access",
                     "hwid_salt", "position", "created_at")

    def list_networks(self) -> list[dict]:
        rows = self._conn.execute(
            f"SELECT {', '.join(self._NETWORK_COLS)} FROM networks ORDER BY id").fetchall()
        return [dict(r) for r in rows]

    def insert_network(self, **fields) -> None:
        cols = [c for c in self._NETWORK_COLS if c in fields]
        self._conn.execute(f"INSERT INTO networks({', '.join(cols)}) VALUES({', '.join('?' * len(cols))})",
                           [fields[c] for c in cols])
        self._conn.commit()

    def update_network(self, net_id: int, **fields) -> None:
        cols = [c for c in self._NETWORK_COLS if c in fields and c != "id"]
        if cols:
            self._conn.execute(f"UPDATE networks SET {', '.join(c + ' = ?' for c in cols)} WHERE id = ?",
                               [fields[c] for c in cols] + [net_id])
            self._conn.commit()

    def delete_network(self, net_id: int) -> None:
        """Every row that belongs to network `net_id`; its settings and outgoing access rows go
        with the `networks` row (ON DELETE CASCADE), the rest are named here."""
        with self.transaction():
            for sql in ("DELETE FROM network_access WHERE dst = ?",
                        "DELETE FROM routing_rules WHERE network_id = ?",
                        "DELETE FROM traffic_minutes WHERE network_id = ?",
                        "DELETE FROM nodes WHERE network_id = ?",
                        "DELETE FROM conn_events WHERE network_id = ?",
                        "DELETE FROM subscription_networks WHERE network_id = ?",
                        "DELETE FROM network_settings WHERE network_id = ?",
                        "DELETE FROM network_access WHERE src = ?",
                        "DELETE FROM networks WHERE id = ?"):
                self._conn.execute(sql, (str(net_id) if "dst" in sql else net_id,))

    def replace_access(self, rows: list[tuple[int, str]], gateway: dict[int, bool]) -> None:
        """The whole access matrix and the gateway flags, in one transaction."""
        with self.transaction():
            self._replace_access(rows, gateway)

    def _replace_access(self, rows: list[tuple[int, str]], gateway: dict[int, bool]) -> None:
        self._conn.execute("DELETE FROM network_access")
        for row in rows:
            self._conn.execute("INSERT OR IGNORE INTO network_access(src, dst) VALUES(?, ?)", row)
        for net_id, allowed in gateway.items():
            self._conn.execute("UPDATE networks SET gateway_access = ? WHERE id = ?",
                               (int(allowed), net_id))
        lan = {src for src, dst in rows if dst == "lan"}
        for net_id in self.network_ids():     # the legacy key mirrors the matrix
            self._conn.execute(
                "INSERT INTO network_settings(network_id, key, value) VALUES(?, 'lan_access_enabled', ?) "
                "ON CONFLICT(network_id, key) DO UPDATE SET value = excluded.value",
                (net_id, "1" if net_id in lan else "0"))
        self._conn.commit()

    def gateway_access(self) -> bool:
        row = self._conn.execute("SELECT gateway_access FROM networks WHERE id = ?",
                                 (self.net_id,)).fetchone()
        return bool(row["gateway_access"]) if row else self.net_id == 1

    def get_setting(self, key: str) -> str | None:
        if key in NETWORK_KEYS:
            row = self._conn.execute(
                "SELECT value FROM network_settings WHERE network_id = ? AND key = ?",
                (self.net_id, key)).fetchone()
        else:
            row = self._conn.execute("SELECT value FROM settings WHERE key = ?", (key,)).fetchone()
        return row["value"] if row else None

    def get_settings_map(self) -> dict[str, str]:
        """All settings in one query — for hot read paths that need several at once.
        Gateway-wide keys plus this network's own (network rows come last and win)."""
        rows = self._conn.execute(
            "SELECT key, value FROM settings UNION ALL "
            "SELECT key, value FROM network_settings WHERE network_id = ?",
            (self.net_id,)).fetchall()
        return {r["key"]: r["value"] for r in rows}

    # --- api tokens ---
    def create_token(self, name: str, scope: str, token_hash: str, prefix: str,
                     expires_at: int | None = None) -> dict:
        """Insert a token (caller generates the secret + hash). Returns the metadata row only —
        the caller adds the one-time full secret to its response; the secret is never stored."""
        now = int(time.time())
        cur = self._conn.execute(
            "INSERT INTO api_tokens(name, token_hash, scope, prefix, created_at, expires_at) "
            "VALUES(?, ?, ?, ?, ?, ?)",
            (name, token_hash, scope, prefix, now, expires_at))
        self._conn.commit()
        return {"id": int(cur.lastrowid), "name": name, "scope": scope, "prefix": prefix,
                "created_at": now, "last_used_at": None, "expires_at": expires_at}

    def list_tokens(self) -> list[dict]:
        rows = self._conn.execute(
            "SELECT id, name, scope, prefix, created_at, last_used_at, expires_at FROM api_tokens "
            "ORDER BY id").fetchall()
        return [dict(r) for r in rows]

    def get_token_by_hash(self, token_hash: str) -> dict | None:
        row = self._conn.execute(
            "SELECT id, scope, prefix, expires_at FROM api_tokens WHERE token_hash = ?",
            (token_hash,)).fetchone()
        return dict(row) if row else None

    def touch_token(self, token_id: int) -> None:
        """Throttled last-used stamp: at most ~once/60s, so token auth doesn't write per request."""
        now = int(time.time())
        self._conn.execute(
            "UPDATE api_tokens SET last_used_at = ? WHERE id = ? "
            "AND (last_used_at IS NULL OR last_used_at < ?)", (now, token_id, now - 60))
        self._conn.commit()

    def delete_token(self, token_id: int) -> bool:
        """True only for the caller that actually removed the row.

        Probe + delete run in one transaction: as two separately-locked autocommitting
        statements, two concurrent revocations both saw the row and both reported (and
        audited) a success for the same single deletion."""
        with self._conn:
            found = self._conn.execute(
                "SELECT 1 FROM api_tokens WHERE id = ?", (token_id,)).fetchone()
            if found is None:
                return False
            self._conn.execute("DELETE FROM api_tokens WHERE id = ?", (token_id,))
            return True

    # --- audit log (N2) ---
    _AUDIT_CAP = 2000

    def add_audit(self, ts: int, actor: str, method: str, path: str, status: int) -> None:
        """Append one mutation record, pruning everything older than the newest _AUDIT_CAP
        rows in the same commit (O(1) — id is monotonic)."""
        # One transaction so the insert + prune are atomic (audit P1).
        with self._conn:
            cur = self._conn.execute(
                "INSERT INTO audit_log(ts, actor, method, path, status) VALUES(?, ?, ?, ?, ?)",
                (ts, actor, method, path, status))
            self._conn.execute("DELETE FROM audit_log WHERE id <= ?",
                               (int(cur.lastrowid) - self._AUDIT_CAP,))

    def list_audit(self, limit: int = 100) -> list[dict]:
        """Newest-first audit entries."""
        rows = self._conn.execute(
            "SELECT ts, actor, method, path, status FROM audit_log ORDER BY id DESC LIMIT ?",
            (max(1, min(limit, self._AUDIT_CAP)),)).fetchall()
        return [dict(r) for r in rows]

    # --- traffic minutes (N4) ---
    _TRAFFIC_RETENTION_MIN = 90 * 24 * 60   # ~90 days of 1-min samples

    def add_traffic_minute(self, ts_min: int, up_bytes: int, down_bytes: int) -> None:
        """Upsert one minute of proxy bytes (additive on conflict — a recorder restart within
        the same minute must not lose the earlier slice). Prunes beyond the retention window."""
        # One transaction so the upsert + prune are atomic (audit P1).
        with self._conn:
            newest = self._conn.execute(
                "SELECT MAX(ts_min) AS m FROM traffic_minutes").fetchone()["m"]
            self._conn.execute(
                "INSERT INTO traffic_minutes(network_id, ts_min, up_bytes, down_bytes) "
                "VALUES(?, ?, ?, ?) "
                "ON CONFLICT(network_id, ts_min) DO UPDATE SET "
                "up_bytes = up_bytes + excluded.up_bytes, "
                "down_bytes = down_bytes + excluded.down_bytes",
                (self.net_id, ts_min, up_bytes, down_bytes))
            # `ts_min` is raw wall clock, so one NTP/RTC step forward would otherwise put the
            # prune floor 90 days past every stored row and wipe the whole history in a single
            # call. Anchor the floor to the newest sample that already survived instead: a lone
            # far-future sample can no longer delete anything, while a series that genuinely
            # advances past the window still prunes on the next sample.
            anchor = ts_min if newest is None else min(int(ts_min), int(newest))
            self._conn.execute("DELETE FROM traffic_minutes WHERE ts_min < ?",
                               (anchor - self._TRAFFIC_RETENTION_MIN,))

    def traffic_days(self, since_min: int, tz_offset_sec: int = 0) -> list[dict]:
        """A7: per-DAY totals, aggregated in SQL. 90 days is ~129k minute rows — pulling them
        into Python to add up would be the slowest thing this panel does.

        Days are cut on the gateway's own clock (`tz_offset_sec`), because the operator reads
        "today" as the gateway's today; the card says which.
        """
        rows = self._conn.execute(
            "SELECT ((ts_min * 60 + ?) / 86400) AS day, SUM(up_bytes) AS up_bytes, "
            "SUM(down_bytes) AS down_bytes FROM traffic_minutes WHERE network_id = ? AND ts_min >= ? "
            "GROUP BY day ORDER BY day",
            (int(tz_offset_sec), self.net_id, int(since_min))).fetchall()
        return [{"day": int(r["day"]), "up_bytes": int(r["up_bytes"] or 0),
                 "down_bytes": int(r["down_bytes"] or 0)} for r in rows]

    def traffic_total(self, since_min: int, until_min: int | None = None) -> dict:
        sql = ("SELECT SUM(up_bytes) AS up_bytes, SUM(down_bytes) AS down_bytes "
               "FROM traffic_minutes WHERE network_id = ? AND ts_min >= ?")
        params: list = [self.net_id, int(since_min)]
        if until_min is not None:
            sql += " AND ts_min < ?"
            params.append(int(until_min))
        row = self._conn.execute(sql, params).fetchone()
        return {"up_bytes": int(row["up_bytes"] or 0), "down_bytes": int(row["down_bytes"] or 0)}

    def traffic_minutes(self, since_min: int) -> list[dict]:
        """Per-minute samples (ascending) since `since_min` (unix//60)."""
        rows = self._conn.execute(
            "SELECT ts_min, up_bytes, down_bytes FROM traffic_minutes "
            "WHERE network_id = ? AND ts_min >= ? ORDER BY ts_min",
            (self.net_id, since_min)).fetchall()
        return [dict(r) for r in rows]

    # --- subscriptions ---
    def add_subscription(self, sub: Subscription) -> int:
        cur = self._conn.execute(
            "INSERT INTO subscriptions(name, url, injection_json, interval_sec, enabled, "
            "default_profile_id, per_network) VALUES(?, ?, ?, ?, ?, ?, ?)",
            (sub.name, sub.url, json.dumps(sub.injection), sub.interval_sec,
             int(sub.enabled), sub.default_profile_id, int(sub.per_network)))
        self._conn.commit()
        return int(cur.lastrowid)

    def get_subscription(self, sub_id: int) -> Subscription | None:
        row = self._conn.execute("SELECT * FROM subscriptions WHERE id = ?", (sub_id,)).fetchone()
        return _row_to_sub(row) if row else None

    def list_subscriptions(self) -> list[Subscription]:
        rows = self._conn.execute("SELECT * FROM subscriptions ORDER BY id").fetchall()
        return [_row_to_sub(r) for r in rows]

    def update_subscription(self, sub: Subscription) -> None:
        assert sub.id is not None
        self._conn.execute(
            "UPDATE subscriptions SET name=?, url=?, injection_json=?, interval_sec=?, "
            "enabled=?, default_profile_id=?, last_fetched=?, last_status=?, last_path=?, "
            "last_error=?, up_bytes=?, down_bytes=?, total_bytes=?, expire_at=?, per_network=? "
            "WHERE id=?",
            (sub.name, sub.url, json.dumps(sub.injection), sub.interval_sec,
             int(sub.enabled), sub.default_profile_id, sub.last_fetched, sub.last_status,
             sub.last_path, sub.last_error, sub.up_bytes, sub.down_bytes, sub.total_bytes,
             sub.expire_at, int(sub.per_network), sub.id))
        self._conn.commit()

    def update_subscription_refresh(self, sub: Subscription, *, success: bool) -> None:
        """Persist only fetch-owned columns so a concurrent PATCH cannot be overwritten."""
        assert sub.id is not None
        self._conn.execute(
            "UPDATE subscriptions SET "
            "last_fetched=CASE WHEN ? THEN ? ELSE last_fetched END, "
            "last_status=?, last_path=?, last_error=?, up_bytes=?, down_bytes=?, "
            "total_bytes=?, expire_at=?, last_skipped=? WHERE id=?",
            (int(success), sub.last_fetched, sub.last_status, sub.last_path, sub.last_error,
             sub.up_bytes, sub.down_bytes, sub.total_bytes, sub.expire_at,
             json.dumps(sub.last_skipped or {}, separators=(",", ":")), sub.id))
        self._conn.commit()

    def delete_subscription(self, sub_id: int) -> None:
        # Detach nodes (→ manual) so a live/active connection survives, then drop the sub.
        # One transaction so the detach + delete are atomic (audit P1).
        with self._conn:
            self._conn.execute(
                "UPDATE nodes SET subscription_id = NULL WHERE subscription_id = ?", (sub_id,))
            self._conn.execute("DELETE FROM subscriptions WHERE id = ?", (sub_id,))
            self._conn.execute("DELETE FROM settings WHERE key = ?",
                               (f"subscription_shrink:{sub_id}",))

    # --- tuning profiles ---
    def add_profile(self, p: TuningProfile) -> int:
        cols = _PROFILE_COLS + ("noises_json",)
        cur = self._conn.execute(
            f"INSERT INTO tuning_profiles ({', '.join(cols)}) "
            f"VALUES ({', '.join(['?'] * len(cols))})",
            (*_profile_values(p), json.dumps(p.noises)))
        self._conn.commit()
        return int(cur.lastrowid)

    def get_profile(self, profile_id: int) -> TuningProfile | None:
        row = self._conn.execute(
            "SELECT * FROM tuning_profiles WHERE id = ?", (profile_id,)).fetchone()
        return _row_to_profile(row) if row else None

    def list_profiles(self) -> list[TuningProfile]:
        rows = self._conn.execute("SELECT * FROM tuning_profiles ORDER BY id").fetchall()
        return [_row_to_profile(r) for r in rows]

    def update_profile(self, p: TuningProfile) -> None:
        assert p.id is not None
        cols = _PROFILE_COLS + ("noises_json",)
        sets = ", ".join(f"{c} = ?" for c in cols)
        self._conn.execute(f"UPDATE tuning_profiles SET {sets} WHERE id = ?",
                           (*_profile_values(p), json.dumps(p.noises), p.id))
        self._conn.commit()

    def delete_profile(self, profile_id: int) -> None:
        # Detach referencing nodes (→ inherit the global default) before removing the profile.
        # One transaction so the detach + delete are atomic (audit P1).
        with self._conn:
            self._conn.execute(
                "UPDATE nodes SET tuning_profile_id = NULL WHERE tuning_profile_id = ?", (profile_id,))
            self._conn.execute("DELETE FROM tuning_profiles WHERE id = ?", (profile_id,))

    def get_default_profile(self) -> TuningProfile | None:
        did = self.get_setting("default_profile_id")
        return self.get_profile(int(did)) if did else None

    def set_default_profile(self, profile_id: int) -> None:
        self.set_setting("default_profile_id", str(profile_id))

    # --- routing rules (ordered) ---
    def get_routing(self) -> list[RoutingRule]:
        rows = self._conn.execute(
            "SELECT * FROM routing_rules WHERE network_id = ? ORDER BY position",
            (self.net_id,)).fetchall()
        out = []
        for r in rows:
            keys = r.keys()
            out.append(RoutingRule(
                id=r["id"], position=r["position"], type=r["type"], value=r["value"],
                action=r["action"],
                enabled=bool(r["enabled"]) if "enabled" in keys else True,
                label=r["label"] if "label" in keys else "",
                dataset=r["dataset"] if "dataset" in keys else ""))
        return out

    def replace_routing(self, rules: list[RoutingRule]) -> None:
        # Whole-list replace: positions are re-derived from list order (0..n-1).
        # One transaction so the DELETE + N INSERTs are atomic — a concurrent commit can't
        # flush the empty-table state between them (audit P1).
        with self._conn:
            self._conn.execute("DELETE FROM routing_rules WHERE network_id = ?", (self.net_id,))
            for i, r in enumerate(rules):
                self._conn.execute(
                    "INSERT INTO routing_rules(network_id, position, type, value, action, enabled, "
                    "label, dataset) VALUES(?, ?, ?, ?, ?, ?, ?, ?)",
                    (self.net_id, i, r.type, r.value, r.action, int(getattr(r, "enabled", True)),
                     getattr(r, "label", ""), getattr(r, "dataset", "")))

    # --- DHCP reservations (A4) ---
    def list_reservations(self) -> list[Reservation]:
        rows = self._conn.execute(
            "SELECT * FROM dhcp_reservations ORDER BY ip").fetchall()
        return [Reservation(id=r["id"], mac=r["mac"], ip=r["ip"], name=r["name"],
                            created_at=r["created_at"], direct=_csv(r["direct"]),
                            a_only=_csv(r["a_only"])) for r in rows]

    def add_reservation(self, r: Reservation) -> int:
        cur = self._conn.execute(
            "INSERT INTO dhcp_reservations(mac, ip, name, created_at, direct, a_only) "
            "VALUES(?, ?, ?, ?, ?, ?)",
            (r.mac, r.ip, r.name, r.created_at, ",".join(r.direct), ",".join(r.a_only)))
        self._conn.commit()
        return cur.lastrowid

    def rename_reservation(self, res_id: int, name: str) -> None:
        self._conn.execute("UPDATE dhcp_reservations SET name=? WHERE id=?", (name, res_id))
        self._conn.commit()

    def set_reservation_exceptions(self, res_id: int, direct, a_only) -> None:
        self._conn.execute("UPDATE dhcp_reservations SET direct=?, a_only=? WHERE id=?",
                           (",".join(direct), ",".join(a_only), res_id))
        self._conn.commit()

    def delete_reservation(self, res_id: int) -> None:
        self._conn.execute("DELETE FROM dhcp_reservations WHERE id=?", (res_id,))
        self._conn.commit()

    # --- connection events (A9) ---
    _EVENT_RETENTION_SEC = 30 * 86400
    _EVENT_CAP = 5000

    def add_event(self, ts: int, kind: str, detail: str) -> None:
        """Append one event and prune. Two bounds, not one: 30 days answers "how often did this
        happen", and the row cap keeps a loop that reports every tick from filling the disk
        between prunes."""
        with self._conn:
            # BEFORE the insert: read it after and a far-future event is its own anchor, which
            # is exactly the clock step this guard exists to survive.
            newest = self._conn.execute("SELECT MAX(ts) AS m FROM conn_events").fetchone()["m"]
            self._conn.execute(
                "INSERT INTO conn_events(ts, kind, detail, network_id) VALUES(?, ?, ?, ?)",
                (int(ts), kind[:64], (detail or "")[:512], self.net_id))
            # Anchored to the newest stored event, like the traffic tables: one far-future
            # timestamp (a clock step) must not delete the whole history.
            anchor = int(ts) if newest is None else min(int(ts), int(newest))
            self._conn.execute("DELETE FROM conn_events WHERE ts < ?",
                               (anchor - self._EVENT_RETENTION_SEC,))
            self._conn.execute(
                "DELETE FROM conn_events WHERE id <= "
                "(SELECT MAX(id) FROM conn_events) - ?", (self._EVENT_CAP,))

    def list_events(self, *, since: int = 0, kind: str = "", limit: int = 200) -> list[dict]:
        """Newest LAST, the order the panel has always shown them in."""
        # This network's events plus gateway-wide ones (NULL: written before networks existed).
        sql = ("SELECT ts, kind, detail FROM conn_events WHERE ts >= ? "
               "AND (network_id = ? OR network_id IS NULL)")
        params: list = [int(since), self.net_id]
        if kind:
            sql += " AND kind = ?"
            params.append(kind)
        sql += " ORDER BY id DESC LIMIT ?"
        params.append(max(1, min(int(limit), self._EVENT_CAP)))
        rows = self._conn.execute(sql, params).fetchall()
        return [dict(r) for r in reversed(rows)]

    def count_events(self, kind: str, since: int) -> int:
        row = self._conn.execute(
            "SELECT COUNT(*) AS n FROM conn_events WHERE kind = ? AND ts >= ? "
            "AND (network_id = ? OR network_id IS NULL)",
            (kind, int(since), self.net_id)).fetchone()
        return int(row["n"] if row else 0)

    # --- per-device traffic (B1) ---
    _DEVICE_RETENTION_MIN = 90 * 24 * 60      # the same window traffic_minutes keeps

    def add_device_minute(self, ip: str, ts_min: int, up_bytes: int, down_bytes: int) -> None:
        """Add this minute's bytes for one device. Additive on conflict, and pruned against the
        NEWEST stored sample rather than this one, so a clock step into the future cannot wipe
        the history in a single call (the same guard `add_traffic_minute` carries)."""
        with self._conn:
            newest = self._conn.execute(
                "SELECT MAX(ts_min) AS m FROM device_minutes").fetchone()["m"]
            self._conn.execute(
                "INSERT INTO device_minutes(ip, ts_min, up_bytes, down_bytes) VALUES(?, ?, ?, ?) "
                "ON CONFLICT(ip, ts_min) DO UPDATE SET up_bytes = up_bytes + excluded.up_bytes, "
                "down_bytes = down_bytes + excluded.down_bytes",
                (ip, ts_min, int(up_bytes), int(down_bytes)))
            anchor = ts_min if newest is None else min(int(ts_min), int(newest))
            self._conn.execute("DELETE FROM device_minutes WHERE ts_min < ?",
                               (anchor - self._DEVICE_RETENTION_MIN,))

    def device_usage(self, since_min: int) -> list[dict]:
        """Totals per device since `since_min` (unix//60), busiest first."""
        rows = self._conn.execute(
            "SELECT ip, SUM(up_bytes) AS up_bytes, SUM(down_bytes) AS down_bytes "
            "FROM device_minutes WHERE ts_min >= ? GROUP BY ip "
            "ORDER BY (SUM(up_bytes) + SUM(down_bytes)) DESC", (since_min,)).fetchall()
        return [dict(r) for r in rows]

    def device_minutes(self, ip: str, since_min: int) -> list[dict]:
        rows = self._conn.execute(
            "SELECT ts_min, up_bytes, down_bytes FROM device_minutes "
            "WHERE ip = ? AND ts_min >= ? ORDER BY ts_min", (ip, since_min)).fetchall()
        return [dict(r) for r in rows]

    # --- node health ---
    def upsert_health(self, h: NodeHealth) -> None:
        self._conn.execute(
            """INSERT INTO node_health
               (node_id, last_tcp_ok, last_tcp_ms, last_http_ok, last_http_ms,
                last_real_ok, last_real_ms, egress_ip, egress_ip6, checked_at, fail_count)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
               ON CONFLICT(node_id) DO UPDATE SET
                 last_tcp_ok=excluded.last_tcp_ok, last_tcp_ms=excluded.last_tcp_ms,
                 last_http_ok=excluded.last_http_ok, last_http_ms=excluded.last_http_ms,
                 last_real_ok=excluded.last_real_ok, last_real_ms=excluded.last_real_ms,
                 egress_ip=excluded.egress_ip, egress_ip6=excluded.egress_ip6,
                 checked_at=excluded.checked_at, fail_count=excluded.fail_count""",
            (h.node_id,
             None if h.last_tcp_ok is None else int(h.last_tcp_ok), h.last_tcp_ms,
             None if h.last_http_ok is None else int(h.last_http_ok), h.last_http_ms,
             None if h.last_real_ok is None else int(h.last_real_ok), h.last_real_ms,
             h.egress_ip, h.egress_ip6, h.checked_at, h.fail_count))
        self._conn.commit()

    def update_health_direct(self, node_id: int, *, tcp_ok: bool, tcp_ms: int | None,
                             http_ok: bool, http_ms: int | None,
                             checked_at: str | None) -> None:
        """Atomically update only fields owned by the direct TCP/HTTPS sweep."""
        self._conn.execute(
            """INSERT INTO node_health
               (node_id, last_tcp_ok, last_tcp_ms, last_http_ok, last_http_ms, checked_at)
               VALUES (?, ?, ?, ?, ?, ?)
               ON CONFLICT(node_id) DO UPDATE SET
                 last_tcp_ok=excluded.last_tcp_ok, last_tcp_ms=excluded.last_tcp_ms,
                 last_http_ok=excluded.last_http_ok, last_http_ms=excluded.last_http_ms,
                 checked_at=CASE
                   WHEN excluded.checked_at IS NULL THEN node_health.checked_at
                   WHEN node_health.checked_at IS NULL OR excluded.checked_at >= node_health.checked_at
                   THEN excluded.checked_at ELSE node_health.checked_at END""",
            (node_id, int(tcp_ok), tcp_ms, int(http_ok), http_ms, checked_at),
        )

    def update_health_real(self, node_id: int, *, real_ok: bool, real_ms: int | None,
                           egress_ip: str | None, egress_ip6: str | None,
                           checked_at: str) -> None:
        """Atomically update real-tunnel fields and its consecutive-failure counter."""
        self._conn.execute(
            """INSERT INTO node_health
               (node_id, last_real_ok, last_real_ms, egress_ip, egress_ip6,
                checked_at, fail_count)
               VALUES (?, ?, ?, ?, ?, ?, ?)
               ON CONFLICT(node_id) DO UPDATE SET
                 last_real_ok=CASE
                   WHEN node_health.checked_at IS NULL OR excluded.checked_at >= node_health.checked_at
                   THEN excluded.last_real_ok ELSE node_health.last_real_ok END,
                 last_real_ms=CASE
                   WHEN node_health.checked_at IS NULL OR excluded.checked_at >= node_health.checked_at
                   THEN excluded.last_real_ms ELSE node_health.last_real_ms END,
                 egress_ip=CASE
                   WHEN node_health.checked_at IS NULL OR excluded.checked_at >= node_health.checked_at
                   THEN excluded.egress_ip ELSE node_health.egress_ip END,
                 egress_ip6=CASE
                   WHEN node_health.checked_at IS NULL OR excluded.checked_at >= node_health.checked_at
                   THEN excluded.egress_ip6 ELSE node_health.egress_ip6 END,
                 checked_at=CASE
                   WHEN node_health.checked_at IS NULL OR excluded.checked_at >= node_health.checked_at
                   THEN excluded.checked_at ELSE node_health.checked_at END,
                 fail_count=CASE
                   WHEN node_health.checked_at IS NOT NULL AND excluded.checked_at < node_health.checked_at
                   THEN node_health.fail_count
                   WHEN excluded.last_real_ok = 1 THEN 0
                   ELSE node_health.fail_count + 1 END""",
            (node_id, int(real_ok), real_ms, egress_ip, egress_ip6,
             checked_at, 0 if real_ok else 1),
        )

    def get_health(self, node_id: int) -> NodeHealth | None:
        row = self._conn.execute(
            "SELECT * FROM node_health WHERE node_id = ?", (node_id,)).fetchone()
        return _row_to_health(row) if row else None

    def list_health(self) -> list[NodeHealth]:
        rows = self._conn.execute("SELECT * FROM node_health ORDER BY node_id").fetchall()
        return [_row_to_health(r) for r in rows]

    def record_latency(self, node_id: int, ms: int, cap: int = 20) -> None:
        """Append one latency sample to the node's history ring (NN4). Kept as a separate
        column update so it survives the health upsert; capped at `cap` most-recent samples."""
        # Read-modify-write in one transaction so concurrent samples don't lose updates (audit P1).
        with self._conn:
            row = self._conn.execute(
                "SELECT node_id, lat_history FROM node_health WHERE node_id = ?",
                (node_id,)).fetchone()
            if row is None:
                return
            # Same tolerance as every other JSON column read: a corrupt ring must cost this
            # node its history, not abort the health sweep that is walking every node.
            hist = _safe_json(row, "lat_history", list, list)
            hist.append(int(ms))
            self._conn.execute("UPDATE node_health SET lat_history = ? WHERE node_id = ?",
                               (json.dumps(hist[-cap:]), node_id))
