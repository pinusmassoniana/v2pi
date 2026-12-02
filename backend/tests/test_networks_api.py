import pytest
from conftest import _build_dryrun_state, _login
from fastapi.testclient import TestClient

from pi_gw_panel.app import create_app
from pi_gw_panel.db import connect, init_schema


def _seed_net2(settings):
    conn = connect(settings.db_path)
    init_schema(conn)
    conn.execute("INSERT INTO networks(id, name, vlan_id, iface) VALUES(2, 'B', 3, 'eth0.3')")
    conn.close()


@pytest.fixture
def api(settings, stub_xray):
    _seed_net2(settings)
    state = _build_dryrun_state(settings, stub_xray)
    with TestClient(create_app(settings, state=state)) as c:
        csrf = _login(c)
        yield c, {"X-CSRF-Token": csrf}, state


def _rules(*values):
    return {"rules": [{"type": "domain", "value": v, "action": "direct"} for v in values],
            "default_action": "proxy"}


def test_network_param_scopes_routing(api):
    c, h, state = api
    assert c.put("/api/routing?network=2", json=_rules("b.example"), headers=h).status_code == 200
    assert [r["value"] for r in c.get("/api/routing?network=2").json()["rules"]] == ["b.example"]
    assert c.get("/api/routing").json()["rules"] == []
    assert [r.value for r in state.network(2).store.get_routing()] == ["b.example"]


def test_unknown_network_404_and_unscoped_route_400(api):
    c, h, _ = api
    assert c.get("/api/routing?network=9").status_code == 404
    assert c.get("/api/routing?network=x").status_code == 422
    assert c.get("/api/subs?network=2").status_code == 400


def test_view_network_lookup_goes_through_root(api):
    _, _, state = api
    v2 = state.network(2)
    assert v2.network(1) is state and v2.network(2) is v2 and v2.network_ids() == [1, 2]


def test_events_are_per_network(api):
    c, _, state = api
    import time
    now = int(time.time())
    state.store.add_event(now, "connect", "net one")
    state.network(2).store.add_event(now, "connect", "net two")
    one = [e["detail"] for e in c.get("/api/events").json()["events"]]
    two = [e["detail"] for e in c.get("/api/events?network=2").json()["events"]]
    assert "net one" in one and "net two" not in one
    assert "net two" in two and "net one" not in two
    assert state.network(2).store.count_events("connect", 0) == 1


def test_stats_port_change_reconfigures_every_network(api):
    c, h, state = api
    v2 = state.network(2)
    assert c.put("/api/settings", json={"stats_api_port": 20000}, headers=h).status_code == 200
    assert state.stats_client._address == "127.0.0.1:20000"
    assert v2.stats_client._address == "127.0.0.1:20010"
    assert c.post("/api/settings/reset", headers=h).status_code == 200
    assert v2.stats_client._address == "127.0.0.1:10095"


def test_stats_port_change_reapplies_every_running_network(api, monkeypatch):
    from pi_gw_panel.api import routes
    c, h, state = api
    seen = []
    monkeypatch.setattr(routes, "reapply_active_node",
                        lambda st: seen.append(st.store.net_id))
    assert c.put("/api/settings", json={"stats_api_port": 20000}, headers=h).status_code == 200
    assert sorted(seen) == [1, 2]


def test_status_lists_networks(api):
    c, _, state = api
    state.network(2).store.set_setting("active_node_id", "7")
    nets = c.get("/api/status").json()["networks"]
    assert [n["id"] for n in nets] == [1, 2]
    two = nets[1]
    assert (two["name"], two["vlan_id"], two["active_node_id"]) == ("B", 3, 7)
    assert two["xray_running"] is False and two["state"] == "disconnected"
    assert set(two) >= {"accent", "active_since", "failover_enabled"}
    assert c.get("/api/status?network=2").json()["networks"] == nets   # always the gateway's


def test_ws_frame_has_every_network(api):
    from pi_gw_panel.app import _ws_frame
    _, _, state = api
    frame = _ws_frame(state)
    assert set(frame["networks"]) == {"1", "2"}
    assert frame["networks"]["1"]["totals"] == frame["totals"]       # network 1 mirrored on top
    assert frame["gateway_totals"] == {
        k: sum(f["totals"][k] for f in frame["networks"].values()) for k in ("up", "down")}
