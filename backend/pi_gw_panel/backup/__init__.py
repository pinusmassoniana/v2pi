"""Strict, versioned backup/restore for configuration-defining state.

Validation and reference checks finish before the writer opens a destructive transaction.
Authentication, API tokens, live selection, health, accounting, and host-observation keys are
never accepted from a backup.
"""

import ipaddress
import json
import os
import re
import tempfile
import time
import uuid
from typing import Any, Literal

from pydantic import (BaseModel, ConfigDict, Field, ValidationError, ValidationInfo,
                      model_validator)

from pi_gw_panel import rw_inbound as rw
from pi_gw_panel.config import (NET_CROSS_FIELD_KEYS, NETWORK_KEYS, SETTINGS_DEFAULTS, Settings,
                                check_change_safe, validate_net_settings,
                                validate_setting_values)
from pi_gw_panel.db import _secure_path
from pi_gw_panel.models import (SS_METHODS, Node, RoutingRule, Subscription,
                                TuningProfile, ss_password_issue)
from pi_gw_panel.net_control.render import parse_a_only, parse_direct, reservation_value_issue
from pi_gw_panel.nodes.store import _NODE_COLS, _node_values, _PROFILE_COLS, _profile_values

BACKUP_SCHEMA = 4
MAX_NODES = 5000
MAX_SUBSCRIPTIONS = 256
MAX_PROFILES = 256
MAX_RULES = 256
MAX_RESERVATIONS = 64
# Pre-restore snapshots are a safety net taken on every restore, not a bounded daily job, so
# without a retention cap a burst of restores can grow this directory without limit.
_PRE_RESTORE_RETAIN = 10

# Complete config intent stored in SQLite. Explicit tuple prevents a hostile restore from
# smuggling auth/session/transient keys simply because runtime code adds a new setting later.
#
# The road-warrior *shape* keys are carried so a restore onto a fresh host brings the inbound
# back instead of silently dropping it. The two keys that ARE the remote-access credentials are
# deliberately ABSENT — see _SETTINGS_NEVER_BACKED_UP below.
_SETTINGS_KEYS = tuple(dict.fromkeys((*SETTINGS_DEFAULTS,
    "segment_iface", "segment_ip", "dhcp_start", "dhcp_end", "dhcp_lease",
    "client_dns", "kill_switch_enabled", "lan_access_enabled", "default_profile_id",
    "ula_prefix6",
    "rw_enabled", "rw_port", "rw_dest", "rw_server_names", "rw_short_ids",
    "rw_public_key", "rw_endpoint", "rw_hosts", "rw_routed_nets")))
_SETTINGS_SET = frozenset(_SETTINGS_KEYS)
# Neither exported nor written by a restore — asserted by a test, not just by omission above.
# Because these keys are not in the DELETE list either, a restore leaves whatever the gateway
# currently holds exactly as it is; the document's copy, if any, is ignored.
#
# `rw_private_key`: a backup document is downloaded into the browser and handed around, and the
# Reality private key is the one secret that lets anything impersonate this gateway's inbound.
# It is re-entered by hand after a restore.
#
# `rw_clients`: the client uuids ARE the credentials the inbound authenticates on, so the same
# argument applies to the document leaving the box — and a second, worse one applies to it coming
# back. Restoring the roster reinstates every client the operator has revoked since the backup
# was taken: a lost phone cut off on Tuesday is live again the moment a Monday backup is
# restored, under the same Reality keypair and short ids, with no trace in the roster that it
# ever went away. Revocation has to be one-way, so the roster is never taken from a document —
# the live one (which already has the revocation applied) simply survives the restore.
_SETTINGS_NEVER_BACKED_UP = frozenset({"rw_private_key", "rw_clients"})

_NODE_DUMP = ("id",) + _NODE_COLS
# A network's settings worth carrying: everything but the host-provisioning ledger and runtime
# state (active node, session counters, failover bookkeeping) that only means something on the
# box that wrote it. Its default action travels in its routing block.
_NET_BACKUP_KEYS = frozenset(
    k for k in NETWORK_KEYS
    if not k.startswith(("managed_", "provision", "pending", "prev_", "active", "session_base",
                         "last_", "data_used", "proxy_abs"))
    and not k.endswith("_journal") and k != "routing_default_action")
_PROFILE_DUMP = ("id",) + _PROFILE_COLS + ("noises",)


class _ExportedState(dict):
    """What `export_state` returns: a RECORD of the state this box already holds.

    A document arriving from outside is a PROPOSAL to change the configuration, and one class of
    change removes the operator's own access to the panel (see `_validate_network_settings`).
    A document this box just exported proposes nothing — it describes what is already running —
    so the cross-field refusal must not be turned on it: the pre-restore snapshot, the daily
    auto-backup and `GET /api/backup` all validate their own export, and refusing those on a
    gateway that is *already* in a colliding state would take away the backup and the restore
    that fix it.

    Only this marker separates the two, and only in-process: the moment a document is serialized
    it is a plain dict again, so anything read back from a file or an HTTP body is treated as the
    proposal it is.
    """


def _live_mgmt() -> Settings | None:
    """The management leg read back from the process environment — a LAST RESORT, or None.

    A backup document never carries the management leg: `mgmt_iface`/`mgmt_ip` are process
    configuration, deliberately absent from `_SETTINGS_KEYS` and not store-overridable, so the
    values a proposed document has to be compared against can only come from the panel itself.

    The authority on that is the `Settings` object the panel is RUNNING under, and every caller
    holding one passes it to `validate_document` instead of reaching here. The environment is not
    a substitute for it: `create_app(settings, state=...)` is a supported entry point and takes a
    `Settings` built any way at all, so `PI_GW_MGMT_IFACE` can name a different interface than the
    one this panel is actually reached on — and a guard comparing a document against the wrong
    management leg waves through exactly the collision it exists to refuse. This exists only for a
    caller that has no running `Settings` at hand at all; better than nothing, worse than the
    real one.

    An environment that no longer parses is *unknown*, not unsafe: None then skips the check that
    needs the management leg, which is `check_change_safe`'s own rule — a panel that cannot see
    its own management path must not answer every document with a refusal, because refusing every
    restore is the same lockout by another route.
    """
    try:
        return Settings.from_env()
    except (ValueError, OSError):
        return None


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class BackupNoise(_Strict):
    type: Literal["rand", "str", "base64", "hex"] = "rand"
    packet: str = Field(default="50-150", max_length=256)
    delay: str = Field(default="10-16", max_length=64)


class BackupProfile(_Strict):
    id: int = Field(gt=0)
    name: str = Field(min_length=1, max_length=512)
    fingerprint: str = Field(default="chrome", max_length=32)
    frag_enabled: bool = False
    frag_packets: str = Field(default="tlshello", max_length=64)
    frag_length: str = Field(default="100-200", max_length=64)
    frag_interval: str = Field(default="10-20", max_length=64)
    mux_enabled: bool = False
    doh_enabled: bool = True
    doh_url: str = Field(default="", max_length=2048)
    quic: Literal["allow", "drop", "proxy"] = "allow"
    noise_enabled: bool = False
    noises: list[BackupNoise] = Field(default_factory=list, max_length=32)
    xhttp_padding: str = Field(default="", max_length=64)
    xmux_max_concurrency: str = Field(default="", max_length=64)
    xmux_max_connections: str = Field(default="", max_length=64)
    mux_concurrency: str = Field(default="", max_length=64)
    xudp_proxy_udp443: str = Field(default="", max_length=32)
    alpn: str = Field(default="", max_length=128)
    tls_min: str = Field(default="", max_length=32)
    tls_max: str = Field(default="", max_length=32)


class BackupSubNetwork(_Strict):
    network_id: int = Field(ge=1, le=16)
    enabled: bool = True
    injection: dict[str, Any] | None = None
    fetch_via: Literal["own", "direct"] = "own"


class BackupSubscription(_Strict):
    id: int = Field(gt=0)
    name: str = Field(min_length=1, max_length=512)
    url: str = Field(min_length=1, max_length=2048)
    injection: dict[str, Any] = Field(default_factory=dict)
    interval_sec: int = Field(default=0, ge=0, le=31_536_000)
    enabled: bool = True
    default_profile_id: int | None = Field(default=None, gt=0)
    per_network: bool = False                                     # schema 4
    networks: list[BackupSubNetwork] = Field(default_factory=list, max_length=16)

    @model_validator(mode="after")
    def bounded_injection(self):
        stack = [(self.injection, 0), *((n.injection, 0) for n in self.networks if n.injection)]
        items = 0
        while stack:
            value, depth = stack.pop()
            if depth > 8:
                raise ValueError("subscription injection nesting is too deep")
            items += 1
            if items > 2048:
                raise ValueError("subscription injection has too many items")
            if isinstance(value, dict):
                for key, child in value.items():
                    if len(str(key)) > 512:
                        raise ValueError("subscription injection key is too long")
                    stack.append((child, depth + 1))
            elif isinstance(value, list):
                stack.extend((child, depth + 1) for child in value)
            elif isinstance(value, str) and len(value) > 8192:
                raise ValueError("subscription injection value is too long")
        if len(json.dumps(self.injection, separators=(",", ":"))) > 65_536:
            raise ValueError("subscription injection is too large")
        return self


class BackupNode(_Strict):
    id: int = Field(gt=0)
    name: str = Field(min_length=1, max_length=512)
    address: str = Field(min_length=1, max_length=253)
    port: int = Field(ge=1, le=65535)
    # B4: a node is no longer necessarily VLESS, so the credential is no longer necessarily a
    # uuid — `required_credential` below asks each protocol for its own. Absent in documents
    # written before v2.4, where every node was VLESS.
    uuid: str = Field(default="", max_length=512)
    protocol: Literal["vless", "trojan", "shadowsocks"] = "vless"
    password: str = Field(default="", max_length=512)
    method: str = Field(default="", max_length=64)
    transport: Literal["vision", "xhttp"] = "vision"
    sni: str = Field(default="", max_length=253)
    public_key: str = Field(default="", max_length=512)
    short_id: str = Field(default="", max_length=512)
    fingerprint: str = Field(default="chrome", max_length=32)
    flow: str = Field(default="xtls-rprx-vision", max_length=64)
    network: str = Field(default="tcp", max_length=32)
    security: str = Field(default="reality", max_length=32)
    path: str = Field(default="", max_length=512)
    host: str = Field(default="", max_length=253)
    mode: str = Field(default="", max_length=64)
    alpn: str = Field(default="", max_length=128)
    note: str = Field(default="", max_length=512)
    subscription_id: int | None = Field(default=None, gt=0)
    stale: bool = False
    tuning_profile_id: int | None = Field(default=None, gt=0)
    position: int = Field(default=0, ge=0, le=MAX_NODES)
    network_id: int | None = Field(default=None, ge=1, le=16)   # schema 4: a per-network copy


    @model_validator(mode="after")
    def required_credential(self):
        """Every protocol's own credential, refused at the document boundary rather than
        discovered as a node that cannot connect. A Shadowsocks cipher this build cannot render
        is refused here for the same reason: xray would not start on it."""
        if self.protocol == "vless":
            if not self.uuid:
                raise ValueError("a vless node needs a uuid")
        elif not self.password:
            raise ValueError(f"a {self.protocol} node needs a password")
        if self.protocol == "shadowsocks":
            if self.method not in SS_METHODS:
                raise ValueError(f"unsupported shadowsocks cipher {self.method!r}")
            issue = ss_password_issue(self.method, self.password)
            if issue:
                raise ValueError(issue)
        return self


class BackupRule(_Strict):
    type: Literal["geoip", "geosite", "domain", "ip", "port", "device"]
    value: str = Field(min_length=1, max_length=512)
    action: Literal["direct", "proxy", "block"]
    enabled: bool = True
    label: str = Field(default="", max_length=512)
    # A3: the geo dataset the rule reads. Carried because a restore that dropped it would turn
    # `ext:geosite_ru.dat:ru-blocked` into `geosite:ru-blocked` — a rule that still validates and
    # routes something completely different. Absent in documents written before v2.1.
    dataset: Literal["", "ru"] = ""


class BackupReservation(_Strict):
    """A4: a pinned device. Carried so a restore onto a fresh box brings the segment's addresses
    back — without them, every `device` routing rule in the same document names an address
    nothing hands out any more."""
    mac: str = Field(min_length=1, max_length=64)
    ip: str = Field(min_length=1, max_length=64)
    name: str = Field(default="", max_length=32)
    direct: list[str] = Field(default_factory=list, max_length=32)
    a_only: list[str] = Field(default_factory=list, max_length=32)

    @model_validator(mode="after")
    def well_shaped(self):
        problem = reservation_value_issue(self.mac, self.ip, self.name)
        if not problem:
            self.direct, problem = parse_direct(self.direct)
        if not problem:
            self.a_only, problem = parse_a_only(self.a_only)
        if problem:
            raise ValueError(f"reservation {self.mac}: {problem}")
        return self


class BackupRouting(_Strict):
    rules: list[BackupRule] = Field(default_factory=list, max_length=MAX_RULES)
    default_action: Literal["direct", "proxy", "block"] = "proxy"


class BackupNetwork(_Strict):
    """Schema 4: one client network. Network 1's settings and routing stay at the top level (as in
    schema 3); its entry carries only the network's own fields."""
    id: int = Field(ge=1, le=16)
    name: str = Field(min_length=1, max_length=32)
    accent: str = Field(default="g2", pattern=r"^[a-z0-9]{1,8}$")
    vlan_id: int | None = Field(default=None, ge=2, le=4094)
    iface: str = Field(default="", max_length=15, pattern=r"^[A-Za-z0-9_.-]*$")
    gateway_access: bool = False
    hwid_salt: str = Field(default="", pattern=r"^[0-9a-f]{0,32}$")
    settings: dict[str, str] = Field(default_factory=dict, max_length=64)
    routing: BackupRouting = Field(default_factory=lambda: BackupRouting())

    @model_validator(mode="after")
    def known_settings(self):
        unknown = set(self.settings) - _NET_BACKUP_KEYS
        if unknown:
            raise ValueError(f"network {self.id}: unsupported setting keys: "
                             f"{', '.join(sorted(unknown))}")
        if any(len(v) > 2048 for v in self.settings.values()):
            raise ValueError(f"network {self.id}: setting value is too long")
        validate_setting_values(self.settings)
        return self


class BackupDocument(_Strict):
    schema_version: Literal[1, 2, 3, 4]
    created_at: int | None = Field(default=None, ge=0)
    nodes: list[BackupNode] = Field(default_factory=list, max_length=MAX_NODES)
    subscriptions: list[BackupSubscription] = Field(
        default_factory=list, max_length=MAX_SUBSCRIPTIONS)
    profiles: list[BackupProfile] = Field(min_length=1, max_length=MAX_PROFILES)
    routing: BackupRouting
    reservations: list[BackupReservation] = Field(default_factory=list, max_length=MAX_RESERVATIONS)
    settings: dict[str, str | int | bool] = Field(default_factory=dict, max_length=64)
    networks: list[BackupNetwork] = Field(default_factory=list, max_length=16)   # schema 4
    access: list[tuple[int, str]] = Field(default_factory=list, max_length=16 * 17)

    @model_validator(mode="before")
    @classmethod
    def normalize_legacy_empty_profiles(cls, value):
        """Schema 1 allowed an empty profile list; restore it with a safe default.

        Schema 2 and 3 deliberately keep the stricter non-empty contract.
        """
        if (isinstance(value, dict) and value.get("schema_version") == 1
                and value.get("profiles") == []):
            value = dict(value)
            value["profiles"] = [{"id": 1, "name": "default"}]
            settings = dict(value.get("settings") or {})
            settings.setdefault("default_profile_id", "1")
            value["settings"] = settings
        return value

    @model_validator(mode="after")
    def validate_references(self, info: ValidationInfo):
        def unique(values, label):
            if len(values) != len(set(values)):
                raise ValueError(f"duplicate {label} id")

        profile_ids = [p.id for p in self.profiles]
        subscription_ids = [s.id for s in self.subscriptions]
        node_ids = [n.id for n in self.nodes]
        unique(profile_ids, "profile")
        unique(subscription_ids, "subscription")
        unique(node_ids, "node")
        profiles, subscriptions = set(profile_ids), set(subscription_ids)
        for sub in self.subscriptions:
            if sub.default_profile_id is not None and sub.default_profile_id not in profiles:
                raise ValueError(f"subscription {sub.id} references missing profile")
        network_ids = {n.id for n in self.networks} | {1}
        if len(self.networks) != len({n.id for n in self.networks}):
            raise ValueError("duplicate network id")
        _check_networks(self, profiles, (info.context or {}).get("live"))
        for src, dst in self.access:
            if dst == str(src):
                raise ValueError(f"access row {src} -> {dst}: a network does not need access to itself")
            if src not in network_ids or (dst != "lan" and (not dst.isdigit()
                                                            or int(dst) not in network_ids)):
                raise ValueError(f"access row {src} -> {dst} names a missing network")
        for sub in self.subscriptions:
            if any(n.network_id not in network_ids for n in sub.networks):
                raise ValueError(f"subscription {sub.id} references a missing network")
        identities = set()
        for node in self.nodes:
            if node.network_id is not None and node.network_id not in network_ids:
                raise ValueError(f"node {node.id} references a missing network")
            if node.subscription_id is not None and node.subscription_id not in subscriptions:
                raise ValueError(f"node {node.id} references missing subscription")
            if node.tuning_profile_id is not None and node.tuning_profile_id not in profiles:
                raise ValueError(f"node {node.id} references missing profile")
            identity = (node.subscription_id, node.address, node.port, node.uuid,
                        node.path, node.sni, node.short_id, node.network_id)
            if identity in identities:
                raise ValueError("duplicate node identity")
            identities.add(identity)
        # Documents written before `rw_clients` became non-restorable carry it, and a recovery is
        # the worst possible moment to refuse a file outright over a key we are going to ignore
        # anyway. Tolerated here, dropped in import_state — never written.
        unknown = set(self.settings) - _SETTINGS_SET - _SETTINGS_NEVER_BACKED_UP
        if unknown:
            raise ValueError(f"unsupported setting keys: {', '.join(sorted(unknown))}")
        if any(len(str(value)) > 2048 for value in self.settings.values()):
            raise ValueError("setting value is too long")
        # Type/range-check the numeric and closed-choice settings with the SAME table the
        # interactive PUT /api/settings uses. Restore used to skip it entirely, so a document
        # carrying health_interval="not-a-number" was accepted and then made GET /api/settings
        # raise for good — an outage only fixable over SSH.
        validate_setting_values(self.settings)
        self._reconcile_default_action()
        default_id = self.settings.get("default_profile_id")
        if default_id not in (None, ""):
            try:
                parsed_default = int(default_id)
            except (TypeError, ValueError) as exc:
                raise ValueError("default_profile_id must be an integer") from exc
            if parsed_default not in profiles:
                raise ValueError("default_profile_id references missing profile")
        # The management leg to check the segment against, or None to skip that one check —
        # `validate_document` decides which (a proposal vs. this box's own export), because only
        # it knows where the document came from.
        _validate_network_settings(self.settings, (info.context or {}).get("live"))
        return self

    def _reconcile_default_action(self) -> None:
        """Make `routing.default_action` the single source of truth for the default action.

        A document carries it twice — as the Literal-typed routing field and as a raw string in
        the settings map — because export writes both. The importer's settings loop runs after
        the routing insert, so the *unchecked* copy silently won: `settings` could put any string
        into the xray config the routing field exists to keep to direct/proxy/block. An omitted
        routing field adopts the settings value (old documents); a genuine disagreement is a
        hand-edited document and is refused rather than resolved by write order.
        """
        raw = self.settings.get("routing_default_action")
        if raw is None:
            return
        raw = str(raw)
        if "default_action" not in self.routing.model_fields_set:
            self.routing.default_action = raw     # already checked by validate_setting_values
        elif raw != self.routing.default_action:
            raise ValueError("settings.routing_default_action conflicts with "
                             "routing.default_action")


def _check_networks(doc: "BackupDocument", profiles: set[int], live: Settings | None) -> None:
    """Networks 2+ get the checks network 1's settings get, plus the ones only a set of networks
    needs: one VLAN and one /24 each, and a segment interface that is the network's own. All of
    it before anything is stopped, so a bad document costs nothing."""
    ifaces = {str(doc.settings.get("segment_iface") or "")} - {""}
    nets = set()
    if doc.settings.get("segment_ip"):
        nets.add(ipaddress.ip_network(f"{doc.settings['segment_ip']}/24", strict=False))
    one = next((n for n in doc.networks if n.id == 1), None)
    vlans = {one.vlan_id} - {None} if one else set()
    ifaces |= {one.iface} - {""} if one else set()
    for net in doc.networks:
        if net.id == 1:
            continue
        where = f"network {net.id}"
        if net.vlan_id in vlans or net.iface in ifaces:
            raise ValueError(f"{where}: VLAN {net.vlan_id} is used twice")
        vlans.add(net.vlan_id)
        ifaces.add(net.iface)
        cfg = net.settings
        if cfg.get("segment_iface") and cfg["segment_iface"] != net.iface:
            raise ValueError(f"{where}: segment_iface {cfg['segment_iface']!r} is not its own "
                             f"interface {net.iface!r}")
        try:
            _validate_network_settings(cfg, live)
        except ValueError as exc:
            raise ValueError(f"{where}: {exc}") from exc
        if cfg.get("segment_ip"):
            subnet = ipaddress.ip_network(f"{cfg['segment_ip']}/24", strict=False)
            if subnet in nets:
                raise ValueError(f"{where}: segment {subnet} is used twice")
            nets.add(subnet)
        if cfg.get("default_profile_id") and int(cfg["default_profile_id"]) not in profiles:
            raise ValueError(f"{where}: default_profile_id references missing profile")


def _validate_network_settings(settings: dict, live: Settings | None = None) -> None:
    """Segment/DHCP/DNS + road-warrior values, checked with the very validators the interactive
    routes use.

    These land in the settings table and from there in the dnsmasq config the panel supervises
    **as root** (`dhcp_lease` and `client_dns6` are interpolated verbatim), and in the client
    artifacts the road-warrior screen generates. A second, laxer copy of the rules is exactly how
    restore came to accept `dhcp_lease="12h\\ndhcp-script=/data/x.sh"` — a config `--test` calls
    valid, which runs an arbitrary script as root on the next lease event — while
    PUT /api/network rejected the very same string.

    `live` is the panel's own `Settings`; given, the document also gets the cross-field refusals
    `PUT /api/network` applies (`check_change_safe`), and None skips them.
    """
    validate_net_settings(settings)
    values = {}
    for key in ("segment_ip", "dhcp_start", "dhcp_end"):
        raw = str(settings.get(key) or "").strip()
        if raw:
            values[key] = ipaddress.IPv4Address(raw)   # shape already proven above
    if len(values) == 3:
        network = ipaddress.ip_network(f"{values['segment_ip']}/24", strict=False)
        if values["dhcp_start"] not in network or values["dhcp_end"] not in network:
            raise ValueError("DHCP range must be inside the segment subnet")
        if int(values["dhcp_start"]) > int(values["dhcp_end"]):
            raise ValueError("DHCP range start must not exceed end")
    # ...and the same field-against-field refusals the interactive route makes, through the SAME
    # function (`config.check_change_safe`), because two copies of a lockout guard drift and this
    # path is the half that got missed the first time: every validator above judges one value on
    # its own, so a document could still move the segment — the kill-switch drop, the tproxy
    # redirect and the segment's DHCP server — onto the interface the panel is reached on. A
    # restore is the worse door for that: the operator is recovering, usually remotely, and a
    # restore that quietly reconfigures the management leg leaves them with no panel and no
    # visible cause.
    #
    # The values compared are the EFFECTIVE ones — what the box would run once the document is
    # in. A key the document omits is not "unchanged": import_state DELETEs the allowlisted
    # settings, and every reader then falls back to the configured default
    # (`NetPlan.from_store`: `store.get_setting(k) or getattr(settings, k)`), which is exactly
    # the `live` attribute of the same name.
    if live is not None:
        problems = check_change_safe(
            {key: (str(settings.get(key) or "").strip() or getattr(live, key, ""))
             for key in NET_CROSS_FIELD_KEYS}, live)
        if problems:
            raise ValueError("; ".join(problems))
    _validate_rw_settings(settings)


def _validate_rw_settings(settings: dict) -> None:
    """Road-warrior settings, through rw_inbound's own validators.

    A backup used to be able to carry ANY string under 2048 chars into `realitySettings`, the
    generated `.conf` and the `vless://` link. `rw_clients` has no check here because it is not
    restorable at all (see _SETTINGS_NEVER_BACKED_UP) — a document's copy never reaches the
    store, so there is nothing here to validate.
    """
    def value(key: str) -> str:
        return str(settings.get(key) or "").strip()

    if value("rw_port"):
        rw.validate_port(value("rw_port"))
    if value("rw_dest"):
        rw.validate_dest(value("rw_dest"))
    if value("rw_server_names"):
        rw.validate_server_names(rw.parse_csv(value("rw_server_names")))
    if value("rw_short_ids"):
        rw.validate_short_ids(rw.parse_csv(value("rw_short_ids")))
    if value("rw_public_key"):
        rw.validate_key(value("rw_public_key"), "the Reality public key")
    if value("rw_endpoint"):
        rw.validate_endpoint(value("rw_endpoint"))
    if value("rw_routed_nets"):
        rw.validate_nets(rw.parse_nets(value("rw_routed_nets")))
    if value("rw_hosts"):
        try:
            hosts = json.loads(value("rw_hosts"))
        except ValueError as exc:
            raise ValueError("rw_hosts must be a JSON object of name → IPv4") from exc
        if not isinstance(hosts, dict):
            raise ValueError("rw_hosts must be a JSON object of name → IPv4")
        rw.validate_hosts(hosts)


def _node_dict(node: Node) -> dict:
    return {column: getattr(node, column) for column in _NODE_DUMP}


def _profile_dict(profile: TuningProfile) -> dict:
    return {column: getattr(profile, column) for column in _PROFILE_DUMP}


def _put_setting(conn, key: str, value: str) -> None:
    """Restore-side write, routed like NodeStore.set_setting for network 1."""
    if key == "lan_access_enabled":
        if value == "1":
            conn.execute("INSERT OR IGNORE INTO network_access(src, dst) VALUES(1, 'lan')")
        else:
            conn.execute("DELETE FROM network_access WHERE src = 1 AND dst = 'lan'")
    if key in NETWORK_KEYS:
        conn.execute("INSERT INTO network_settings(network_id,key,value) VALUES(1,?,?) "
                     "ON CONFLICT(network_id,key) DO UPDATE SET value=excluded.value", (key, value))
    else:
        conn.execute("INSERT INTO settings(key,value) VALUES(?,?) "
                     "ON CONFLICT(key) DO UPDATE SET value=excluded.value", (key, value))


def export_state(store) -> dict:
    """Materialize one coherent SQLite snapshot, then return detached plain data."""
    with store.transaction():
        marks = ",".join("?" for _ in _SETTINGS_KEYS)
        # ponytail: network 1 only until the document schema carries every network.
        setting_rows = store._conn.execute(
            f"SELECT key,value FROM settings WHERE key IN ({marks}) UNION ALL "
            f"SELECT key,value FROM network_settings WHERE network_id=1 AND key IN ({marks})",
            (*_SETTINGS_KEYS, *_SETTINGS_KEYS)).fetchall()
        settings = {row["key"]: row["value"] for row in setting_rows}
        nodes = [_node_dict(node) for node in store.list_nodes()]
        subscriptions = [
            {"id": sub.id, "name": sub.name, "url": sub.url, "injection": sub.injection,
             "interval_sec": sub.interval_sec, "enabled": sub.enabled,
             "default_profile_id": sub.default_profile_id, "per_network": sub.per_network,
             "networks": [{"network_id": n, **cfg}
                          for n, cfg in sorted(store.get_sub_networks(sub.id).items())]}
            for sub in store.list_subscriptions()]
        networks = [_network_dict(store, row) for row in store.list_networks()]
        access = [[r["src"], r["dst"]] for r in store._conn.execute(
            "SELECT src, dst FROM network_access ORDER BY src, dst").fetchall()]
        profiles = [_profile_dict(profile) for profile in store.list_profiles()]
        reservations = [
            {"mac": res.mac, "ip": res.ip, "name": res.name,
             "direct": list(res.direct), "a_only": list(res.a_only)}
            for res in store.list_reservations()]
        rules = [
            {"type": rule.type, "value": rule.value, "action": rule.action,
             "enabled": rule.enabled, "label": rule.label, "dataset": rule.dataset}
            for rule in store.get_routing()]
        default_action = store.get_setting("routing_default_action") or "proxy"
    # `_ExportedState`, not a bare dict: this document records the state that already exists, and
    # the marker is what keeps the "would this change take the panel away?" refusal off it.
    return _ExportedState({
        "schema_version": BACKUP_SCHEMA,
        "nodes": nodes,
        "subscriptions": subscriptions,
        "reservations": reservations,
        "profiles": profiles,
        "routing": {"rules": rules, "default_action": default_action},
        "settings": settings,
        "networks": networks,
        "access": access,
    })


def _network_dict(store, row: dict) -> dict:
    out = {k: row[k] for k in ("id", "name", "accent", "vlan_id", "iface", "hwid_salt")}
    out["gateway_access"] = bool(row["gateway_access"])
    if row["id"] != 1:          # network 1's live at the top level
        scoped = store.scoped(row["id"])
        rows = store._conn.execute(
            "SELECT key, value FROM network_settings WHERE network_id = ?", (row["id"],)).fetchall()
        out["settings"] = {r["key"]: r["value"] for r in rows if r["key"] in _NET_BACKUP_KEYS}
        out["routing"] = {
            "rules": [{"type": r.type, "value": r.value, "action": r.action, "enabled": r.enabled,
                       "label": r.label, "dataset": r.dataset} for r in scoped.get_routing()],
            "default_action": scoped.get_setting("routing_default_action") or "proxy"}
    return out


def backups_dir(settings) -> str:
    """`data_dir/backups`, created 0700 — the files inside carry subscription URLs."""
    path = os.path.join(settings.data_dir, "backups")
    # mode= on the create, not only the chmod after it: between the two the directory stood
    # open at whatever the process umask allowed, and the first backup can land in that window.
    os.makedirs(path, mode=0o700, exist_ok=True)
    _secure_path(path, 0o700, kind="backups directory")    # a failure is logged, not dropped
    return path


# The only two names this package ever writes: `backup-<ts>.json` (scheduler.py) and
# `pre-restore-<ts>-<uuid4 hex>.json` (_reserve_snapshot_path). A name that does not match is not
# ours, and the download route resolves a name through this or not at all — it is the whole of the
# path-traversal surface that serving these files back adds.
_DOCUMENT_RE = re.compile(r"^(?:backup-(?P<auto>\d{1,12})|pre-restore-(?P<pre>\d{1,12})-[0-9a-f]{32})\.json$")


def document_kind(name: str) -> tuple[str, int] | None:
    """`("auto" | "pre-restore", created_at)` for a name this package wrote, else None."""
    found = _DOCUMENT_RE.match(name)
    if found is None:
        return None
    auto = found.group("auto")
    return ("auto", int(auto)) if auto is not None else ("pre-restore", int(found.group("pre")))


def list_documents(settings) -> list[dict]:
    """Every backup document held on the box, newest first.

    Zero-byte entries are left out: `_reserve_snapshot_path` claims a name before the content is
    written, so an interrupted snapshot can be sitting there — offering it for download or undo
    would hand back a file that restore refuses.
    """
    directory = backups_dir(settings)
    rows = []
    for name in sorted(os.listdir(directory)):
        parsed = document_kind(name)
        if parsed is None:
            continue
        try:
            stat = os.stat(os.path.join(directory, name))
        except OSError:                          # pruned between listdir and stat
            continue
        if stat.st_size <= 0:
            continue
        rows.append({"name": name, "bytes": stat.st_size, "created_at": parsed[1],
                     "kind": parsed[0], "_mtime": stat.st_mtime})
    # The stamp in the name is only second-precision, and two restores inside one second are
    # exactly what `_reserve_snapshot_path`'s uuid exists for — so mtime, not the name, decides
    # which of two same-second snapshots is the newer. An undo reading the wrong one of a pair
    # would silently put back the state before last, not the one just replaced.
    rows.sort(key=lambda row: (-row["created_at"], -row["_mtime"], row["name"]))
    return [{key: value for key, value in row.items() if key != "_mtime"} for row in rows]


def read_document(settings, name: str) -> dict:
    """One stored document by name. `KeyError` for a name this package did not write — the path is
    composed from the directory and a name that matched `_DOCUMENT_RE`, never from caller input."""
    if document_kind(name) is None:
        raise KeyError(name)
    with open(os.path.join(backups_dir(settings), name), encoding="utf-8") as handle:
        doc = json.load(handle)
    if not isinstance(doc, dict):
        raise ValueError("not a backup document")
    return doc


def write_document(doc: dict, path: str) -> str:
    """Write one backup document atomically at 0600, fsyncing the file and its directory.

    A crash or a full disk mid-write must not leave a truncated file behind: the pruner would
    keep it (it is the newest) while deleting the older good generations.
    """
    directory = os.path.dirname(path) or "."
    fd, tmp = tempfile.mkstemp(prefix=".backup-", suffix=".tmp", dir=directory)
    try:
        os.fchmod(fd, 0o600)
        with os.fdopen(fd, "w") as handle:
            json.dump(doc, handle)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp, path)
        tmp = ""
        dir_fd = os.open(directory, os.O_RDONLY)   # persist the rename itself
        try:
            os.fsync(dir_fd)
        finally:
            os.close(dir_fd)
    finally:
        if tmp:
            try:
                os.unlink(tmp)
            except FileNotFoundError:
                pass
    return path


def _reserve_snapshot_path(directory: str, now: int) -> str:
    """Claim a filename for a pre-restore snapshot that cannot collide with a concurrent one
    (audit FIX-E-4): a second-precision timestamp alone let two restores inside the same second
    resolve to the identical path, and `write_document`'s `os.replace` would then silently
    overwrite the first recovery copy with the second. O_CREAT|O_EXCL makes the claim itself
    atomic; the UUID suffix makes a genuine collision practically impossible in the first place.
    """
    for _ in range(8):
        candidate = os.path.join(directory, f"pre-restore-{now}-{uuid.uuid4().hex}.json")
        try:
            fd = os.open(candidate, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
        except FileExistsError:
            continue
        os.close(fd)
        return candidate
    raise OSError("could not allocate a unique pre-restore snapshot filename")


def _prune_pre_restore_snapshots(directory: str, keep: int = _PRE_RESTORE_RETAIN) -> None:
    """Keep only the `keep` most recent pre-restore snapshots; best-effort — a failure here must
    not undo the snapshot write that just succeeded."""
    try:
        names = [f for f in os.listdir(directory) if f.startswith("pre-restore-") and f.endswith(".json")]
    except OSError:
        return
    if len(names) <= keep:
        return
    try:
        paths = sorted((os.path.join(directory, f) for f in names), key=os.path.getmtime)
    except OSError:
        return
    for stale in paths[:-keep]:
        try:
            os.unlink(stale)
        except OSError:
            pass


def write_pre_restore_snapshot(state, now: int | None = None) -> str:
    """Dump the state a restore is about to destroy, and return the path.

    Restore is a whole-state replace with no undo, and daily auto-backup is off by default — so
    without this the only copy of the configuration being overwritten is whatever the operator
    happened to export by hand. Validated like any other backup, so the snapshot is known to be
    restorable at the moment it is taken rather than at the moment it is needed.
    """
    now = int(time.time()) if now is None else now
    doc = export_state(state.store)
    doc["created_at"] = now
    validate_document(doc)
    directory = backups_dir(state.settings)
    path = _reserve_snapshot_path(directory, now)
    try:
        write_document(doc, path)
    except Exception:
        # `_reserve_snapshot_path` claims `path` itself as an empty 0-byte placeholder so two
        # concurrent restores can never collide on one filename; `write_document`'s `os.replace`
        # normally fills it in. If serialization/fsync on the temp file fails *before* that
        # replace, the reservation is still the empty file it started as — left behind, it counts
        # toward the pruner's retention cap by mtime like any other snapshot and can displace an
        # older *valid* one (audit FIX-J-4). Only remove it while still empty: once `os.replace`
        # has landed the real content, a later failure (e.g. the directory fsync) must not delete
        # a snapshot that already holds good data.
        try:
            if os.path.getsize(path) == 0:
                os.unlink(path)
        except OSError:
            pass
        raise
    _prune_pre_restore_snapshots(directory)
    return path


def validate_document(doc: dict | BackupDocument, live: Settings | None = None) -> BackupDocument:
    """Full preflight for a document, before a single row or host command is touched.

    A document that came from outside is a proposal to reconfigure this gateway, so it is also
    checked against the gateway's own management leg (`_validate_network_settings`). `live` is
    that leg, and it is the RUNNING `Settings` — the object the panel was actually built with —
    from every caller that holds one. Only a caller with none falls back to the environment
    (`_live_mgmt`), which can name a different management interface than the panel is reached on.

    This box's own export describes what is already running and proposes nothing, so it is checked
    WITHOUT that comparison. The exception is forced here, from the marker itself, and not left to
    a caller remembering to pass `live=None`: now that callers do hand over their `Settings`, an
    omitted argument no longer distinguishes an export from a proposal — the marker is the only
    thing that does. See `_ExportedState` for why the distinction has to exist at all.
    """
    if isinstance(doc, BackupDocument):
        return doc
    if isinstance(doc, _ExportedState):
        live = None
    elif live is None:
        live = _live_mgmt()
    try:
        return BackupDocument.model_validate(doc, context={"live": live})
    except ValidationError as exc:
        first = exc.errors(include_url=False)[0]
        location = ".".join(str(part) for part in first["loc"])
        raise ValueError(f"{location}: {first['msg']}") from exc


def _profile_from(profile: BackupProfile) -> TuningProfile:
    values = profile.model_dump()
    values["noises"] = [noise.model_dump() for noise in profile.noises]
    return TuningProfile(**values)


class NetworkSetMismatch(ValueError):
    """The document's networks do not match this box's in a way a restore will not change."""


def check_network_set(store, doc: "BackupDocument") -> None:
    """A restore adds networks and rewrites the ones it names, but never removes one or moves its
    segment: the host still carries that VLAN, and only the network's own rows record what is owed
    a removal. Delete or re-create it in the panel first. Schema < 4 names no networks and leaves
    networks 2+ as they are."""
    if doc.schema_version < 4:
        return
    named = {n.id: n for n in doc.networks}
    ValueError_ = NetworkSetMismatch
    for row in store.list_networks():
        if row["id"] == 1:
            continue
        net = named.get(row["id"])
        if net is None:
            raise ValueError_(f"the backup has no network {row['id']} ({row['name']}); "
                             f"delete it in the panel first")
        if (net.vlan_id, net.iface) != (row["vlan_id"], row["iface"]):
            raise ValueError_(f"network {row['id']} is on another VLAN in the backup; "
                             f"delete it in the panel first")


def _import_networks(store, doc: "BackupDocument") -> None:
    existing = set(store.network_ids())
    for net in doc.networks:
        fields = {"name": net.name, "accent": net.accent, "vlan_id": net.vlan_id,
                  "iface": net.iface, "gateway_access": int(net.gateway_access)}
        if net.id == 1:
            store.update_network(1, **fields)
            continue
        if net.id in existing:   # same VLAN (check_network_set); keep its salt and host ledger
            store.update_network(net.id, **fields)
            marks = ",".join("?" for _ in _NET_BACKUP_KEYS)
            store._conn.execute(f"DELETE FROM network_settings WHERE network_id=? AND key IN "
                                f"({marks})", (net.id, *sorted(_NET_BACKUP_KEYS)))
        else:
            store.insert_network(id=net.id, position=net.id, created_at=int(time.time()),
                                 hwid_salt=net.hwid_salt, **fields)
        scoped = store.scoped(net.id)
        for key, value in net.settings.items():
            scoped.set_setting(key, value)
        scoped.set_setting("routing_default_action", net.routing.default_action)
        scoped.replace_routing([RoutingRule(id=None, position=i, **rule.model_dump())
                                for i, rule in enumerate(net.routing.rules)])


def _node_from(node: BackupNode) -> Node:
    return Node(**node.model_dump())


def import_state(store, doc: dict | BackupDocument, live: Settings | None = None) -> dict:
    """Preflight fully, then replace the validated snapshot in one short transaction.

    An already-validated `BackupDocument` is taken as-is (the restore path validates first, up
    front, where a refusal has cost nothing yet); a raw document is validated here, `live` and
    all.
    """
    validated = validate_document(doc, live)
    profiles = [_profile_from(profile) for profile in validated.profiles]
    subscriptions = [Subscription(**sub.model_dump(exclude={"networks"})) for sub in validated.subscriptions]
    nodes = [_node_from(node) for node in validated.nodes]
    rules = [RoutingRule(id=None, position=index, **rule.model_dump())
             for index, rule in enumerate(validated.routing.rules)]
    # The never-backed-up keys are dropped here as well as omitted from _SETTINGS_KEYS: the
    # allowlist stops export and the DELETE below from touching them, this stops a hand-made or
    # pre-existing document from writing one back. Both halves are load-bearing.
    settings = {
        key: ("1" if value else "0") if isinstance(value, bool) else str(value)
        for key, value in validated.settings.items()
        if key not in _SETTINGS_NEVER_BACKED_UP
    }
    # The routing block owns the default action (see _reconcile_default_action); dropping the
    # settings copy here means the write order below can never decide it again.
    settings.pop("routing_default_action", None)

    conn = store._conn
    with store.transaction():
        # Read before the settings DELETE below wipes the allowlisted keys. The private half of
        # the Reality pair is never in a backup, so these two decide both whether a restored
        # public key may be stored at all and whether `rw_enabled` can honestly be honoured.
        local_private = (store.get_setting("rw_private_key") or "").strip()
        local_public = (store.get_setting("rw_public_key") or "").strip()
        check_network_set(store, validated)
        conn.execute("DELETE FROM node_health")
        conn.execute("DELETE FROM nodes")
        conn.execute("DELETE FROM subscriptions")
        conn.execute("DELETE FROM routing_rules WHERE network_id=1")
        conn.execute("DELETE FROM dhcp_reservations")
        conn.execute("DELETE FROM tuning_profiles")
        # Replace the entire allowlisted settings snapshot. Omitted keys intentionally fall back
        # to current code defaults; unrelated auth/transient keys remain untouched.
        marks = ",".join("?" for _ in _SETTINGS_KEYS)
        conn.execute(f"DELETE FROM settings WHERE key IN ({marks})", _SETTINGS_KEYS)
        conn.execute(f"DELETE FROM network_settings WHERE network_id=1 AND key IN ({marks})",
                     _SETTINGS_KEYS)
        if validated.schema_version >= 4:      # before the rows that name them
            _import_networks(store, validated)
        for profile in profiles:
            columns = ("id",) + _PROFILE_COLS + ("noises_json",)
            values = (profile.id, *_profile_values(profile), json.dumps(profile.noises))
            conn.execute(
                f"INSERT INTO tuning_profiles ({', '.join(columns)}) "
                f"VALUES ({', '.join(['?'] * len(columns))})", values)
        for sub in subscriptions:
            conn.execute(
                "INSERT INTO subscriptions (id,name,url,injection_json,interval_sec,enabled,"
                "default_profile_id,per_network) VALUES (?,?,?,?,?,?,?,?)",
                (sub.id, sub.name, sub.url, json.dumps(sub.injection), sub.interval_sec,
                 int(sub.enabled), sub.default_profile_id, int(sub.per_network)))
        for doc_sub in validated.subscriptions:
            for n in doc_sub.networks:
                store.set_sub_network(doc_sub.id, n.network_id, enabled=n.enabled,
                                      injection=n.injection, fetch_via=n.fetch_via)
        for node in nodes:
            columns = ("id",) + _NODE_COLS
            values = (node.id, *_node_values(node))
            conn.execute(
                f"INSERT INTO nodes ({', '.join(columns)}) "
                f"VALUES ({', '.join(['?'] * len(columns))})", values)
        for rule in rules:
            conn.execute(
                "INSERT INTO routing_rules (network_id,position,type,value,action,enabled,label) "
                "VALUES (1,?,?,?,?,?,?)",
                (rule.position, rule.type, rule.value, rule.action,
                 int(rule.enabled), rule.label))
        for res in validated.reservations:
            conn.execute(
                "INSERT INTO dhcp_reservations (mac,ip,name,created_at,direct,a_only) "
                "VALUES (?,?,?,?,?,?)",
                (res.mac.strip().lower(), res.ip.strip(), res.name, int(time.time()),
                 ",".join(res.direct), ",".join(res.a_only)))
        _put_setting(conn, "routing_default_action", validated.routing.default_action)
        # The private half never travels in a document, so the one this box holds SURVIVES the
        # restore. Any public half arriving in a document is therefore only storable if it is
        # provably that private key's partner; anything else leaves the two halves of the stored
        # pair belonging to two different gateways.
        #
        # The only proof available here is the public key this box already holds: the pair is made
        # by hand with `xray x25519` and pasted in, so the stored public half IS this box's record
        # of what the private half pairs with (deriving it would need a crypto dependency the
        # panel deliberately does not carry — see rw_inbound's module docstring). Hence:
        #   - equal to the local public key ⇒ verified, and storing it changes nothing;
        #   - different from the local public key ⇒ refused, the local one is kept;
        #   - no local public key to check it against, but a private key survives ⇒ unverifiable,
        #     so it is not stored AT ALL and the operator pastes the matching half by hand;
        #   - no local key material whatsoever (a fresh host) ⇒ nothing survives that it could
        #     contradict, and carrying the public half is the reason a backup holds one: adopt it.
        #
        # None of that consults `rw_enabled`. The document's flag is precisely the value a stale
        # or hostile file controls, and it says nothing about whether the pair checks out: gating
        # the check on it let a document with `rw_enabled=0` overwrite the local public key with a
        # foreign one and leave the split pair sitting there, armed for whenever the operator next
        # turns the inbound on — from a screen that would show them the wrong key to hand out.
        restored_public = settings.get("rw_public_key", "")
        pair_verified = restored_public == local_public
        no_local_keypair = not local_private and not local_public
        if not pair_verified and not no_local_keypair:
            if local_public:
                settings["rw_public_key"] = local_public   # survives the DELETE above untouched
            else:
                settings.pop("rw_public_key", None)        # unverifiable ⇒ never written

        # Remote access cannot come back on a key this box does not hold. Restoring `rw_enabled=1`
        # without the matching private half leaves /api/rw reporting the inbound as enabled while
        # rw_inbound.resolve() returns None and nothing is actually served — a split state the API
        # itself refuses to create. A public key that belongs to a DIFFERENT pair than the private
        # key that survived the restore is the same lie with a working-looking inbound behind it;
        # the document's key is not stored either way, but the claim that remote access is on must
        # still be refused rather than carried over onto the surviving pair.
        #
        # No local public key is the same case, not an exemption from it: an inbound enabled with
        # nothing to check the document's half against is enabled on an unverified pair. PUT
        # /api/rw will not enable the inbound without a stored public key, so this state is never
        # one the panel itself produced; it fails closed and the operator re-enables after pasting
        # the matching half.
        rw_disabled = ""
        if settings.get("rw_enabled") == "1":
            if not local_private:
                rw_disabled = "no local Reality private key"
            elif not local_public:
                rw_disabled = "no local Reality public key to check the restored one against"
            elif not pair_verified:
                rw_disabled = "the restored public key does not match the local private key"
            if rw_disabled:
                settings["rw_enabled"] = "0"
        for key, value in settings.items():
            _put_setting(conn, key, value)
        if validated.schema_version >= 4:      # the matrix is the truth; the key mirrors it
            rows = {tuple(r) for r in validated.access}
            if "lan_access_enabled" in settings:   # an edited document: network 1's flag wins
                rows.discard((1, "lan"))
                if settings["lan_access_enabled"] == "1":
                    rows.add((1, "lan"))
            store.replace_access(sorted(rows), {})
    return {
        "nodes": len(nodes), "subscriptions": len(subscriptions),
        "profiles": len(profiles), "routing_rules": len(rules),
        "rw_disabled": rw_disabled,
    }
