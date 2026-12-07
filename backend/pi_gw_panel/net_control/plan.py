import ipaddress
import logging
import os
from contextvars import ContextVar
from dataclasses import dataclass, replace
from pi_gw_panel.config import Settings

_log = logging.getLogger("pi_gw_panel")


def _abs_leases(path: str, data_dir: str) -> str:
    """Anchor a relative dnsmasq lease path on data_dir so the panel (netcheck reader) and the
    dnsmasq child (spawned with an unknown cwd) always agree on the same file."""
    path = path or "data/dnsmasq.leases"
    return path if os.path.isabs(path) else os.path.join(data_dir, os.path.basename(path))


def net24(ip: str) -> str:
    """The /24 network containing `ip`, as a CIDR string ('' when blank/invalid). The panel's
    segment and home LAN are /24 by convention (matches the DHCP range, recommendations, etc.)."""
    ip = (ip or "").strip()
    try:
        return str(ipaddress.ip_network(f"{ip}/24", strict=False)) if ip else ""
    except ValueError:
        return ""


# Pi-side net config that is editable end-to-end (segment iface/IP/v6-prefix, DHCP, client DNS)
# defaults to the config values but can be overridden per-field in the settings k/v.
_EDITABLE = ("segment_iface", "segment_ip", "segment_ip6",
             "dhcp_start", "dhcp_end", "dhcp_lease", "client_dns", "client_dns6")


@dataclass
class NetPlan:
    tproxy_port: int
    fwmark: int
    egress_mark: int
    table: int
    segment_iface: str
    segment_ip: str
    dhcp_start: str
    dhcp_end: str
    dhcp_lease: str
    client_dns: str
    client_dns6: str = "2606:4700:4700::1111"
    dnsmasq_leases: str = "data/dnsmasq.leases"
    kill_switch: bool = False
    # IPv6 tunnel (opt-in): tunnel segment client v6 through xray to tproxy_port6.
    ipv6_enabled: bool = False
    segment_ip6: str = ""
    tproxy_port6: int = 52346
    # LAN access: forward + masquerade segment -> home LAN (the mgmt leg). mgmt_iface/_ip give
    # the egress iface + home-LAN /24 for those rules. Dataclass default off so directly-built
    # plans (tests) stay isolated; from_settings/from_store carry the real config/DB value.
    lan_access: bool = False
    mgmt_iface: str = "eth0"
    mgmt_ip: str = ""
    # Interfaces the segment rules must ALSO be scoped to, on top of `segment_iface`. Empty in
    # every steady state, and non-empty for exactly one thing: the window in which the segment is
    # being moved from one interface to another. Both are then live at once — the old one still
    # carrying clients until it is retired, the new one from the moment it is raised — and a
    # ruleset naming either alone leaves the other outside the kill-switch drop and the tproxy
    # redirect. It is never read from the store: the interface being superseded is known only to
    # the pass performing the move (see `net_control.provision.host_provision`), which builds the
    # transitional plan, applies it before it raises anything, and narrows back to this field
    # empty once the old link is gone.
    extra_ifaces: tuple[str, ...] = ()
    # A4/B1: the segment's pinned devices, as (mac, ip, name). They render one `dhcp-host` line
    # each, and — B1 — one counter pair each in the nft ruleset. Empty is the steady state for a
    # gateway that has pinned nothing, and renders byte-for-byte what it rendered before.
    reservations: tuple[tuple[str, str, str], ...] = ()
    # Pinned devices' direct destinations, as (device ip, destination ip, tcp port).
    direct: tuple[tuple[str, str, int], ...] = ()
    # Pinned devices with A-only domains, as (mac, ip): their IPv6 DNS is refused (see render).
    v4_dns: tuple[tuple[str, str], ...] = ()
    # Several client networks. This plan is network `net_id`; network 1's plan carries the other
    # networks' plans in `peers` and renders the one gateway ruleset for all of them. With no peers
    # and gateway_access on, every render is byte-identical to the single-network one.
    net_id: int = 1
    tunnel_up: bool = True          # read for peers only: is that network's tunnel up
    gateway_access: bool = True     # may this segment reach the Pi itself (panel, SSH, host services)
    access: frozenset = frozenset() # destinations this segment may open: network ids as text, "lan"
    peers: tuple = ()

    @classmethod
    def from_settings(cls, s: Settings) -> "NetPlan":
        data_dir = getattr(s, "data_dir", ".")
        return cls(
            tproxy_port=s.tproxy_port, fwmark=s.fwmark, egress_mark=s.egress_mark,
            table=s.table, segment_iface=s.segment_iface, segment_ip=s.segment_ip,
            dhcp_start=s.dhcp_start, dhcp_end=s.dhcp_end, dhcp_lease=s.dhcp_lease,
            client_dns=s.client_dns, client_dns6=s.client_dns6,
            dnsmasq_leases=_abs_leases(s.dnsmasq_leases, data_dir),
            segment_ip6=s.segment_ip6, tproxy_port6=s.tproxy_port6,
            lan_access=s.lan_access, mgmt_iface=s.mgmt_iface, mgmt_ip=s.mgmt_ip,
        )

    @classmethod
    def from_store(cls, store, s: Settings) -> "NetPlan":
        """Resolve each editable field as store-override-or-config; system knobs
        (tproxy ports / marks / table) stay config-only; kill-switch + ipv6 from k/v flags."""
        ov = {k: (store.get_setting(k) or getattr(s, k)) for k in _EDITABLE}
        pinned = _reservations(store)
        data_dir = getattr(s, "data_dir", ".")
        multi = hasattr(store, "get_access")      # a real NodeStore, not a test double
        if multi:
            access = store.get_access()
            net = {"net_id": store.net_id, "access": access, "lan_access": "lan" in access,
                   "gateway_access": store.gateway_access(),
                   "peers": peer_plans(s, store) if store.net_id == 1 else ()}
        else:
            net = {"lan_access": (store.get_setting("lan_access_enabled")
                                  or ("1" if s.lan_access else "0")) == "1"}
        return cls(
            tproxy_port=s.tproxy_port, fwmark=s.fwmark, egress_mark=s.egress_mark,
            table=s.table, tproxy_port6=s.tproxy_port6,
            dnsmasq_leases=_abs_leases(s.dnsmasq_leases, data_dir), **ov,
            kill_switch=(store.get_setting("kill_switch_enabled") or "1") == "1",
            ipv6_enabled=(store.get_setting("ipv6_enabled") or "0") == "1",
            mgmt_iface=s.mgmt_iface, mgmt_ip=s.mgmt_ip,
            reservations=tuple((r.mac, r.ip, r.name) for r in pinned),
            direct=_direct(pinned),
            v4_dns=tuple((r.mac, r.ip) for r in pinned if getattr(r, "a_only", ())),
            **net,
        )


# The network whose own apply/stop is re-rendering the gateway, and which way: {net_id: up}. Its
# stored active_node_id lags the call (apply_node records it after the net step, disconnect clears
# it after), so the call's own direction wins over the stored intent for that one network.
PEER_INTENT: ContextVar[dict[int, bool] | None] = ContextVar("peer_intent", default=None)


def peer_plans(s: Settings, store) -> tuple["NetPlan", ...]:
    """Every other client network's plan, for network 1's gateway render.

    A network whose own segment interface or address is not stored is skipped: `from_store` would
    fill the gap from network 1's Settings and render rules for network 1's interface. A peer's
    tunnel counts as up when it has an active node (intent).
    ponytail: intent, not process state; a peer whose xray died keeps tproxy to a dead port (fails
    closed) until the watchdog restarts it. Hand runtime state in if that window matters.
    """
    from pi_gw_panel.config import net_settings
    root = s.base or s
    out = []
    for net_id in store.network_ids():
        if net_id == 1:
            continue
        scoped = store.scoped(net_id)
        if not (scoped.get_setting("segment_iface") and scoped.get_setting("segment_ip")):
            continue
        plan = NetPlan.from_store(scoped, net_settings(root, net_id))
        up = (PEER_INTENT.get() or {}).get(net_id)
        if up is None:
            up = bool(scoped.get_setting("active_node_id"))
        out.append(replace(plan, tunnel_up=up))
    return tuple(out)


def _direct(pinned) -> tuple[tuple[str, str, int], ...]:
    """Re-parsed on every read: a hand-edited or restored row must not reach an nft rule unchecked;
    a row that does not parse is dropped (and logged) rather than taking the ruleset down."""
    import ipaddress
    from pi_gw_panel.net_control.render import parse_direct
    out = []
    for r in pinned:
        entries, problem = parse_direct(getattr(r, "direct", ()))
        try:
            ipaddress.IPv4Address(r.ip)
        except ValueError:
            problem = problem or f"bad device address {r.ip!r}"
        if problem:
            _log.warning("ignoring direct destinations of %s: %s", r.ip, problem)
            continue
        for entry in entries:
            dst, _, port = entry.rpartition(":")
            out.append((r.ip, dst, int(port)))
    return tuple(out)


def _reservations(store):
    """Never let a reservation read break the plan every other caller needs: a gateway with an
    unreadable table still has a segment to serve. Said out loud, though — that plan renders no
    static leases and no per-device counters."""
    try:
        return store.list_reservations()
    except Exception:
        _log.warning("pinned devices could not be read: this plan has no DHCP reservations and "
                     "no per-device counters", exc_info=True)
        return []


@dataclass
class NetResult:
    ok: bool
    rendered: str = ""
    error: str = ""
    warning: str = ""   # non-fatal issue surfaced to the operator (e.g. ip_forward write failed)
