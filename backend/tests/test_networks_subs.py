import pytest
from conftest import _build_dryrun_state

from pi_gw_panel.db import connect, init_schema
from pi_gw_panel.models import Node, Subscription
from pi_gw_panel.subs import service


@pytest.fixture
def state2(settings, stub_xray):
    conn = connect(settings.db_path)
    init_schema(conn)
    conn.execute("INSERT INTO networks(id, name, vlan_id) VALUES(2, 'B', 3)")
    conn.close()
    state = _build_dryrun_state(settings, stub_xray)
    yield state
    state.close()


def _node(sid, name, address, **kw):
    return Node(id=None, name=name, address=address, port=443, uuid="u-" + name,
                subscription_id=sid, **kw)


def _refresh(monkeypatch, state, sid, parsed, calls):
    monkeypatch.setattr(service, "fetch", lambda *a, **k: ("body", "direct", {}))
    monkeypatch.setattr(service, "parse_subscription", lambda body, limit=None, skipped=None: parsed)
    monkeypatch.setattr(service, "apply_node",
                        lambda node, settings, *a, **k: calls.append((node.id, settings.net_id)))
    return service.refresh(state, state.store.get_subscription(sid))


def test_refresh_keeps_every_networks_active_node(monkeypatch, state2):
    store = state2.store
    sid = store.add_subscription(Subscription(id=None, name="s", url="https://1.2.3.4/s"))
    a = store.add_node(_node(sid, "a", "1.1.1.1"))
    b = store.add_node(_node(sid, "b", "2.2.2.2"))
    store.set_setting("active_node_id", str(a))
    state2.network(2).store.set_setting("active_node_id", str(b))
    res = _refresh(monkeypatch, state2, sid,
                   [_node(None, "a", "1.1.1.1"), _node(None, "c", "3.3.3.3")], [])
    assert res["ok"], res
    kept = store.get_node(b)
    assert kept is not None and kept.stale      # network 2's live node survives, marked stale


def test_refresh_reapplies_every_network_on_the_changed_active(monkeypatch, state2):
    store = state2.store
    sid = store.add_subscription(Subscription(id=None, name="s", url="https://1.2.3.4/s"))
    a = store.add_node(_node(sid, "a", "1.1.1.1", sni="old.example"))
    for st in (state2, state2.network(2)):
        st.store.set_setting("active_node_id", str(a))
    calls = []
    res = _refresh(monkeypatch, state2, sid, [_node(None, "a", "1.1.1.1", sni="old.example",
                                                    public_key="rotated")], calls)
    assert res["ok"], res
    assert sorted(calls) == [(a, 1), (a, 2)]


def _per_net_env(monkeypatch, state, parsed):
    seen, applied = [], []
    monkeypatch.setattr(service, "fetch", lambda url, inj, tokens, proxy=None:
                        seen.append((tokens["hwid16"], proxy)) or ("body", "direct", {}))
    monkeypatch.setattr(service, "parse_subscription", lambda body, limit=None, skipped=None: parsed())

    def apply(node, settings, sup, net, store=None, **k):
        applied.append((node.id, settings.net_id))
        store.set_setting("active_node_id", str(node.id))
    monkeypatch.setattr(service, "apply_node", apply)
    return seen, applied


def test_per_network_fetch_has_own_hwid_and_node_list(monkeypatch, state2):
    from pi_gw_panel.subs.inject import host_tokens
    store = state2.store
    sid = store.add_subscription(Subscription(id=None, name="s", url="https://1.2.3.4/s",
                                              per_network=True))
    store.set_sub_network(sid, 2, enabled=True, injection=None, fetch_via="direct")
    seen, _ = _per_net_env(monkeypatch, state2, lambda: [_node(None, "a", "1.1.1.1")])
    res = service.refresh(state2, store.get_subscription(sid))
    assert res["ok"], res
    assert [n.network_id for n in store.list_nodes_for_sub(sid)] == [1, 2]
    hwid1, hwid2 = seen[0][0], seen[1][0]
    assert hwid1 == host_tokens(service.machine_id(), app_secret=getattr(
        state2.settings, "session_secret", ""), subscription_id=sid)["hwid16"]   # unchanged
    assert hwid2 != hwid1
    assert seen[1][1] is None                              # fetch_via=direct


def test_toggling_per_network_follows_the_active_node(monkeypatch, state2):
    store = state2.store
    sid = store.add_subscription(Subscription(id=None, name="s", url="https://1.2.3.4/s"))
    shared = store.add_node(_node(sid, "a", "1.1.1.1"))
    for st in (state2, state2.network(2)):
        st.store.set_setting("active_node_id", str(shared))
    _, applied = _per_net_env(monkeypatch, state2, lambda: [_node(None, "a", "1.1.1.1")])
    sub = store.get_subscription(sid)
    sub.per_network = True
    store.update_subscription(sub)
    assert service.refresh(state2, store.get_subscription(sid))["ok"]
    variants = {n.network_id: n.id for n in store.list_nodes_for_sub(sid)}
    assert set(variants) == {1, 2}                         # the shared row is gone
    assert sorted(applied) == [(variants[1], 1), (variants[2], 2)]
    assert state2.network(2).store.get_setting("active_node_id") == str(variants[2])
    sub.per_network = False
    store.update_subscription(sub)
    assert service.refresh(state2, store.get_subscription(sid))["ok"]
    rows = store.list_nodes_for_sub(sid)
    assert [n.network_id for n in rows] == [None]
    assert state2.store.get_setting("active_node_id") == str(rows[0].id)
    assert state2.network(2).store.get_setting("active_node_id") == str(rows[0].id)


def test_connect_refuses_another_networks_copy(settings, stub_xray):
    from conftest import _login
    from fastapi.testclient import TestClient

    from pi_gw_panel.app import create_app
    conn = connect(settings.db_path)
    init_schema(conn)
    conn.execute("INSERT INTO networks(id, name, vlan_id) VALUES(2, 'B', 3)")
    conn.close()
    state = _build_dryrun_state(settings, stub_xray)
    nid = state.store.add_node(Node(id=None, name="a", address="1.1.1.1", port=443, uuid="u",
                                    network_id=2))
    with TestClient(create_app(settings, state=state)) as c:
        h = {"X-CSRF-Token": _login(c)}
        assert c.post(f"/api/nodes/{nid}/apply", headers=h).status_code == 409


def test_subscription_api_carries_per_network_config(settings, stub_xray):
    from conftest import _login
    from fastapi.testclient import TestClient

    from pi_gw_panel.app import create_app
    conn = connect(settings.db_path)
    init_schema(conn)
    conn.execute("INSERT INTO networks(id, name, vlan_id) VALUES(2, 'B', 3)")
    conn.close()
    state = _build_dryrun_state(settings, stub_xray)
    sid = state.store.add_subscription(Subscription(id=None, name="s", url="https://1.2.3.4/s"))
    state.store.add_node(Node(id=None, name="a", address="1.1.1.1", port=443, uuid="u",
                              subscription_id=sid, network_id=2))
    with TestClient(create_app(settings, state=state)) as c:
        h = {"X-CSRF-Token": _login(c)}
        body = {"per_network": True, "networks": [
            {"network_id": 2, "enabled": False, "fetch_via": "direct",
             "injection": {"headers": {"User-Agent": "tv"}}}]}
        out = c.patch(f"/api/subs/{sid}", json=body, headers=h).json()
        assert out["per_network"] is True
        two = next(n for n in out["networks"] if n["network_id"] == 2)
        assert (two["enabled"], two["fetch_via"], two["node_count"]) == (False, "direct", 1)
        assert two["injection"] == {"headers": {"User-Agent": "tv"}}
        assert c.patch(f"/api/subs/{sid}", json={"networks": [{"network_id": 9}]},
                       headers=h).status_code == 422
        assert c.get("/api/nodes").json()[0]["network_id"] == 2
