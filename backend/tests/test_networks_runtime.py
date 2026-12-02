import os

import pytest
from conftest import _build_dryrun_state

from pi_gw_panel import controller
from pi_gw_panel.config import net_settings
from pi_gw_panel.db import connect, init_schema
from pi_gw_panel.nodes.store import NodeStore


def test_net_settings_net1_identical(settings):
    assert net_settings(settings, 1) == settings


def test_net_settings_net2_values(settings):
    s2 = net_settings(settings, 2)
    assert (s2.net_id, s2.tproxy_port, s2.tproxy_port6) == (2, 52355, 52356)
    assert (s2.fwmark, s2.table, s2.local_proxy_port, s2.stats_port_offset) == (0x41, 101, 10809, 10)
    assert s2.config_path == os.path.join(settings.data_dir, "net2", "xray.json")
    assert s2.lastgood_path == os.path.join(settings.data_dir, "net2", "xray.lastgood.json")
    assert s2.db_path == settings.db_path and s2.data_dir == settings.data_dir


def test_net2_config_has_offset_stats_and_no_rw(settings, monkeypatch):
    conn = connect(settings.db_path)
    init_schema(conn)
    conn.execute("INSERT INTO networks(id, name, vlan_id) VALUES(2, 'B', 3)")
    s1 = NodeStore(conn)
    s2 = s1.scoped(2)
    from pi_gw_panel import rw_inbound
    monkeypatch.setattr(rw_inbound, "resolve", lambda store: {"port": 443})
    assert controller._rw_inbound(s1) == {"port": 443}
    assert controller._rw_inbound(s2) is None            # remote access lives in network 1
    assert controller._resolve_stats(s1, settings)["api_port"] == 10085
    assert controller._resolve_stats(s2, net_settings(settings, 2))["api_port"] == 10095


def test_stats_port_may_not_land_in_any_networks_reserved_range(settings):
    from pi_gw_panel.config import network_reserved_ports, validate_setting_values
    reserved = network_reserved_ports(settings)
    assert {52345, 52346, 52355, 52496, 10808, 10823} <= set(reserved)
    with pytest.raises(ValueError):
        # 52335 + 10 = 52345 (net 2's stats port == net 1's tproxy port)
        validate_setting_values({"stats_api_port": "52335"}, reserved_ports=reserved)
    validate_setting_values({"stats_api_port": "10085"}, reserved_ports=reserved)


@pytest.fixture
def state2(settings, stub_xray):
    conn = connect(settings.db_path)
    init_schema(conn)
    conn.execute("INSERT INTO networks(id, name, vlan_id) VALUES(2, 'B', 3)")
    conn.close()
    state = _build_dryrun_state(settings, stub_xray)
    yield state
    for nid in state.network_ids():
        state.network(nid).supervisor.stop()
    state.close()


def test_state_network1_is_self(state2):
    assert state2.network(1) is state2
    assert state2.network_ids() == [1, 2]


def test_view_is_isolated(state2):
    v2 = state2.network(2)
    assert v2.supervisor is not state2.supervisor
    assert v2.recorder is not state2.recorder and v2.stats_client is not state2.stats_client
    assert v2.store.net_id == 2 and state2.store.net_id == 1
    assert v2.settings.tproxy_port == 52355
    assert v2.stats_client._address == "127.0.0.1:10095"
    assert state2.stats_client._address == "127.0.0.1:10085"
    assert v2.net is state2.net and v2.dnsmasq is state2.dnsmasq
    assert os.path.isdir(os.path.dirname(v2.settings.config_path))
    with pytest.raises(KeyError):
        state2.network(3)


def _add_node(store, name="n"):
    from pi_gw_panel.models import Node
    return store.add_node(Node(id=None, name=name, address="1.2.3.4", port=443, uuid="u-" + name))


def test_reapply_in_net2_never_touches_net1(state2, settings):
    from pi_gw_panel.controller import reapply_active_node
    v2 = state2.network(2)
    nid = _add_node(state2.store)
    v2.store.set_setting("active_node_id", str(nid))
    applied_before = list(state2.net.applied)
    res = reapply_active_node(v2)
    assert res is not None and res.ok, res
    assert os.path.exists(v2.settings.config_path)
    assert not os.path.exists(settings.config_path)
    assert v2.supervisor.is_running() and not state2.supervisor.is_running()
    assert state2.store.get_setting("active_node_id") in (None, "")
    # The gateway ruleset is re-rendered: network 1 stays without tproxy (it is disconnected)
    # and network 2, which has no segment address stored, renders nothing at all.
    assert state2.net.applied[len(applied_before):]
    assert all(":52345" not in r and ":52355" not in r for r in state2.net.applied)


def test_failover_in_net2_applies_with_net2_runtime(state2, monkeypatch):
    from pi_gw_panel.health import failover
    v2 = state2.network(2)
    seen = []

    def spy(node, settings, supervisor, net, **kw):
        seen.append((settings.net_id, supervisor, kw.get("store").net_id))
        raise RuntimeError("stop here")
    a, b = _add_node(state2.store, "a"), _add_node(state2.store, "b")
    v2.store.set_setting("active_node_id", str(a))
    v2.store.set_setting("failover_enabled", "1")
    # The decision itself is covered elsewhere; force it so this test pins only the wiring.
    monkeypatch.setattr(failover, "decide", lambda *a_, **k: b)
    monkeypatch.setattr(failover, "ranked_nodes", lambda *a_, **k: [state2.store.get_node(b)])
    try:
        failover.run(v2, 10**10, apply_fn=spy, real_through=lambda *a, **k: (True, 50, "1.1.1.1", ""))
    except RuntimeError:
        pass
    assert seen, "failover never tried a candidate"
    assert all(nid == 2 and sup is v2.supervisor and sid == 2 for nid, sup, sid in seen)


def test_app_boot_reapplies_and_watches_every_network(state2, settings):
    from fastapi.testclient import TestClient
    from pi_gw_panel.app import create_app
    v2 = state2.network(2)
    v2.store.set_setting("active_node_id", str(_add_node(state2.store)))
    with TestClient(create_app(settings, state=state2)):
        assert v2.supervisor.is_running()
    assert not v2.supervisor.is_running()


def test_shared_active_node_probed_once(state2):
    from pi_gw_panel.health.liveness import LivenessLoop
    v2 = state2.network(2)
    nid = _add_node(state2.store)
    calls = []

    def probe(node, *a, **k):
        calls.append(node.id)
        return True, 50, "1.1.1.1", ""
    for st in (state2, v2):
        st.store.set_setting("active_node_id", str(nid))
        st.supervisor.start()
    LivenessLoop(v2, real_through=probe)._probe_active()
    assert calls == []  # network 1 has the same node active — its loop owns the probe
    LivenessLoop(state2, real_through=probe)._probe_active()
    assert calls == [nid]


def test_restore_clears_every_networks_active_node(state2):
    from pi_gw_panel import backup as backup_mod
    from pi_gw_panel.controller import restore_backup
    v2 = state2.network(2)
    nid = _add_node(state2.store)
    document = backup_mod.export_state(state2.store)
    v2.store.set_setting("active_node_id", str(nid))
    v2.supervisor.start()
    res = restore_backup(state2, document)
    assert res.ok, res
    assert v2.store.get_setting("active_node_id") in (None, "")
    assert not v2.supervisor.is_running()
