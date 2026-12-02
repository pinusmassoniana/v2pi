import os

import pytest
from conftest import _build_dryrun_state, _login
from fastapi.testclient import TestClient

from pi_gw_panel.app import create_app


@pytest.fixture
def api(settings, stub_xray):
    state = _build_dryrun_state(settings, stub_xray)
    with TestClient(create_app(settings, state=state)) as c:
        csrf = _login(c)
        yield c, {"X-CSRF-Token": csrf}, state


def _new(c, h, **kw):
    body = {"name": "IoT", "accent": "g3", "vlan_id": 3, "segment_ip": "192.168.20.1", **kw}
    return c.post("/api/networks", json=body, headers=h)


def test_create_list_delete_network(api):
    c, h, state = api
    r = _new(c, h, copy_from=1)
    assert r.status_code == 201, r.text
    net = r.json()
    assert (net["id"], net["iface"], net["vlan_id"]) == (2, "eth0.3", 3)
    assert (net["dhcp_start"], net["dhcp_end"]) == ("192.168.20.30", "192.168.20.200")
    assert net["gateway_access"] is False
    assert [n["id"] for n in c.get("/api/networks").json()] == [1, 2]
    v2 = state.network(2)
    assert v2.store.get_setting("segment_iface") == "eth0.3"
    assert c.get("/api/routing?network=2").status_code == 200
    assert c.patch("/api/networks/2", json={"name": "Cams", "gateway_access": True},
                   headers=h).json()["name"] == "Cams"
    assert state.network(2).store.gateway_access() is True
    net_dir = os.path.dirname(v2.settings.config_path)
    assert os.path.basename(net_dir) == "net2" and os.path.isdir(net_dir)
    assert c.delete("/api/networks/2", headers=h).status_code == 204
    assert [n["id"] for n in c.get("/api/networks").json()] == [1]
    assert c.get("/api/routing?network=2").status_code == 404
    assert not os.path.exists(net_dir)
    assert os.path.isdir(state.settings.data_dir)        # only the network's own directory
    with state.store.transaction() as conn:
        assert conn.execute("SELECT COUNT(*) FROM network_settings WHERE network_id=2").fetchone()[0] == 0


def test_create_rejects_duplicate_vlan_and_overlap(api):
    c, h, _ = api
    assert _new(c, h).status_code == 201
    assert _new(c, h, segment_ip="192.168.30.1").status_code == 422          # VLAN 3 taken
    assert _new(c, h, vlan_id=4).status_code == 422                          # same /24
    assert _new(c, h, vlan_id=4, segment_ip="192.168.10.5").status_code == 422   # network 1's /24
    assert _new(c, h, vlan_id=4, segment_ip="192.168.1.7").status_code == 422    # the mgmt LAN
    assert _new(c, h, vlan_id=4, segment_ip="1.1.1.2").status_code == 422        # holds client DNS
    assert _new(c, h, vlan_id=1, segment_ip="192.168.40.1").status_code == 422   # VLAN range
    assert _new(c, h, vlan_id=4, segment_ip="192.168.40.1",
                dhcp_start="192.168.41.30").status_code == 422                   # pool outside /24


def test_lowest_free_id_reused_with_new_salt(api):
    c, h, state = api
    assert _new(c, h).json()["id"] == 2
    assert _new(c, h, vlan_id=4, segment_ip="192.168.40.1").json()["id"] == 3
    salt = lambda n: state.store.transaction().execute(
        "SELECT hwid_salt FROM networks WHERE id=?", (n,)).fetchone()[0]
    first = salt(2)
    assert len(first) == 16
    assert c.delete("/api/networks/2", headers=h).status_code == 204
    assert _new(c, h, vlan_id=5, segment_ip="192.168.50.1").json()["id"] == 2
    assert salt(2) != first and len(salt(2)) == 16


def test_access_put_rerenders_gateway(api):
    c, h, state = api
    assert _new(c, h).status_code == 201
    before = state.net.applied[-1]
    assert 'iifname "eth0.3" drop' in before                       # off the gateway
    assert 'iifname "eth0.2" oifname "eth0.3" ct direction original drop' in before
    body = {"rows": [[1, "lan"], [1, "2"], [2, "lan"]], "gateway": {"1": True, "2": True}}
    r = c.put("/api/networks/access", json=body, headers=h)
    assert r.status_code == 200, r.text
    assert sorted(map(tuple, r.json()["rows"])) == [(1, "2"), (1, "lan"), (2, "lan")]
    after = state.net.applied[-1]
    assert 'iifname "eth0.3" drop' not in after
    assert 'oifname "eth0.3" ct direction original drop' not in after
    assert c.put("/api/networks/access", json={"rows": [[2, "9"]], "gateway": {}},
                 headers=h).status_code == 422


def test_delete_network_1_refused(api):
    c, h, _ = api
    assert c.delete("/api/networks/1", headers=h).status_code == 400
    assert c.delete("/api/networks/7", headers=h).status_code == 404


def test_create_reapplies_every_networks_xray(api, monkeypatch):
    """Each network's xray config names what it may not reach; a new segment changes that."""
    from pi_gw_panel.api import networks
    c, h, _ = api
    seen = []
    monkeypatch.setattr(networks, "reapply_active_node", lambda st: seen.append(st.store.net_id))
    assert _new(c, h).status_code == 201
    assert sorted(seen) == [1, 2]
    seen.clear()
    assert c.patch("/api/networks/2", json={"segment_ip": "192.168.21.1"},
                   headers=h).status_code == 200
    assert sorted(seen) == [1, 2]


def test_patch_validates_before_writing(api):
    c, h, state = api
    assert _new(c, h, gateway_access=True).status_code == 201
    r = c.patch("/api/networks/2", json={"gateway_access": False, "segment_ip": "bad"}, headers=h)
    assert r.status_code == 422
    assert state.network(2).store.gateway_access() is True


def test_delete_refused_when_the_host_keeps_the_segment(api, monkeypatch):
    from pi_gw_panel.net_control import provision
    c, h, state = api
    assert _new(c, h).status_code == 201
    monkeypatch.setattr(provision, "retire_network", lambda st, n: ["eth0.3 still present"])
    r = c.delete("/api/networks/2", headers=h)
    assert r.status_code == 409 and "eth0.3" in r.text
    assert [n["id"] for n in c.get("/api/networks").json()] == [1, 2]
    assert state.network(2).store.get_setting("segment_iface") == "eth0.3"


def test_replace_access_is_atomic(api):
    import sqlite3
    c, h, state = api
    with pytest.raises(sqlite3.IntegrityError):
        state.store.replace_access([(9, "lan"), (1, "lan")], {})   # network 9 does not exist
    assert (1, "lan") in {tuple(r) for r in state.store.transaction().execute(
        "SELECT src, dst FROM network_access").fetchall()}


def test_lan_access_edit_reapplies_every_networks_xray(api, monkeypatch):
    from pi_gw_panel.api import networks
    c, h, _ = api
    assert _new(c, h).status_code == 201
    seen = []
    monkeypatch.setattr(networks, "reapply_active_node", lambda st: seen.append(st.store.net_id))
    assert c.put("/api/network", json={"lan_access_enabled": False}, headers=h).status_code == 200
    assert sorted(seen) == [1, 2]


def test_access_refuses_to_cut_off_the_requesters_own_gateway(api):
    from fastapi import HTTPException

    from pi_gw_panel.api import networks
    from pi_gw_panel.api.schemas import AccessIO
    c, h, state = api
    assert _new(c, h, gateway_access=True).status_code == 201
    body = AccessIO(rows=[], gateway={1: True, 2: False})
    with pytest.raises(HTTPException) as exc:
        networks._put_access(state, body, client_ip="192.168.20.55")
    assert exc.value.status_code == 409
    assert state.network(2).store.gateway_access() is True
    networks._put_access(state, body, client_ip="192.168.1.10")      # from the home LAN: fine
    assert state.network(2).store.gateway_access() is False
