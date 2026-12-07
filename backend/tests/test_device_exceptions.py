"""Per-device exceptions on a pinned device: direct TCP destinations that skip the tunnel, and
domains the device is answered A records only for."""
from dataclasses import replace

from conftest import _client, _login
from pi_gw_panel.config import Settings
from pi_gw_panel.models import Node
from pi_gw_panel.net_control.linux import _forward_accepts
from pi_gw_panel.net_control.plan import NetPlan
from pi_gw_panel.net_control.render import parse_a_only, parse_direct, render_nft, render_nft6
from pi_gw_panel.xray_config.builder import build_config

MAC, IP = "02:00:00:00:00:21", "192.168.10.40"
DIRECT = (("192.168.10.40", "203.0.113.10", 443), ("192.168.10.40", "198.51.100.87", 443))


def _plan(**over):
    return replace(NetPlan.from_settings(Settings()), direct=DIRECT, **over)


def test_parsing_is_canonical_and_refuses_what_is_not_a_public_ipv4_destination():
    assert parse_direct([" 203.0.113.10:443", "203.0.113.10:443"]) == (["203.0.113.10:443"], None)
    for bad in ("203.0.113.10", "203.0.113.10:0", "192.168.1.5:443", "[2001:db8::1]:443",
                "192.0.2.4:443 } accept", "x:443"):
        assert parse_direct([bad])[1], bad
    assert parse_a_only(["EXAMPLE.com."]) == (["example.com"], None)
    assert parse_a_only(["example.com; drop"])[1]
    assert parse_direct([f"1.2.3.{i}:443" for i in range(9)])[1]      # at most 8


def test_single_network_render_skips_the_tunnel_lets_it_out_and_masquerades_it():
    text = render_nft(_plan(kill_switch=True))
    lines = text.splitlines()
    match = "ip saddr 192.168.10.40 ip daddr 203.0.113.10 tcp dport 443"
    ret = next(i for i, l in enumerate(lines) if match in l and l.endswith("return"))
    tproxy = next(i for i, l in enumerate(lines) if "tproxy ip to" in l)
    assert ret < tproxy
    acc = next(i for i, l in enumerate(lines) if match in l and l.endswith("accept"))
    drop = next(i for i, l in enumerate(lines) if "daddr != " in l and l.endswith("drop"))
    assert acc < drop                                   # ahead of the kill-switch
    assert any(match in l and "masquerade" in l and 'oifname "' in l for l in lines)
    # Without exceptions the ruleset is what it always was.
    plain = NetPlan.from_settings(Settings())
    assert "masquerade" not in render_nft(replace(plain, lan_access=False))


def test_gateway_render_scopes_the_exception_to_the_devices_own_segment():
    text = render_nft(_plan(gateway_access=False))
    assert 'ip saddr 192.168.10.40 ip daddr 198.51.100.87 tcp dport 443 return' in text
    outside = render_nft(_plan(gateway_access=False, segment_ip="192.168.11.2"))
    assert "198.51.100.87" not in outside


def test_docker_user_accepts_only_the_named_paths():
    rules = _forward_accepts(_plan(lan_access=False), "192.168.1.0/24")
    plan = _plan()
    assert [plan.segment_iface == r[2] and "-d" in r for r in rules[:2]] == [True, True]
    assert ["203.0.113.10", "443"] == [rules[0][rules[0].index("-d") + 1], rules[0][rules[0].index("--dport") + 1]]
    assert sum("ESTABLISHED,RELATED" in r for r in rules) == 1
    assert _forward_accepts(replace(plan, direct=(), lan_access=False), "192.168.1.0/24") == []


def test_an_a_only_device_has_its_ipv6_dns_refused_by_mac():
    plan = _plan(ipv6_enabled=True, v4_dns=((MAC, IP),))
    for text in (render_nft6(plan), render_nft6(replace(plan, gateway_access=False))):
        lines = text.splitlines()
        ret = next(i for i, l in enumerate(lines) if f"ether saddr {MAC}" in l and l.endswith("return"))
        tproxy = next(i for i, l in enumerate(lines) if "tproxy ip6 to" in l)
        assert ret < tproxy
        assert any(f"ether saddr {MAC}" in l and "th dport 53 reject" in l for l in lines)
    assert "ether saddr" not in render_nft6(replace(plan, v4_dns=()))


def test_xray_answers_the_device_a_records_only_for_its_domains():
    node = Node(id=1, name="n", address="192.0.2.4", port=443, uuid="u", sni="s",
                public_key="PK", short_id="sid")
    cfg = build_config(node, Settings(), a_only_dns=[(IP, ["example.com"])])
    first = cfg["dns"]["servers"][0]
    assert first["domains"] == ["domain:example.com"] and first["queryStrategy"] == "UseIPv4"
    assert first["skipFallback"] is True and first["finalQuery"] is True
    rule = next(r for r in cfg["routing"]["rules"] if r.get("outboundTag") == "dns-a-only")
    assert rule["source"] == [IP] and rule["port"] == 53
    out = next(o for o in cfg["outbounds"] if o["tag"] == "dns-a-only")
    assert out["settings"]["nonIPQuery"] == "reject"
    plain = build_config(node, Settings())
    assert not any(o["tag"] == "dns-a-only" for o in plain["outbounds"])


def test_the_api_stores_validates_and_renders_the_exceptions(settings, stub_xray):
    c = _client(settings, stub_xray)
    h = {"X-CSRF-Token": _login(c)}
    pin = {"mac": MAC, "ip": IP, "name": "macmini"}
    assert c.post("/api/net/reservations", json={**pin, "direct": ["10.0.0.1:443"]},
                  headers=h).status_code == 422
    body = c.post("/api/net/reservations", json=pin, headers=h).json()
    res_id = body["reservations"][0]["id"]
    assert body["reservations"][0]["direct"] == []

    patched = c.patch(f"/api/net/reservations/{res_id}", headers=h,
                      json={"direct": ["203.0.113.10:443", "198.51.100.87:443"], "a_only": ["example.com"]})
    assert patched.status_code == 200, patched.json()
    row = patched.json()["reservations"][0]
    assert (row["name"], row["direct"], row["a_only"]) == (
        "macmini", ["203.0.113.10:443", "198.51.100.87:443"], ["example.com"])
    assert "ip daddr 203.0.113.10 tcp dport 443 accept" in c.app.state.app_state.net.applied[-1]
    # A rename alone keeps the exceptions.
    renamed = c.patch(f"/api/net/reservations/{res_id}", json={"name": "mini"}, headers=h).json()
    assert renamed["reservations"][0]["a_only"] == ["example.com"]
    assert c.patch(f"/api/net/reservations/{res_id}", json={"a_only": ["bad domain"]},
                   headers=h).status_code == 422
