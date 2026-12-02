import os
import logging
from dataclasses import dataclass, field, replace
from pi_gw_panel.config import Settings, SETTINGS_DEFAULTS, net_settings, safe_int
from pi_gw_panel.nodes.store import NodeStore
from pi_gw_panel.xray_supervisor.supervisor import XraySupervisor
from pi_gw_panel.db import connect, init_schema
from pi_gw_panel.routing_api.client import RoutingClient
from pi_gw_panel.stats.client import StatsClient
from pi_gw_panel.stats.sampler import TrafficSampler
from pi_gw_panel.stats.history import TrafficHistory, TrafficRecorder


logger = logging.getLogger(__name__)


@dataclass
class AppState:
    settings: Settings
    store: NodeStore
    supervisor: XraySupervisor
    net: object              # NetBackend (duck-typed: apply_tproxy/teardown)
    xray_bin: str | None = None
    stats_client: object | None = None
    routing_client: object | None = None    # A5: RoutingService.TestRoute against the live config
    sampler: object | None = None   # sole TrafficSampler, owned/driven by recorder
    history: object | None = None   # TrafficHistory ring buffer (long-window graph)
    recorder: object | None = None  # TrafficRecorder background task (started in lifespan)
    dnsmasq: object | None = None   # DnsmasqSupervisor (segment DHCP + IPv6 RA)
    pd_client: object | None = None # DHCPv6-PD client (odhcp6c) — auto-prefix mode
    provision_result: object | None = None  # last host_provision NetResult; /api/ready fails closed
    # Client networks other than 1, each an AppState view: its own settings (ports/paths),
    # scoped store and xray runtime; `net`, `dnsmasq` and `pd_client` are shared objects.
    views: dict = field(default_factory=dict)
    root: "AppState | None" = field(default=None, compare=False, repr=False)  # network 1's state

    def network(self, net_id: int) -> "AppState":
        """The state as seen by client network `net_id` (network 1 is the root state)."""
        if self.root is not None:
            return self.root.network(net_id)
        return self if net_id == 1 else self.views[net_id]

    def network_ids(self) -> list[int]:
        if self.root is not None:
            return self.root.network_ids()
        return [1, *sorted(self.views)]

    def close(self) -> None:
        """Release non-task resources after all background owners have stopped."""
        for view in self.views.values():
            for resource in (view.supervisor, view.stats_client):
                close = getattr(resource, "close", None) or getattr(resource, "stop", None)
                try:
                    if close:
                        close()
                except Exception:
                    logger.warning("failed to close network %s runtime", view.store.net_id,
                                   exc_info=True)
        for name, resource in (
                ("supervisor", self.supervisor),
                ("stats client", self.stats_client),
                ("store", self.store)):
            close = getattr(resource, "close", None)
            if close is None and name == "supervisor":
                close = getattr(resource, "stop", None)
            if close is None:
                continue
            try:
                close()
            except Exception:
                logger.warning("failed to close %s", name, exc_info=True)


def root_of(state: AppState) -> AppState:
    """Network 1's state for any network's view (gateway-wide work runs there)."""
    return getattr(state, "root", None) or state


def build_state(settings: Settings, net: object | None = None) -> AppState:
    """Wire the real backbone from settings (production startup).

    `net` lets tests inject a DryRunBackend while still exercising THIS real
    wiring path; production passes None and gets select_backend(settings).
    """
    settings.ensure_dirs()
    from pi_gw_panel.health import geo
    geo.configure(settings.geoip_db)        # egress IP→country flag (no-op if the db is absent)
    conn = connect(settings.db_path, check_same_thread=False)
    init_schema(conn)
    store = NodeStore(conn)
    if net is None:
        from pi_gw_panel.net_control.factory import select_backend
        net = select_backend(settings)
    # The panel owns the host gateway's DHCP + IPv6 RA via its own supervised dnsmasq, and (in
    # `auto` mode) a DHCPv6-PD client. Constructed always; only *applied* by host_provision on
    # the linux backend (dev/CI never spawns them — host_provision early-returns on DryRun).
    from pi_gw_panel.net_control.dnsmasq_supervisor import DnsmasqSupervisor
    from pi_gw_panel.net_control.pd_client import PdClient
    dnsmasq = DnsmasqSupervisor(settings.dnsmasq_bin, os.path.join(settings.data_dir, "dnsmasq.conf"))
    pd_client = PdClient(settings.mgmt_iface, os.path.join(settings.data_dir, "odhcp6c.sh"))

    rt = _build_runtime(settings, store, net)
    state = AppState(
        settings=settings,
        store=store,
        net=net,
        xray_bin=settings.xray_bin,
        **rt,
        dnsmasq=dnsmasq,
        pd_client=pd_client,
    )
    # No xray may be spawned on a config that grants remote access the store has revoked — not
    # by a route, and not by the liveness watchdog, which respawns a crashed process with a plain
    # supervisor.start() and answers to no request handler. Wired here (imported lazily: routes
    # imports this module) because the guard needs the finished state, and the supervisor is the
    # one place every start goes through.
    from pi_gw_panel.api.routes import rw_start_guard
    state.supervisor.set_start_guard(lambda: rw_start_guard(state))
    for (net_id,) in store.transaction().execute(
            "SELECT id FROM networks WHERE id > 1 ORDER BY id").fetchall():
        state.views[net_id] = build_network_view(state, net_id)
    return state


def _build_runtime(settings: Settings, store: NodeStore, net: object) -> dict:
    """One xray runtime (supervisor, stats, routing, traffic recorder) for `settings`'s network,
    reading and writing through `store` (already scoped to that network)."""
    # Stats client → sampler for the live traffic graph. The channel is built lazily
    # on first query, so constructing this touches no network (safe in tests).
    # safe-int so a corrupt cosmetic setting (e.g. from a bad restore) can't block boot (audit P2)
    port = safe_int(store.get_setting("stats_api_port"),
                    int(SETTINGS_DEFAULTS["stats_api_port"]), "stats_api_port")
    port += settings.stats_port_offset
    stats_client = StatsClient(f"127.0.0.1:{port}")
    # A5: the same loopback api inbound, asked a different question. Lazy channel as well.
    routing_client = RoutingClient(f"127.0.0.1:{port}")
    sampler = TrafficSampler(lambda: stats_client.query("outbound>>>"))
    # Always-on history + immutable live frame are produced by this one sampler. WebSockets
    # only consume recorder snapshots, so clients cannot multiply gRPC calls.
    history = TrafficHistory(maxlen=3600)

    def _xray_listening() -> bool:
        """B1 readiness probe: the tproxy dokodemo inbound answers a local TCP connect the
        moment xray is up (it is always present in a node config)."""
        import socket
        try:
            socket.create_connection(("127.0.0.1", settings.tproxy_port), timeout=0.1).close()
            return True
        except OSError:
            return False

    # Only the real Pi backend gets the readiness gate — dev/CI run a stub xray that never
    # listens, and waiting the full budget there would slow every test apply.
    ready = _xray_listening if type(net).__name__ == "LinuxBackend" else None
    supervisor = XraySupervisor(settings.xray_bin, settings.config_path, ready_check=ready)
    def _add_data_used(up_delta: int, down_delta: int) -> None:
        """Durably accumulate proxy bytes so "data used" survives an xray restart (audit F)."""
        with store.transaction():
            store.set_setting(
                "data_used_up", str(int(store.get_setting("data_used_up") or "0") + up_delta))
            store.set_setting(
                "data_used_down", str(int(store.get_setting("data_used_down") or "0") + down_delta))

    def _load_proxy_baseline() -> dict | None:
        """Last absolute proxy counters persisted by `_save_proxy_baseline` (audit F8-3)."""
        raw = store.get_setting("proxy_abs_baseline") or ""
        up, _, down = raw.partition(":")
        try:
            return {"up": int(up), "down": int(down)}
        except ValueError:
            return None

    def _save_proxy_baseline(up: int, down: int) -> None:
        """Persist them so the first tick after a restart charges the downtime once, instead
        of starting from a blank baseline and dropping an interval of "data used"."""
        store.set_setting("proxy_abs_baseline", f"{int(up)}:{int(down)}")

    recorder = TrafficRecorder(
        sampler=sampler,
        history=history,
        stats_enabled=lambda: (store.get_setting("stats_enabled") or "1") == "1",
        running=supervisor.is_running,   # don't poke a dead stats port (F5)
        interval_ms=lambda: store.get_setting("traffic_sample_ms")
        or SETTINGS_DEFAULTS["traffic_sample_ms"],
        on_total=_add_data_used,
        on_minute=store.add_traffic_minute,   # N4: durable 1-min downsample for 24h/7d windows
        baseline=_load_proxy_baseline(),
        on_baseline=_save_proxy_baseline,
        # Shares the store's real transaction so flush_total commits/rolls back the baseline and
        # the total together (audit FIX-E-1) instead of as two independent writes.
        transaction=store.transaction,
    )
    return {"supervisor": supervisor, "stats_client": stats_client,
            "routing_client": routing_client, "sampler": sampler, "history": history,
            "recorder": recorder}


def build_network_view(state: AppState, net_id: int) -> AppState:
    """An AppState view for client network `net_id` with its own xray runtime."""
    settings = net_settings(state.settings, net_id)
    settings.ensure_dirs()
    store = state.store.scoped(net_id)
    view = replace(state, settings=settings, store=store, views={}, root=state,
                   **_build_runtime(settings, store, state.net))
    from pi_gw_panel.api.routes import rw_start_guard
    view.supervisor.set_start_guard(lambda: rw_start_guard(view))
    return view


def add_network(state: AppState, net_id: int) -> AppState:
    """Give a just-created network its view (its own xray runtime) on the root state."""
    root = root_of(state)
    view = build_network_view(root, net_id)
    root.views[net_id] = view
    return view


def remove_network(state: AppState, net_id: int) -> None:
    """Stop and drop a network's view; its background tasks are the caller's to stop first."""
    view = root_of(state).views.pop(net_id, None)
    if view is None:
        return
    for resource in (view.supervisor, view.stats_client):
        close = getattr(resource, "close", None) or getattr(resource, "stop", None)
        try:
            if close:
                close()
        except Exception:
            logger.warning("failed to close network %s runtime", net_id, exc_info=True)
