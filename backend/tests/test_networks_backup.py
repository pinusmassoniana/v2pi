import pytest
from conftest import _build_dryrun_state

from pi_gw_panel.backup import BACKUP_SCHEMA, export_state, import_state
from pi_gw_panel.db import connect, init_schema
from pi_gw_panel.models import Node, RoutingRule, Subscription


@pytest.fixture
def state2(settings, stub_xray):
    conn = connect(settings.db_path)
    init_schema(conn)
    conn.execute("INSERT INTO networks(id, name, accent, vlan_id, iface, gateway_access, hwid_salt)"
                 " VALUES(2, 'IoT', 'g3', 3, 'eth0.3', 0, 'abcdabcdabcdabcd')")
    conn.close()
    state = _build_dryrun_state(settings, stub_xray)
    v2 = state.network(2).store
    for k, v in (("segment_iface", "eth0.3"), ("segment_ip", "192.168.20.1"),
                 ("dhcp_start", "192.168.20.30"), ("dhcp_end", "192.168.20.200"),
                 ("kill_switch_enabled", "0"), ("active_node_id", "1"),
                 ("managed_segment_link", "eth0.3")):
        v2.set_setting(k, v)
    v2.replace_routing([RoutingRule(id=None, position=0, type="domain", value="tv.example",
                                    action="direct")])
    state.store.set_access(2, "lan", True)
    sid = state.store.add_subscription(Subscription(id=None, name="s", url="https://1.2.3.4/s",
                                                    per_network=True))
    state.store.set_sub_network(sid, 2, enabled=False, injection=None, fetch_via="direct")
    state.store.add_node(Node(id=None, name="a", address="1.1.1.1", port=443, uuid="u",
                              subscription_id=sid, network_id=2))
    yield state
    state.close()


def test_backup_v4_round_trips_networks(state2):
    doc = export_state(state2.store)
    assert doc["schema_version"] == BACKUP_SCHEMA == 4
    two = next(n for n in doc["networks"] if n["id"] == 2)
    assert (two["name"], two["vlan_id"], two["gateway_access"]) == ("IoT", 3, False)
    assert two["settings"]["segment_ip"] == "192.168.20.1"
    assert "active_node_id" not in two["settings"] and "managed_segment_link" not in two["settings"]
    store = state2.store
    store.delete_network(2)
    import_state(store, doc)
    assert store.network_ids() == [1, 2]
    v2 = store.scoped(2)
    assert v2.get_setting("segment_ip") == "192.168.20.1"
    assert v2.get_setting("kill_switch_enabled") == "0"
    assert [r.value for r in v2.get_routing()] == ["tv.example"]
    assert "lan" in store.get_access(2)
    sub = store.list_subscriptions()[0]
    assert sub.per_network and store.get_sub_networks(sub.id)[2]["fetch_via"] == "direct"
    assert [n.network_id for n in store.list_nodes()] == [2]


def test_schema3_document_restores_network_1_and_keeps_the_others(state2):
    doc = export_state(state2.store)
    doc["schema_version"] = 3
    for key in ("networks", "access"):
        doc.pop(key, None)
    doc["nodes"] = [{k: v for k, v in n.items() if k != "network_id"}
                    for n in doc["nodes"] if n.get("network_id") is None]
    doc["subscriptions"] = [{k: v for k, v in s.items() if k not in ("per_network", "networks")}
                            for s in doc["subscriptions"]]
    import_state(state2.store, doc)
    assert state2.store.network_ids() == [1, 2]
    assert state2.store.scoped(2).get_setting("segment_ip") == "192.168.20.1"


def test_restore_refuses_to_drop_or_move_a_network(state2):
    doc = export_state(state2.store)
    without = dict(doc, networks=[n for n in doc["networks"] if n["id"] != 2],
                   access=[r for r in doc["access"] if r[0] != 2 and r[1] != "2"],
                   nodes=[n for n in doc["nodes"] if n["network_id"] != 2],
                   subscriptions=[dict(s, networks=[]) for s in doc["subscriptions"]])
    with pytest.raises(ValueError, match="no network 2"):
        import_state(state2.store, without)
    moved = dict(doc, networks=[dict(n, vlan_id=4, iface="eth0.4",
                                     settings={**n["settings"], "segment_iface": "eth0.4"})
                                if n["id"] == 2 else n
                                for n in doc["networks"]])
    with pytest.raises(ValueError, match="another VLAN"):
        import_state(state2.store, moved)
    assert state2.store.network_ids() == [1, 2]


def test_restore_rewrites_an_existing_network_in_place(state2):
    doc = export_state(state2.store)
    v2 = state2.store.scoped(2)
    v2.set_setting("kill_switch_enabled", "1")
    import_state(state2.store, doc)
    assert v2.get_setting("kill_switch_enabled") == "0"
    assert v2.get_setting("managed_segment_link") == "eth0.3"      # the host ledger survives


def test_restore_route_builds_views_for_new_networks(settings, stub_xray):
    from conftest import _login
    from fastapi.testclient import TestClient

    from pi_gw_panel.app import create_app
    state = _build_dryrun_state(settings, stub_xray)
    doc = export_state(state.store)
    doc["networks"].append({"id": 2, "name": "IoT", "accent": "g3", "vlan_id": 3,
                            "iface": "eth0.3", "gateway_access": False,
                            "hwid_salt": "abcdabcdabcdabcd",
                            "settings": {"segment_iface": "eth0.3", "segment_ip": "192.168.20.1"},
                            "routing": {"rules": [], "default_action": "proxy"}})
    app = create_app(settings, state=state)
    with TestClient(app) as c:
        h = {"X-CSRF-Token": _login(c)}
        r = c.post("/api/restore", json=doc, headers=h)
        assert r.status_code == 200, r.text
        assert state.network_ids() == [1, 2]
        assert 2 in app.state.network_components


@pytest.mark.parametrize("mutate, match", [
    (lambda n: n["settings"].update(dhcp_lease="12h\ndhcp-script=/x"), "dhcp_lease"),
    (lambda n: n["settings"].update(segment_ip="not-an-ip"), "segment_ip"),
    (lambda n: n["settings"].update(segment_iface="eth0.9"), "segment_iface"),
    (lambda n: n["settings"].update(default_profile_id="999"), "profile"),
    (lambda n: n["settings"].update(segment_ip="192.168.10.7"), "segment"),
    (lambda n: n.update(vlan_id=2, iface="eth0.2"), "VLAN"),
])
def test_backup_checks_every_networks_settings(state2, mutate, match):
    from pi_gw_panel.backup import validate_document
    doc = export_state(state2.store)
    doc["settings"].update(segment_ip="192.168.10.1", segment_iface="eth0.2")
    two = next(n for n in doc["networks"] if n["id"] == 2)
    mutate(two)
    with pytest.raises(ValueError, match=match):
        validate_document(dict(doc), state2.settings)


def test_backup_refuses_a_self_access_row(state2):
    from pi_gw_panel.backup import validate_document
    doc = export_state(state2.store)
    with pytest.raises(ValueError, match="itself"):
        validate_document(dict(doc, access=[*doc["access"], [2, "2"]]), state2.settings)


def test_restore_route_reports_a_network_mismatch_as_409(settings, stub_xray, state2):
    from conftest import _login
    from fastapi.testclient import TestClient

    from pi_gw_panel.app import create_app
    doc = export_state(state2.store)
    doc = dict(doc, networks=[n for n in doc["networks"] if n["id"] != 2],
               access=[r for r in doc["access"] if r[0] != 2 and r[1] != "2"],
               nodes=[n for n in doc["nodes"] if n["network_id"] != 2],
               subscriptions=[dict(s, networks=[]) for s in doc["subscriptions"]])
    with TestClient(create_app(settings, state=state2)) as c:
        h = {"X-CSRF-Token": _login(c)}
        r = c.post("/api/restore", json=doc, headers=h)
        assert r.status_code == 409 and "delete it" in r.text
