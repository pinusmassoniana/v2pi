from pi_gw_panel.net_control.plan import NetPlan
from pi_gw_panel.net_control.render import render_dnsmasq, render_nft, render_nft6


def _plan(net_id=1, iface="eth0.2", ip="192.168.10.2", **kw):
    k = net_id - 1
    base = dict(
        tproxy_port=52345 + 10 * k, fwmark=0x40 + k, egress_mark=0x80, table=100 + k,
        segment_iface=iface, segment_ip=ip,
        dhcp_start=ip.rsplit(".", 1)[0] + ".30", dhcp_end=ip.rsplit(".", 1)[0] + ".200",
        dhcp_lease="12h", client_dns="1.1.1.1", tproxy_port6=52346 + 10 * k,
        mgmt_iface="eth0", mgmt_ip="192.168.1.120", net_id=net_id)
    base.update(kw)
    return NetPlan(**base)


def _two(peer_kw=None, **kw):
    peer = _plan(2, "eth0.3", "192.168.20.2", **(peer_kw or {}))
    return _plan(1, peers=(peer,), **kw)


def test_no_peers_render_is_unchanged():
    single = _plan(lan_access=True, kill_switch=True)
    assert "ct state" not in render_nft(single)
    assert "chain input" not in render_nft(single)
    assert "set:n" not in render_dnsmasq(single)


def test_peer_gets_own_tproxy_and_mark():
    text = render_nft(_two())
    assert 'iifname "eth0.2" meta l4proto { tcp, udp } meta mark set 0x40 tproxy ip to :52345 accept' in text
    assert 'iifname "eth0.3" meta l4proto { tcp, udp } meta mark set 0x41 tproxy ip to :52355 accept' in text
    assert text.count("meta mark 0x80 return") == 1


def test_peer_tunnel_down_has_no_tproxy():
    text = render_nft(_two({"tunnel_up": False}))
    assert ":52355" not in text and ":52345" in text
    # network 1 down (guard render) while the peer is up keeps the peer's redirect
    guard = render_nft(_two(), tunnel_up=False)
    assert ":52345" not in guard and ":52355" in guard


def test_access_pairs_render_drops_only_for_denied_directions():
    text = render_nft(_two({"access": frozenset()}, access=frozenset({"2"})))
    assert 'iifname "eth0.3" oifname "eth0.2" ct direction original drop' in text
    assert 'oifname "eth0.3" ct direction original drop' not in text
    # no established-accept ahead of the drops: a flow opened before the policy changed (ESP,
    # GRE, ICMP — anything conntrack keeps) must not outlive it; replies pass by direction
    fwd = text[text.index("chain forward"):]
    assert "established" not in fwd[:fwd.index("}")]


def test_lan_denied_peer_gets_lan_drop_and_no_masquerade():
    text = render_nft(_two({"access": frozenset()}, access=frozenset({"lan"}), lan_access=True))
    assert 'iifname "eth0.3" ip daddr 192.168.1.0/24 ct direction original drop' in text
    assert 'iifname "eth0.2" ip daddr 192.168.1.0/24' not in text
    assert "ip saddr 192.168.10.0/24 ip daddr 192.168.1.0/24" in text
    assert "ip saddr 192.168.20.0/24" not in text


def test_gateway_access_off_renders_input_chain():
    text = render_nft(_two({"gateway_access": False}))
    chain = text[text.index("chain input"):]
    assert "type filter hook input priority filter; policy accept;" in chain
    assert 'iifname "eth0.3" meta mark 0x41 accept' in chain
    assert 'iifname "eth0.3" udp dport { 53, 67 } accept' in chain
    assert chain.rstrip().split("\n").count('        iifname "eth0.3" drop') == 1
    assert 'iifname "eth0.2" drop' not in chain
    v6 = render_nft6(_two({"gateway_access": False}))
    assert 'iifname "eth0.3" udp dport 547 accept' in v6 and 'iifname "eth0.3" drop' in v6


def test_dnsmasq_tags_each_segment():
    text = render_dnsmasq(_two(reservations=(("aa:bb:cc:dd:ee:01", "192.168.20.50", "tv"),),
                               peer_kw={"reservations": (("aa:bb:cc:dd:ee:01", "192.168.20.50", "tv"),)}))
    assert "interface=eth0.2\n" in text and "interface=eth0.3\n" in text
    assert "dhcp-range=set:n1,192.168.10.30,192.168.10.200,12h" in text
    assert "dhcp-range=set:n2,192.168.20.30,192.168.20.200,12h" in text
    assert "dhcp-option=tag:n2,3,192.168.20.2" in text
    assert text.count("dhcp-host=aa:bb:cc:dd:ee:01,192.168.20.50,tv") == 1


import pytest
from conftest import _build_dryrun_state

from pi_gw_panel.db import connect, init_schema


@pytest.fixture
def gw(settings, stub_xray):
    conn = connect(settings.db_path)
    init_schema(conn)
    conn.execute("INSERT INTO networks(id, name, vlan_id, iface) VALUES(2, 'B', 3, 'eth0.3')")
    conn.close()
    state = _build_dryrun_state(settings, stub_xray)
    v2 = state.network(2)
    v2.store.set_setting("segment_iface", "eth0.3")
    v2.store.set_setting("segment_ip", "192.168.20.2")
    v2.store.set_setting("dhcp_start", "192.168.20.30")
    v2.store.set_setting("dhcp_end", "192.168.20.200")
    yield state
    for nid in state.network_ids():
        state.network(nid).supervisor.stop()
    state.close()


def test_lan_access_setting_mirrors_matrix(gw):
    rows = lambda: {tuple(r) for r in gw.store.transaction().execute(
        "SELECT src, dst FROM network_access").fetchall()}
    assert (1, "lan") in rows()
    gw.store.set_setting("lan_access_enabled", "0")
    assert (1, "lan") not in rows()
    gw.network(2).store.set_setting("lan_access_enabled", "1")
    assert (2, "lan") in rows()


def test_from_store_reads_matrix_and_gateway_flag(gw):
    from pi_gw_panel.net_control.plan import NetPlan
    gw.store.transaction().execute("INSERT INTO network_access(src, dst) VALUES(1, '2')")
    p1 = NetPlan.from_store(gw.store, gw.settings)
    p2 = NetPlan.from_store(gw.network(2).store, gw.network(2).settings)
    assert p1.access == frozenset({"lan", "2"}) and p1.lan_access and p1.gateway_access
    assert p2.access == frozenset() and not p2.lan_access and not p2.gateway_access
    assert (p2.net_id, p2.segment_iface, p2.tproxy_port) == (2, "eth0.3", 52355)


def test_peer_plans_follow_intent_and_skip_unaddressed(gw, settings):
    from pi_gw_panel.net_control.plan import peer_plans
    assert [p.tunnel_up for p in peer_plans(settings, gw.store)] == [False]
    gw.network(2).store.set_setting("active_node_id", "5")
    assert [p.tunnel_up for p in peer_plans(settings, gw.store)] == [True]
    gw.network(2).store.set_setting("segment_ip", "")
    assert peer_plans(settings, gw.store) == ()


def test_net2_apply_installs_the_gateway_ruleset(gw):
    from pi_gw_panel.controller import apply_net
    v2 = gw.network(2)
    v2.store.set_setting("active_node_id", "5")
    res = apply_net(v2.settings, v2.net, v2.store)
    assert res.ok, res.error
    assert "tproxy ip to :52355" in gw.net.applied[-1]
    assert 'iifname "eth0.3" drop' in gw.net.applied[-1]       # off the gateway by default


def test_net2_connect_tunnels_before_its_active_node_is_recorded(gw):
    """apply_node calls apply_net BEFORE it writes active_node_id: the render must take the
    peer as up from the call itself, or a fresh connect leaves the network held closed."""
    from pi_gw_panel.controller import apply_net
    v2 = gw.network(2)
    assert not v2.store.get_setting("active_node_id")
    res = apply_net(v2.settings, v2.net, v2.store)
    assert res.ok, res.error
    assert "tproxy ip to :52355" in gw.net.applied[-1]


def test_net2_disconnect_drops_its_tproxy_before_active_node_is_cleared(gw):
    """The disconnect route calls stop_net BEFORE it clears active_node_id: the peer must
    render down, not keep tproxy pointing at the xray being stopped."""
    from pi_gw_panel.controller import stop_net
    v2 = gw.network(2)
    v2.store.set_setting("active_node_id", "5")
    res = stop_net(v2.settings, v2.net, v2.store)
    assert res.ok, res.error
    assert ":52355" not in gw.net.applied[-1]


def test_sync_net_plan_keeps_peers_when_net1_is_down(gw):
    """Kill-switch off and network 1 disconnected is a teardown — but a teardown would wipe the
    other networks' rules too, so the gateway gets the guard (peers as they are) instead."""
    from pi_gw_panel.controller import sync_net_plan
    from pi_gw_panel.net_control.plan import NetPlan
    gw.store.set_setting("kill_switch_enabled", "0")
    gw.network(2).store.set_setting("active_node_id", "5")
    res = sync_net_plan(gw, NetPlan.from_store(gw.store, gw.settings))
    assert res.ok, res.error
    assert gw.net.applied and "tproxy ip to :52355" in gw.net.applied[-1]


def test_unreadable_peers_fail_the_stop_instead_of_tearing_down(gw, monkeypatch):
    from pi_gw_panel import controller
    gw.store.set_setting("kill_switch_enabled", "0")
    gw.net.applied.append("previous ruleset")

    def boom(*a, **k):
        raise RuntimeError("db locked")
    monkeypatch.setattr(controller, "peer_plans", boom)
    res = controller.stop_net(gw.settings, gw.net, gw.store)
    assert not res.ok and "db locked" in res.error
    assert gw.net.applied == ["previous ruleset"]


def test_net2_change_keeps_net1_down_after_xray_stop(gw):
    """Network 1 was stopped with its active node kept (POST /xray/stop): a network 2 apply
    must not put network 1's tproxy back on the host pointing at an xray that isn't there."""
    from pi_gw_panel.controller import apply_net, stop_net
    gw.store.set_setting("active_node_id", "5")
    assert stop_net(gw.settings, gw.net, gw.store).ok
    v2 = gw.network(2)
    v2.store.set_setting("active_node_id", "5")
    assert apply_net(v2.settings, v2.net, v2.store).ok
    assert ":52355" in gw.net.applied[-1] and ":52345" not in gw.net.applied[-1]


def test_gateway_access_off_drops_dnat_forwards():
    """Docker-published ports are DNAT'd on the Pi and FORWARDed, never seen by the input hook."""
    for text in (render_nft(_two({"gateway_access": False})),
                 render_nft6(_two({"gateway_access": False}))):
        fwd = text[text.index("chain forward"):]
        assert 'iifname "eth0.3" ct status dnat drop' in fwd
        assert 'iifname "eth0.2" ct status dnat drop' not in fwd


def test_v6_has_matrix_and_lan_drops():
    text = render_nft6(_two({"access": frozenset(), "ipv6_enabled": True},
                            access=frozenset({"lan", "2"}), ipv6_enabled=True))
    assert 'iifname "eth0.3" oifname "eth0.2" ct direction original drop' in text
    assert 'oifname "eth0.3" ct direction original drop' not in text
    assert 'iifname "eth0.3" oifname "eth0" ip6 daddr fc00::/7 ct direction original drop' in text
    assert 'iifname "eth0.3" oifname "eth0.2" ip6' not in text   # an allowed peer's ULA stays reachable
    assert 'iifname "eth0.2" ip6 daddr fc00::/7' not in text
    fwd = text[text.index("chain forward"):]
    assert "established" not in fwd[:fwd.index("}")]


def _client_block(cfg):
    """The block rule for the tproxy inbounds' private destinations, and its position."""
    rules = cfg["routing"]["rules"]
    private = next(i for i, r in enumerate(rules) if r.get("ip") == ["geoip:private"])
    hits = [(i, r) for i, r in enumerate(rules) if r.get("outboundTag") == "block"
            and "tproxy-in" in r.get("inboundTag", ()) and "127.0.0.0/8" not in r.get("ip", ())]
    return hits, private


def test_xray_blocks_what_the_matrix_denies(gw):
    """xray sniffs names and dials them itself, so a name resolving to a denied network, the LAN
    or the Pi leaves from the Pi — past every forward rule. The config must block it too."""
    from pi_gw_panel.controller import build_node_config
    from pi_gw_panel.models import Node
    node = Node(id=1, name="n", address="1.2.3.4", port=443, uuid="u")
    v2 = gw.network(2)
    # network 2 is off the gateway and allowed nowhere: the Pi, then every private range
    rules = _client_rules(build_node_config(node, v2.settings, v2.store))
    assert [tag for tag, _ in rules] == ["block", "block"]
    assert "192.168.1.120/32" in rules[0][1] and "192.168.20.2/32" in rules[0][1]   # the Pi
    assert "192.168.0.0/16" in rules[1][1]                 # network 1 and the LAN with it
    # network 1: LAN and gateway allowed, network 2 denied by default
    hits, _ = _client_block(build_node_config(node, gw.settings, gw.store))
    assert hits[0][1]["ip"] == ["192.168.20.0/24"]
    gw.store.transaction().execute("INSERT INTO network_access(src, dst) VALUES(1, '2')")
    assert _client_block(build_node_config(node, gw.settings, gw.store))[0] == []


def _client_rules(cfg):
    """The tproxy inbounds' rules ahead of geoip:private, minus the loopback block."""
    rules = cfg["routing"]["rules"]
    private = next(i for i, r in enumerate(rules) if r.get("ip") == ["geoip:private"])
    return [(r["outboundTag"], r["ip"]) for r in rules[:private]
            if "tproxy-in" in r.get("inboundTag", ()) and "127.0.0.0/8" not in r.get("ip", ())]


def test_gateway_off_network_reaches_no_private_address_but_what_it_is_allowed(gw):
    """Not just the Pi's known addresses: its Tailscale and Docker-bridge ones too, so every
    private and CGNAT range is blocked behind the destinations the network may reach."""
    from pi_gw_panel.controller import build_node_config
    from pi_gw_panel.models import Node
    node = Node(id=1, name="n", address="1.2.3.4", port=443, uuid="u")
    v2 = gw.network(2)
    gw.store.transaction().execute("INSERT INTO network_access(src, dst) VALUES(2, 'lan')")
    rules = _client_rules(build_node_config(node, v2.settings, v2.store))
    assert [tag for tag, _ in rules] == ["block", "direct", "block"]
    assert "192.168.1.120/32" in rules[0][1]                 # the Pi first, even inside the LAN
    assert rules[1][1] == ["192.168.1.0/24"]
    assert {"100.64.0.0/10", "172.16.0.0/12", "10.0.0.0/8", "192.168.0.0/16"} <= set(rules[2][1])
