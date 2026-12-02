from pi_gw_panel.config import NET_SETTING_KEYS, NETWORK_KEYS


def test_network_keys_cover_segment_and_failover():
    assert set(NET_SETTING_KEYS) <= NETWORK_KEYS
    assert "active_node_id" in NETWORK_KEYS
    assert "failover_order" in NETWORK_KEYS
    for key in ("auth_username", "session_epoch", "manage_segment", "health_interval"):
        assert key not in NETWORK_KEYS


import pytest

from pi_gw_panel.db import connect, init_schema
from pi_gw_panel.models import RoutingRule
from pi_gw_panel.nodes.store import NodeStore


@pytest.fixture
def two_nets(tmp_path):
    conn = connect(str(tmp_path / "n.sqlite"))
    init_schema(conn)
    conn.execute("INSERT INTO networks(id, name, vlan_id) VALUES(2, 'Unlimited', 3)")
    s1 = NodeStore(conn)
    return s1, s1.scoped(2)


def test_scoped_stores_isolate_network_keys(two_nets):
    s1, s2 = two_nets
    assert (s1.net_id, s2.net_id) == (1, 2)
    s1.set_setting("active_node_id", "5")
    s2.set_setting("active_node_id", "9")
    assert s1.get_setting("active_node_id") == "5"
    assert s2.get_setting("active_node_id") == "9"
    s2.set_setting("auth_username", "admin")
    assert s1.get_setting("auth_username") == "admin"
    m2 = s2.get_settings_map()
    assert m2["active_node_id"] == "9" and m2["auth_username"] == "admin"
    assert s1.get_settings_map()["active_node_id"] == "5"


def test_routing_and_traffic_are_per_network(two_nets):
    s1, s2 = two_nets
    rule = lambda v: RoutingRule(id=None, position=0, type="domain", value=v, action="direct")
    s1.replace_routing([rule("a")])
    s2.replace_routing([rule("b"), rule("c")])
    assert [r.value for r in s1.get_routing()] == ["a"]
    assert [(r.position, r.value) for r in s2.get_routing()] == [(0, "b"), (1, "c")]
    s1.add_traffic_minute(100, 1, 1)
    s2.add_traffic_minute(100, 5, 7)
    assert s1.traffic_total(0) == {"up_bytes": 1, "down_bytes": 1}
    assert s2.traffic_total(0) == {"up_bytes": 5, "down_bytes": 7}
    assert [m["up_bytes"] for m in s2.traffic_minutes(0)] == [5]
    assert [d["up_bytes"] for d in s1.traffic_days(0)] == [1]
