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
