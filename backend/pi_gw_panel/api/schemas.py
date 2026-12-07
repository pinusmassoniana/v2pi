from typing import ClassVar, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from pi_gw_panel import rw_inbound as rw_mod
from pi_gw_panel.auth.tokens import SCOPES
from pi_gw_panel.models import SS_METHODS, ss_password_issue


# Upper bounds so one request can't ship a multi-MB string (memory/CPU DoS — hashing a huge
# password burns scrypt CPU on unauthenticated /login; huge node fields bloat parse + DB + config).
_MAX_USER = 128
_MAX_PW = 256
_MAX_HOST = 253      # DNS name / SNI / address max
_MAX_FIELD = 512     # generic node string (note, path, alpn, keys)
_MAX_URL = 2048
_MAX_IMPORT = 512 * 1024   # a subscription/import blob
_MAX_BULK_IDS = 500
_MAX_RULES = 256
_MAX_NOISES = 32
_MAX_RW_HOSTS = 32       # keeps the rendered dns.hosts (and the backup blob) bounded
_MAX_RW_CLIENTS = 16     # one per device; far above any real road-warrior fleet


class StrictIn(BaseModel):
    model_config = ConfigDict(extra="forbid")


class NonNullPatch(StrictIn):
    """Optional means omittable, not explicitly nullable, except named FK fields."""

    nullable_fields: ClassVar[frozenset[str]] = frozenset()

    @model_validator(mode="before")
    @classmethod
    def reject_explicit_null(cls, value):
        if isinstance(value, dict):
            bad = [key for key, item in value.items()
                   if item is None and key not in cls.nullable_fields]
            if bad:
                raise ValueError(f"fields may be omitted but not null: {', '.join(sorted(bad))}")
        return value


class LoginIn(StrictIn):
    username: str = Field(max_length=_MAX_USER)
    password: str = Field(max_length=_MAX_PW)


class SetupIn(StrictIn):
    username: str = Field(min_length=1, max_length=_MAX_USER)
    password: str = Field(min_length=8, max_length=_MAX_PW)   # SS1: minimum password length


class TokenCreateIn(StrictIn):
    name: str = Field(min_length=1, max_length=64)
    scope: Literal[SCOPES]      # the scope vocabulary is defined once, in auth.tokens
    expires_at: int | None = Field(default=None, ge=1)


class TokenOut(BaseModel):
    id: int
    name: str
    scope: str
    prefix: str
    created_at: int
    last_used_at: int | None = None
    expires_at: int | None = None


class TokenCreatedOut(TokenOut):
    token: str    # the full secret — returned ONCE at creation, never stored or shown again


class AuditEntryOut(BaseModel):
    ts: int
    actor: str    # "user:<name>" | "token:<prefix>" | "anon" (setup/login)
    method: str
    path: str
    status: int


class PasswordChangeIn(StrictIn):
    current_password: str = Field(max_length=_MAX_PW)
    new_password: str = Field(min_length=8, max_length=_MAX_PW)


def check_credential(node):
    """One protocol → one credential. Raises like any other field rule, so the API and the
    backup document refuse the same things (see BackupNode.required_credential). Takes anything
    carrying the four fields, which is how `PATCH /nodes/{id}` re-checks the patched Node: a
    partial patch cannot be judged field by field — only the node it produces can."""
    if node.protocol == "vless":
        if not node.uuid:
            raise ValueError("a vless node needs a uuid")
    elif not node.password:
        raise ValueError(f"a {node.protocol} node needs a password")
    if node.protocol == "shadowsocks":
        if node.method not in SS_METHODS:
            raise ValueError(f"method must be one of: {', '.join(SS_METHODS)}")
        issue = ss_password_issue(node.method, node.password)
        if issue:
            raise ValueError(issue)
    return node


# min_length mirrors the backup schema (BackupNode). Without it the API could store a node the
# panel's own backup document refuses to carry — and the drift only surfaced as an unrestorable
# backup, long after the empty name was accepted.
class NodeIn(StrictIn):
    name: str = Field(min_length=1, max_length=_MAX_FIELD)
    address: str = Field(min_length=1, max_length=_MAX_HOST)
    port: int = Field(ge=1, le=65535)
    # B4: the credential depends on the protocol — vless carries a uuid, trojan and shadowsocks
    # a password (and shadowsocks a cipher). `credential_matches_protocol` is the one rule, and
    # it mirrors BackupNode's, so nothing storable is unbackupable.
    uuid: str = Field(default="", max_length=_MAX_FIELD)
    protocol: Literal["vless", "trojan", "shadowsocks"] = "vless"
    password: str = Field(default="", max_length=_MAX_FIELD)
    method: str = Field(default="", max_length=64)
    transport: str = Field(default="vision", max_length=64)
    security: str = Field(default="reality", max_length=32)   # reality | tls (normalize() downgrades reality→tls if no key)
    sni: str = Field(default="", max_length=_MAX_HOST)
    public_key: str = Field(default="", max_length=_MAX_FIELD)
    short_id: str = Field(default="", max_length=_MAX_FIELD)
    fingerprint: str = Field(default="chrome", max_length=32)
    path: str = Field(default="", max_length=_MAX_FIELD)              # xhttp path
    host: str = Field(default="", max_length=_MAX_HOST)             # xhttp Host header
    mode: str = Field(default="", max_length=64)               # xhttp mode
    alpn: str = Field(default="", max_length=_MAX_FIELD)             # tls ALPN (comma-separated)
    note: str = Field(default="", max_length=_MAX_FIELD)             # free-text operator note / label

    @model_validator(mode="after")
    def credential_matches_protocol(self):
        return check_credential(self)


class NodeUpdate(NonNullPatch):
    nullable_fields = frozenset({"tuning_profile_id"})
    name: str | None = Field(default=None, min_length=1, max_length=_MAX_FIELD)
    address: str | None = Field(default=None, min_length=1, max_length=_MAX_HOST)
    port: int | None = Field(default=None, ge=1, le=65535)
    uuid: str | None = Field(default=None, max_length=_MAX_FIELD)
    protocol: Literal["vless", "trojan", "shadowsocks"] | None = None
    password: str | None = Field(default=None, max_length=_MAX_FIELD)
    method: str | None = Field(default=None, max_length=64)
    transport: str | None = Field(default=None, max_length=64)
    security: str | None = Field(default=None, max_length=32)
    sni: str | None = Field(default=None, max_length=_MAX_HOST)
    public_key: str | None = Field(default=None, max_length=_MAX_FIELD)
    short_id: str | None = Field(default=None, max_length=_MAX_FIELD)
    fingerprint: str | None = Field(default=None, max_length=32)
    path: str | None = Field(default=None, max_length=_MAX_FIELD)
    host: str | None = Field(default=None, max_length=_MAX_HOST)
    mode: str | None = Field(default=None, max_length=64)
    alpn: str | None = Field(default=None, max_length=_MAX_FIELD)
    note: str | None = Field(default=None, max_length=_MAX_FIELD)
    tuning_profile_id: int | None = None


class NodeOut(BaseModel):
    id: int
    name: str
    address: str
    port: int
    uuid: str
    protocol: str = "vless"
    # The credential itself is never sent back — the panel shows a node it cannot re-read, the
    # same way it never re-sends the Reality private key. `has_password` is what the form needs.
    has_password: bool = False
    method: str = ""
    transport: str
    network: str = "tcp"
    security: str = "reality"
    sni: str = ""
    public_key: str = ""
    short_id: str = ""
    fingerprint: str = "chrome"
    path: str = ""
    host: str = ""
    mode: str = ""
    alpn: str = ""
    note: str = ""
    subscription_id: int | None = None
    stale: bool = False
    tuning_profile_id: int | None = None
    network_id: int | None = None   # a per-network feed's copy for that network; None = any


class NetworkBriefOut(BaseModel):
    id: int
    name: str
    accent: str
    vlan_id: int | None
    state: str              # connected | disconnected
    active_node_id: int | None
    active_since: int | None
    failover_enabled: bool
    xray_running: bool


class StatusOut(BaseModel):
    running: bool
    pid: int | None
    active_node_id: int | None
    xray_state: str = "stopped"   # working | stopped | error (sidebar xray-core box)
    active_since: int | None = None   # epoch the active node was applied (uptime anchor, P3)
    last_failover_at: float | None = None   # epoch of the last auto-failover (NN8)
    prev_active_node_id: int | None = None   # the node a rollback would return to, if any (U2)
    # Whether POST /rollback would actually succeed. NOT implied by prev_active_node_id: the
    # snapshot must also be provably the config the live one replaced, and a revocation
    # deliberately drops that pairing so its effect can never be undone. Advertising only the
    # node id told API consumers a rollback was available that answers {"ok": false}.
    rollback_available: bool = False
    # Whether the RUNNING xray is serving the config that is on disk. "drift" = it is not: the
    # file was rewritten and nothing reloaded it, so a revoked credential can still be admitted.
    # "unknown" is its own answer, never folded into "ok" — nothing started yet (the normal state
    # at boot), or a config that could not be parsed. Anything rendering this must treat only
    # "drift" as a problem, or a healthy boot reads as a broken gateway.
    config_drift: Literal["ok", "drift", "unknown"] = "unknown"
    server_now: float = 0.0   # Pi wall-clock at response time → client clock-skew correction (D4)
    tunnel_online: bool
    active_health_fresh: bool
    failover_ready: bool
    eligible_standby_count: int
    health_enabled: bool
    failover_enabled: bool
    networks: list[NetworkBriefOut] = []   # every client network, whichever one this is about
    failovers_24h: int | None      # null: the count itself failed (logged) — never a made-up 0


class SubscriptionIn(NonNullPatch):
    nullable_fields = frozenset({"default_profile_id"})
    name: str = Field(min_length=1, max_length=_MAX_FIELD)   # BackupSubscription requires both
    url: str = Field(min_length=1, max_length=_MAX_URL)
    interval_sec: int = 0
    injection: dict | None = Field(default=None, max_length=64)
    enabled: bool = True
    default_profile_id: int | None = None


class SubNetworkIn(StrictIn):
    network_id: int
    enabled: bool = True
    injection: dict | None = Field(default=None, max_length=64)   # None = the subscription's
    fetch_via: Literal["own", "direct"] = "own"


class SubNetworkOut(BaseModel):
    network_id: int
    enabled: bool
    injection: dict | None
    fetch_via: str
    node_count: int
    last_error: str


class SubscriptionPatch(NonNullPatch):
    nullable_fields = frozenset({"default_profile_id"})
    per_network: bool | None = None
    networks: list[SubNetworkIn] | None = None
    name: str | None = Field(default=None, min_length=1, max_length=_MAX_FIELD)
    url: str | None = Field(default=None, min_length=1, max_length=_MAX_URL)
    interval_sec: int | None = None
    injection: dict | None = Field(default=None, max_length=64)
    enabled: bool | None = None
    default_profile_id: int | None = None


class SubscriptionOut(BaseModel):
    id: int
    name: str
    url: str
    injection: dict
    interval_sec: int
    enabled: bool
    default_profile_id: int | None
    last_fetched: str | None
    last_status: str | None
    last_path: str | None
    last_error: str | None
    up_bytes: int | None = None
    down_bytes: int | None = None
    total_bytes: int | None = None
    expire_at: int | None = None
    node_count: int
    # A6: per-protocol count of what the last refresh dropped, e.g. {"trojan": 3}. Keys come
    # from a fixed vocabulary (subs/parsers.SKIP_LABELS), never straight from the feed.
    last_skipped: dict[str, int] = Field(default_factory=dict)
    per_network: bool = False
    networks: list[SubNetworkOut] = Field(default_factory=list)


class SubscriptionRefreshOut(BaseModel):
    id: int
    name: str
    ok: bool
    status: str | None
    error: str | None


class RefreshAllOut(BaseModel):
    attempted: int
    succeeded: int
    failed: int
    results: list[SubscriptionRefreshOut]


class PreviewIn(StrictIn):
    url: str = Field(max_length=_MAX_URL)
    injection: dict | None = None


class PreviewOut(BaseModel):
    method: str
    url: str
    headers: dict
    query: dict


# N1: dry-run fetch+parse (no persist) — what nodes a sub WOULD yield, to catch a bad
# URL/token/format before saving.
class PreviewNodeOut(BaseModel):
    name: str
    address: str
    port: int
    protocol: str = "vless"
    transport: str
    network: str
    security: str


class PreviewNodesOut(BaseModel):
    format: str
    count: int
    returned_count: int = 0
    truncated: bool = False
    nodes: list[PreviewNodeOut]
    skipped: dict[str, int] = Field(default_factory=dict)


# N4: import nodes from pasted subscription text (base64 / clash / json) as manual servers.
class ImportNodesIn(StrictIn):
    text: str = Field(max_length=_MAX_IMPORT)


class ImportNodesOut(BaseModel):
    added: int
    total: int
    format: str
    skipped: dict[str, int] = Field(default_factory=dict)


# N8: reorder manual nodes (Servers tab) — position = list index.
class ReorderIn(StrictIn):
    ids: list[int] = Field(max_length=_MAX_BULK_IDS)


# NN3: bulk-detach nodes from their subscription (→ manual Servers).
class DetachIn(StrictIn):
    ids: list[int] = Field(max_length=_MAX_BULK_IDS)


class NodeValidateIn(NodeIn):
    tuning_profile_id: int | None = None


# NN10: pre-flight config validation for a node (xray -test) before connecting.
class NodeValidateOut(BaseModel):
    ok: bool
    error: str = ""


# B3: one on-demand diagnosis of a node — the phases, not just a verdict.
class DiagnoseOut(BaseModel):
    node_id: int
    verdict: Literal["ok", "slow", "stalls", "down"]
    detail: str                      # what the verdict was read from, in one sentence
    tcp_ms: int | None = None        # TCP connect to the node
    tls_ms: int | None = None        # TLS handshake with the node's own SNI (null: shadowsocks)
    ttfb_ms: int | None = None       # first byte back through the tunnel
    transfer_ms: int = 0
    bytes: int = 0
    requested_bytes: int = 0
    kbps: int | None = None
    url: str = ""
    error: str = ""


# N9: connect to the healthiest node in a scope (a subscription, or manual when null).
class ConnectBestIn(StrictIn):
    subscription_id: int | None = None


# Settings now carry tunneled-fetch + routing default + health/failover knobs. The
# anti-DPI tuning knobs moved to per-node tuning profiles (see ProfileIn/Out).
class SettingsOut(BaseModel):
    tunneled_fetch: bool
    subs_auto_switch: bool        # let a refreshed subscription move the live tunnel by itself
    routing_default_action: str
    health_enabled: bool          # master: off stops both loops below
    health_sweep_enabled: bool    # the all-nodes sweep, on its own
    health_interval: int          # sweep cadence (s)
    health_active_interval: int   # active-node real-check cadence (s)
    health_hysteresis: int
    health_probe_url: str
    failover_enabled: bool
    failover_cooldown: int
    failback_minutes: int
    failover_real_interval: int
    failover_probe_batch: int
    stats_enabled: bool
    stats_api_port: int
    traffic_sample_ms: int
    dns_intercept: bool
    cf_tunnel_keep_ip: bool
    tailnet_failopen: bool
    session_timeout_min: int
    auto_backup_enabled: bool
    update_check_enabled: bool
    traffic_cap_gb: int
    traffic_cap_reset_day: int
    diag_url: str
    diag_bytes: int


class SettingsIn(NonNullPatch):
    tunneled_fetch: bool | None = None
    subs_auto_switch: bool | None = None
    routing_default_action: str | None = None
    health_enabled: bool | None = None
    health_sweep_enabled: bool | None = None
    health_interval: int | None = None
    health_active_interval: int | None = None
    health_hysteresis: int | None = None
    health_probe_url: str | None = Field(default=None, max_length=_MAX_URL)
    failover_enabled: bool | None = None
    failover_cooldown: int | None = None
    failback_minutes: int | None = None
    failover_real_interval: int | None = None
    failover_probe_batch: int | None = None
    stats_enabled: bool | None = None
    stats_api_port: int | None = None
    traffic_sample_ms: int | None = None
    dns_intercept: bool | None = None
    cf_tunnel_keep_ip: bool | None = None
    tailnet_failopen: bool | None = None
    session_timeout_min: int | None = None
    auto_backup_enabled: bool | None = None
    update_check_enabled: bool | None = None
    traffic_cap_gb: int | None = None
    traffic_cap_reset_day: int | None = None
    diag_url: str | None = Field(default=None, max_length=_MAX_URL)
    diag_bytes: int | None = None


# --- A5: where would this destination go? ---
class RouteTestIn(StrictIn):
    destination: str = Field(max_length=_MAX_FIELD)
    network: Literal["tcp", "udp"] = "tcp"
    # A pinned device to ask as, so a `device` rule can be tried without a client to test from.
    source_ip: str = Field(default="", max_length=64)


class RouteTestOut(BaseModel):
    ok: bool
    # The outbound xray picked: direct | proxy | block (or a tag a hand-made config named).
    outbound: str = ""
    host: str = ""
    port: int = 0
    network: str = "tcp"
    source_ip: str = ""
    # Why there is no answer: xray stopped, the stats API off, or a destination we cannot parse.
    error: str = ""


# --- A4: DHCP reservations (pinned devices) ---
class ReservationIn(StrictIn):
    mac: str = Field(max_length=64)
    ip: str = Field(max_length=64)
    name: str = Field(default="", max_length=32)
    # "203.0.113.7:443" TCP destinations that skip the tunnel; domains answered A records only.
    direct: list[str] = Field(default_factory=list, max_length=32)
    a_only: list[str] = Field(default_factory=list, max_length=32)


class ReservationPatch(StrictIn):
    """Each field left out keeps its value."""
    name: str | None = Field(default=None, max_length=32)
    direct: list[str] | None = Field(default=None, max_length=32)
    a_only: list[str] | None = Field(default=None, max_length=32)


class ReservationOut(BaseModel):
    id: int
    mac: str
    ip: str
    name: str
    created_at: int
    direct: list[str] = []
    a_only: list[str] = []
    # B1: bytes this device moved in the window the list was asked for (0 without samples).
    up_bytes: int = 0
    down_bytes: int = 0
    # Whether the segment's lease file currently shows it — a pinned device that is switched off
    # is still pinned, and the UI says which it is.
    online: bool = False


class ReservationsOut(BaseModel):
    reservations: list[ReservationOut]
    window_sec: int
    max_reservations: int


# --- A3: geo data files ---
class GeoFileOut(BaseModel):
    dataset: str
    file: str
    source: str
    present: bool
    bytes: int
    updated_at: int | None = None
    has_previous: bool = False


class GeoOut(BaseModel):
    files: list[GeoFileOut]
    asset_dir: str
    disk_free_bytes: int = 0


class GeoUpdateIn(StrictIn):
    dataset: Literal["stock", "ru"]


class GeoUpdateOut(BaseModel):
    ok: bool
    dataset: str
    files: list[str] = Field(default_factory=list)
    reloaded: bool = False
    error: str = ""
    geo: GeoOut


class DiagnosticsOut(BaseModel):
    app_version: str
    xray_version: str
    # B2: the newest published releases as of the last check, and when that was. Empty strings
    # until a check succeeds; `update_error` names what failed (an offline box is normal).
    latest_app_version: str = ""
    latest_xray_version: str = ""
    # Compared on the gateway, where both the running versions and the version scheme live, so
    # the panel and the bundle can never disagree about what "newer" means.
    app_update_available: bool = False
    xray_update_available: bool = False
    update_checked_at: int | None = None
    update_error: str = ""
    update_check_enabled: bool = True
    uptime_sec: int
    db_path: str
    db_bytes: int
    disk_free_bytes: int
    disk_total_bytes: int
    stats_last_ok_at: float | None = None
    stats_error: str = ""
    stats_fail_count: int = 0


# --- Wave 2: tuning profiles ---
class NoiseSpec(StrictIn):
    type: Literal["rand", "str", "base64", "hex"] = "rand"
    packet: str = Field(default="50-150", max_length=256)
    delay: str = Field(default="10-16", max_length=64)


class ProfileIn(StrictIn):
    name: str = Field(min_length=1, max_length=_MAX_FIELD)   # BackupProfile requires a name
    fingerprint: str = Field(default="chrome", max_length=32)
    frag_enabled: bool = False
    frag_packets: str = Field(default="tlshello", max_length=64)
    frag_length: str = Field(default="100-200", max_length=64)
    frag_interval: str = Field(default="10-20", max_length=64)
    mux_enabled: bool = False
    doh_enabled: bool = True
    doh_url: str = Field(default="", max_length=_MAX_URL)
    quic: Literal["allow", "drop", "proxy"] = "allow"
    noise_enabled: bool = False
    noises: list[NoiseSpec] = Field(default_factory=list, max_length=_MAX_NOISES)
    xhttp_padding: str = Field(default="", max_length=64)
    xmux_max_concurrency: str = Field(default="", max_length=64)
    xmux_max_connections: str = Field(default="", max_length=64)
    mux_concurrency: str = Field(default="", max_length=64)
    xudp_proxy_udp443: str = Field(default="", max_length=32)
    alpn: str = Field(default="", max_length=128)
    tls_min: str = Field(default="", max_length=16)
    tls_max: str = Field(default="", max_length=16)


class ProfileUpdate(NonNullPatch):
    name: str | None = Field(default=None, min_length=1, max_length=_MAX_FIELD)
    fingerprint: str | None = Field(default=None, max_length=32)
    frag_enabled: bool | None = None
    frag_packets: str | None = Field(default=None, max_length=64)
    frag_length: str | None = Field(default=None, max_length=64)
    frag_interval: str | None = Field(default=None, max_length=64)
    mux_enabled: bool | None = None
    doh_enabled: bool | None = None
    doh_url: str | None = Field(default=None, max_length=_MAX_URL)
    quic: Literal["allow", "drop", "proxy"] | None = None
    noise_enabled: bool | None = None
    noises: list[NoiseSpec] | None = Field(default=None, max_length=_MAX_NOISES)
    xhttp_padding: str | None = Field(default=None, max_length=64)
    xmux_max_concurrency: str | None = Field(default=None, max_length=64)
    xmux_max_connections: str | None = Field(default=None, max_length=64)
    mux_concurrency: str | None = Field(default=None, max_length=64)
    xudp_proxy_udp443: str | None = Field(default=None, max_length=32)
    alpn: str | None = Field(default=None, max_length=128)
    tls_min: str | None = Field(default=None, max_length=16)
    tls_max: str | None = Field(default=None, max_length=16)


class ProfileOut(BaseModel):
    id: int
    name: str
    fingerprint: str
    frag_enabled: bool
    frag_packets: str
    frag_length: str
    frag_interval: str
    mux_enabled: bool
    doh_enabled: bool
    doh_url: str
    quic: str
    noise_enabled: bool = False
    noises: list[NoiseSpec] = []
    xhttp_padding: str = ""
    xmux_max_concurrency: str = ""
    xmux_max_connections: str = ""
    mux_concurrency: str = ""
    xudp_proxy_udp443: str = ""
    alpn: str = ""
    tls_min: str = ""
    tls_max: str = ""
    is_default: bool = False
    is_active: bool = False        # this profile governs the live tunnel right now
    node_count: int = 0           # how many nodes use this profile explicitly


class ProfileValidateOut(BaseModel):
    ok: bool
    error: str = ""


class ProfilePresetInfo(BaseModel):
    name: str
    title: str
    fields: dict


class DefaultProfileIn(StrictIn):
    id: int


# --- Wave 2: routing ---
class RoutingRuleIn(StrictIn):
    type: Literal["geoip", "geosite", "domain", "ip", "port", "device"]
    value: str = Field(max_length=_MAX_FIELD)
    action: Literal["direct", "proxy", "block"]
    enabled: bool = True
    label: str = Field(default="", max_length=_MAX_FIELD)
    # A3: which geo data a geoip/geosite rule reads. "" is the stock files (geoip:ru), "ru" the
    # runetfreedom ones (ext:geosite_ru.dat:ru-blocked). Refused on the other rule types.
    dataset: Literal["", "ru"] = ""


class RoutingRuleOut(BaseModel):
    id: int
    position: int
    type: str
    value: str
    action: str
    enabled: bool = True
    label: str = ""
    dataset: str = ""


class RoutingIn(StrictIn):
    rules: list[RoutingRuleIn] = Field(max_length=_MAX_RULES)
    default_action: Literal["direct", "proxy", "block"] = "proxy"
    domain_strategy: Literal["AsIs", "IPIfNonMatch", "IPOnDemand"] = "IPIfNonMatch"


class RoutingOut(BaseModel):
    rules: list[RoutingRuleOut]
    default_action: str
    domain_strategy: str = "IPIfNonMatch"


class RoutingValidateOut(BaseModel):
    ok: bool
    error: str = ""


class PresetInfo(BaseModel):
    name: str
    title: str
    # A3: the geo dataset the preset's rules need installed ("" = the stock files, always there),
    # and the default action it stages, when it changes it.
    dataset: str = ""
    default_action: str | None = None


# --- Wave 2: per-node health snapshot ---
class NodeHealthOut(BaseModel):
    node_id: int
    last_tcp_ok: bool | None = None
    last_tcp_ms: int | None = None
    last_http_ok: bool | None = None
    last_http_ms: int | None = None
    last_real_ok: bool | None = None
    last_real_ms: int | None = None
    egress_ip: str | None = None
    egress_ip6: str | None = None
    egress_cc: str | None = None      # ISO-2 country of the egress (v4) — flag in the UI
    egress_cc6: str | None = None     # and v6
    checked_at: str | None = None
    fail_count: int = 0
    lat_history: list[int] = []


# --- Wave 3b: editable Pi network config + kill-switch + live status ---
class NetworkSegmentOut(BaseModel):
    iface: str
    ip: str
    ip6: str = ""           # segment IPv6 /64 (static CIDR / 'auto' for DHCPv6-PD / blank = auto-ULA)
    dhcp_start: str
    dhcp_end: str
    dhcp_lease: str
    client_dns: str
    client_dns6: str = "2606:4700:4700::1111"   # v6 DNS handed to clients via RA


class NetworkTunnelOut(BaseModel):
    real_ok: bool | None = None
    latency_ms: int | None = None
    egress_ip: str | None = None
    checked_at: str | None = None


class DhcpClientOut(BaseModel):
    ip: str
    mac: str
    hostname: str = ""
    expiry: int = 0


class NetworkStatusOut(BaseModel):
    segment_up: bool | None = None
    uplink: bool | None = None          # C1: Pi WAN/Home-leg reachability (None = unknown/dev)
    uplink6: bool | None = None         # G: IPv6 uplink reachability (only when v6 enabled)
    dhcp_clients: int = 0
    clients: list[DhcpClientOut] = []
    tunnel: NetworkTunnelOut
    wan_blocked: bool | None = None     # confirmed guard state; None = not yet verified / failed
    enforcement_status: Literal["ok", "unknown", "error"] = "unknown"
    enforcement_error: str = ""
    # Last apply's non-fatal warning: it SUCCEEDED, except for a secondary part (LAN access).
    # Empty on a clean or failed apply. Anything rendering this must keep it distinct from
    # enforcement_error — a partially-applied network is not a broken one, and presenting it
    # as a failure would make operators roll back a working tunnel.
    enforcement_warning: str = ""
    ipv6_prefix: str | None = None      # DHCPv6-PD 'auto': the host-delegated segment v6 prefix
    foreign_ra: bool | None = None      # Phase C: another router advertising v6 on the segment (leak)
    ipv6_prefix_source: str | None = None   # "static" | "ula" | "pd" — where the segment /64 came from


class RouterRecOut(BaseModel):
    title: str
    detail: str


class ConnEventOut(BaseModel):
    ts: int
    kind: str
    detail: str = ""


# --- A9: the event history and the downtime it adds up to ---
class IncidentOut(BaseModel):
    started: int
    ended: int
    seconds: int
    kind: str
    detail: str = ""
    ongoing: bool = False


class EventsOut(BaseModel):
    events: list[ConnEventOut]
    incidents: list[IncidentOut]
    window_sec: int
    downtime_sec: int
    server_now: int


class NetworkOut(BaseModel):
    segment: NetworkSegmentOut
    kill_switch_enabled: bool
    lan_access_enabled: bool = True     # segment → home-LAN reachability (default on)
    ipv6_enabled: bool = False          # opt-in IPv6 tunnel
    status: NetworkStatusOut
    recommendations: list[RouterRecOut]
    events: list[ConnEventOut] = []     # N2: recent connection events (newest last)


# Partial, like SettingsIn: any provided editable field is set; empty strings are
# rejected (min_length=1), and unknown keys fail via NonNullPatch. The system knobs
# (tproxy port / marks / table) are intentionally not editable here.
class NetworkIn(NonNullPatch):
    segment_iface: str | None = Field(default=None, min_length=1, max_length=15)
    segment_ip: str | None = Field(default=None, min_length=1, max_length=15)
    dhcp_start: str | None = Field(default=None, min_length=1, max_length=15)
    dhcp_end: str | None = Field(default=None, min_length=1, max_length=15)
    dhcp_lease: str | None = Field(default=None, min_length=1, max_length=32)
    client_dns: str | None = Field(default=None, min_length=1, max_length=45)
    client_dns6: str | None = Field(default=None, min_length=1, max_length=45)
    # empty allowed (clears the prefix / v6 off); bounded like its siblings — the longest legal
    # value is a full /64 prefix ("ffff:…:ffff/64", 43 chars) or the literal "auto"
    segment_ip6: str | None = Field(default=None, max_length=45)
    kill_switch_enabled: bool | None = None
    lan_access_enabled: bool | None = None
    ipv6_enabled: bool | None = None


# Long-window traffic history seed for the Dashboard graph. Each sample is a compact
# [ts_ms, up_bps, down_bps] triple (proxy outbound); interval_ms is the record cadence.
class TrafficHistoryOut(BaseModel):
    samples: list[list[int]]
    interval_ms: int


# --- A7: what the gateway has actually moved ---
class TrafficDayOut(BaseModel):
    """`day` is the gateway's local day as a unix-day number; the UI renders the date from it."""
    day: int
    up_bytes: int
    down_bytes: int


class TrafficUsageOut(BaseModel):
    days: list[TrafficDayOut]
    today: int
    week: int
    month: int
    last_month: int
    # The month's cap, when one is set, and the day of the month it resets on.
    cap_bytes: int = 0
    cap_reset_day: int = 1
    # The gateway's UTC offset in seconds, so the UI can label days without guessing.
    tz_offset_sec: int = 0
    server_now: int = 0
    retention_days: int = 90


# --- A8: the backup documents the gateway already holds ---
class BackupFileOut(BaseModel):
    """One file in `data_dir/backups`. `kind` is "auto" (the daily job) or "pre-restore" (the copy
    a restore took of what it was about to replace); `created_at` comes from the name, which is
    what both writers stamp it with."""
    name: str
    bytes: int
    created_at: int
    kind: Literal["auto", "pre-restore"]


class ReadinessChecksOut(BaseModel):
    provisioning: bool
    segment_addresses: bool
    dnsmasq: bool
    enforcement: bool
    active_node: bool
    xray: bool
    # False for a PROVEN divergence between the config the live process loaded and the one on
    # disk, and also whenever xray is RUNNING but the comparison cannot be made at all — a
    # running process serving something nobody verified must not read as ready.
    # Unknown passes only while nothing is running (before the first start, or after an
    # unparseable load): readiness must not fail a healthy boot or roll back a good migration.
    # `details["xray_config"]` names the two digests on a divergence, or says what could not be
    # verified when it is running and unknown.
    xray_config: bool
    tunnel: bool


class ReadinessOut(BaseModel):
    status: Literal["ready", "not_ready"]
    checks: ReadinessChecksOut
    # Additive companion to `checks`, keyed by the SAME check names: a one-line reason for a
    # failed check that computed one (e.g. which segment addresses drifted), which readiness
    # used to compute and then discard to the log. Absent key = no detail; the booleans above
    # remain the contract external consumers (the host migration script) commit on.
    details: dict[str, str] = {}


# --- road-warrior inbound (reach the gateway from outside) ---
class RwClientOut(BaseModel):
    id: str
    email: str
    enabled: bool = True


class RwOut(BaseModel):
    enabled: bool
    port: int
    # Non-empty when the stored state is malformed (hand-edited DB / foreign backup). The screen
    # stays reachable and shows what is wrong instead of 500ing and locking the operator out.
    state_error: str = ""
    dest: str
    server_names: str
    short_ids: str
    public_key: str
    endpoint: str
    # The Reality private key is NEVER serialized — only whether one is set. Anything that
    # leaks it hands out the ability to impersonate the gateway's inbound.
    has_private_key: bool
    hosts: dict[str, str]
    routed_nets: list[str]      # effective list (derived from the net plan unless overridden)
    routed_nets_override: str   # the raw csv override, "" when deriving
    clients: list[RwClientOut]
    # Whether remote access is being SERVED right now: xray is up and the config it loaded
    # carries the `rw-in` inbound. Deliberately not "there is an active node" — disconnect
    # clears the active node and leaves xray running on that same config, so the inbound can
    # be live with no active node (and a revocation rebuild leaves it live for everyone who
    # was not revoked). It does NOT mean the settings in this response are the ones in the
    # running config; a save with no active node is stored and applied on the next connect.
    live: bool
    # How a REVOCATION (client suspended/deleted, feature switched off, key rotated) reached the
    # running xray. "" for anything that isn't a revocation; otherwise one of:
    #   "reapplied" — the active node was rebuilt and reloaded.
    #   "rebuilt"   — no active node: the config was rebuilt from the previous one and reloaded.
    #   "cleaned"   — xray is affirmatively DOWN, and the stored config it would come up on was
    #                 rewritten to drop the credential. A completed, durable revocation: nothing
    #                 is being served now and nothing will be on the next start.
    #   "stopped"   — no clean config could be produced or made live, so the fail-safe stop ran
    #                 and xray is CONFIRMED down. Nothing is being served.
    #   "stop-failed" — the same fail-safe stop ran and could not be confirmed: xray survived
    #                 SIGKILL, or the stop raised. THE REVOKED CREDENTIAL MAY STILL BE LIVE —
    #                 the process is still up on the config it loaded, and stop_net only governs
    #                 forwarded client-to-WAN traffic, not connections to the gateway's own
    #                 inbound. Clients of this field must present it as a security warning, not
    #                 as a status line. The reconciliation stays pending and is retried until
    #                 xray is confirmed stopped or rebuilt.
    #   "not-live"  — the config provably carried no remote-access inbound, so there was nothing
    #                 to cut and nothing was written.
    # "cleaned" and "not-live" are deliberately separate: they differ in whether the stored
    # config was rewritten, which is the difference between "the credential cannot come back on
    # the next start" and "there was never anything there". "stopped" and "stop-failed" are
    # separate for the sharper version of the same reason: one says the access is gone, the
    # other says we could not make it go. Never empty on a revocation: a revocation that could
    # not be applied must say so, not look like a success.
    revocation: str = ""
    # True while a committed narrowing (a save that took access away, a suspend or a delete) has
    # not been PROVEN to reach the running xray: the durable reconcile marker, read as it stands.
    # It survives reloads and restarts and clears only on proof (a reconciled revocation, a full
    # apply, the boot or liveness recovery). Clients must show it as a security warning — the
    # revoked credential may still be accepted until it clears.
    revocation_pending: bool


class RwIn(StrictIn):
    enabled: bool = False
    port: int = Field(default=443, ge=1, le=65535)
    dest: str = Field(default="", max_length=_MAX_HOST)
    server_names: str = Field(default="", max_length=_MAX_FIELD)
    short_ids: str = Field(default="", max_length=_MAX_FIELD)
    public_key: str = Field(default="", max_length=_MAX_FIELD)
    endpoint: str = Field(default="", max_length=_MAX_HOST)
    # write-only; "" means "keep whatever is stored" so a round-trip through the UI (which
    # never receives the key) can't blank it out.
    private_key: str = Field(default="", max_length=_MAX_FIELD)
    # Bounded like every other input here (see the note at the top of this file). The COUNT
    # ceiling alone is not enough to keep `rw_hosts` under the 2048-char per-setting limit a
    # backup enforces — the name length is capped in rw_inbound.validate_hosts, which is what
    # actually makes the write ceiling fit under the backup ceiling.
    hosts: dict[str, str] = Field(default_factory=dict, max_length=_MAX_RW_HOSTS)
    routed_nets: str = Field(default="", max_length=_MAX_FIELD)

    # Shape checks at the boundary, so a malformed value is never persisted. Without them a
    # `dest` of "this is not host:port" or a non-x25519 private key was COMMITTED (the apply
    # that would have caught it is skipped when no node is active) and then made `xray -test`
    # fail on every subsequent apply — the tunnel could not come up at all. "" always means
    # "not set / keep the default" and is checked again where it is used.
    @field_validator("dest")
    @classmethod
    def _check_dest(cls, v: str) -> str:
        return rw_mod.validate_dest(v) if v.strip() else v

    @field_validator("server_names")
    @classmethod
    def _check_server_names(cls, v: str) -> str:
        names = rw_mod.parse_csv(v)
        if names:
            rw_mod.validate_server_names(names)
        return v

    @field_validator("endpoint")
    @classmethod
    def _check_endpoint(cls, v: str) -> str:
        return rw_mod.validate_endpoint(v) if v.strip() else v

    @field_validator("public_key")
    @classmethod
    def _check_public_key(cls, v: str) -> str:
        return rw_mod.validate_key(v, "the Reality public key") if v.strip() else v

    @field_validator("private_key")
    @classmethod
    def _check_private_key(cls, v: str) -> str:
        return rw_mod.validate_key(v, "the Reality private key") if v.strip() else v


class RwClientIn(StrictIn):
    email: str = Field(max_length=64)


class RwClientPatch(StrictIn):
    enabled: bool


class RwShortIdOut(BaseModel):
    short_id: str


class RwLinkOut(BaseModel):
    link: str


class RwConfigOut(BaseModel):
    filename: str
    config: str


class FailoverOrderIn(StrictIn):
    order: list[int] = Field(max_length=200)


class FailoverNodeOut(BaseModel):
    id: int
    rank: int                       # 1 = highest priority
    name: str
    subscription_id: int | None
    source: str                     # subscription name, or "manual"
    active: bool                    # the tunnel is on this node right now
    status: Literal["up", "down", "stale", "unchecked"]
    available: bool                 # failover may switch to it (up, no failures, fresh)
    real_ms: int | None
    fail_count: int
    checked_at: str | None
    healthy_since: float | None     # epoch seconds the current unbroken healthy run began


class FailoverOut(BaseModel):
    order: list[int]
    # node id → epoch seconds its current unbroken run of successful real checks began
    ok_since: dict[int, float]
    active_node_id: int | None = None
    active_on_list: bool = False
    nodes: list[FailoverNodeOut] = []


# --- client networks ---
_ACCENT = r"^[a-z0-9]{1,8}$"


class ClientNetworkIn(StrictIn):
    name: str = Field(min_length=1, max_length=32)
    accent: str = Field(default="g2", pattern=_ACCENT)
    vlan_id: int = Field(ge=2, le=4094)
    segment_ip: str
    dhcp_start: str | None = None
    dhcp_end: str | None = None
    gateway_access: bool = False
    copy_from: int | None = None


class ClientNetworkPatch(NonNullPatch):
    name: str | None = Field(default=None, min_length=1, max_length=32)
    accent: str | None = Field(default=None, pattern=_ACCENT)
    gateway_access: bool | None = None
    segment_ip: str | None = None
    dhcp_start: str | None = None
    dhcp_end: str | None = None


class ClientNetworkOut(BaseModel):
    id: int
    name: str
    accent: str
    vlan_id: int | None
    iface: str
    gateway_access: bool
    enabled: bool
    segment_ip: str
    dhcp_start: str
    dhcp_end: str
    state: str
    active_node_id: int | None
    warning: str = ""


class AccessIO(StrictIn):
    rows: list[tuple[int, str]]
    gateway: dict[int, bool] = Field(default_factory=dict)
