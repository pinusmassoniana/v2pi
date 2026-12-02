"""Client networks: create, edit and delete them, and the access matrix between them."""
import inspect
import ipaddress
import logging
import os
import secrets
import shutil
import time

import anyio.to_thread
from fastapi import APIRouter, Depends, HTTPException, Request, Response

from pi_gw_panel.api.deps import require_auth, require_csrf
from pi_gw_panel.api.schemas import AccessIO, ClientNetworkIn, ClientNetworkOut, ClientNetworkPatch
from pi_gw_panel.config import MAX_NETWORKS
from pi_gw_panel.controller import apply_lock, reapply_active_node, sync_net
from pi_gw_panel.net_control import provision
from pi_gw_panel.net_control.plan import NetPlan, net24, peer_plans
from pi_gw_panel.state import add_network, remove_network

log = logging.getLogger(__name__)
router = APIRouter(prefix="/api")

# What "copy settings from" carries into a new network (plus the routing rules).
_COPY_KEYS = ("kill_switch_enabled", "dns_intercept", "tailnet_failopen", "cf_tunnel_keep_ip",
              "default_profile_id", "routing_default_action")


# --- background tasks per network (liveness loop + traffic recorder) ---
def start_components(app, view) -> None:
    from pi_gw_panel.health.liveness import LivenessLoop
    # Remote access lives in network 1, so its revocation reconcile does too.
    comps = [c for c in (LivenessLoop(view, reconcile=lambda _state: True), view.recorder) if c]
    for c in comps:
        c.start()
    app.state.network_components[view.store.net_id] = comps


async def stop_components(app, net_id: int) -> None:
    for c in reversed(app.state.network_components.pop(net_id, [])):
        try:
            result = c.stop()
            if inspect.isawaitable(result):
                await result
        except Exception:
            log.warning("network %s: %s did not stop cleanly", net_id, type(c).__name__,
                        exc_info=True)


# --- reading ---
def _plans(root) -> list[NetPlan]:
    return [NetPlan.from_store(root.store, root.settings), *peer_plans(root.settings, root.store)]


def _out(root, row: dict, warning: str = "") -> ClientNetworkOut:
    view = root.network(row["id"])
    plan = NetPlan.from_store(view.store, view.settings)
    active = view.store.get_setting("active_node_id")
    up = bool(active) and view.supervisor.status().get("running")
    return ClientNetworkOut(
        id=row["id"], name=row["name"], accent=row["accent"], vlan_id=row["vlan_id"],
        iface=row["iface"] or plan.segment_iface, gateway_access=view.store.gateway_access(),
        enabled=bool(row["enabled"]), segment_ip=plan.segment_ip, dhcp_start=plan.dhcp_start,
        dhcp_end=plan.dhcp_end, state="connected" if up else "disconnected",
        active_node_id=int(active) if active else None, warning=warning)


def _row(root, net_id: int) -> dict:
    row = next((r for r in root.store.list_networks() if r["id"] == net_id), None)
    if row is None:
        raise HTTPException(404, f"no network {net_id}")
    return row


# --- validation ---
def _segment(root, net_id: int, segment_ip: str, dhcp_start: str | None,
             dhcp_end: str | None) -> tuple[str, str, str]:
    """The segment address and DHCP pool, checked against every other network and the LAN."""
    def bad(msg):
        raise HTTPException(422, msg)
    try:
        addr = ipaddress.IPv4Address(segment_ip)
    except ValueError:
        bad(f"{segment_ip!r} is not an IPv4 address")
    net = ipaddress.IPv4Network(f"{addr}/24", strict=False)
    if addr in (net.network_address, net.broadcast_address):
        bad("the gateway address cannot be the /24's network or broadcast address")
    base = str(net.network_address).rsplit(".", 1)[0]
    pool = []
    for value, default in ((dhcp_start, f"{base}.30"), (dhcp_end, f"{base}.200")):
        try:
            ip = ipaddress.IPv4Address(value or default)
        except ValueError:
            bad(f"{value!r} is not an IPv4 address")
        if ip not in net:
            bad(f"the DHCP pool must be inside {net}")
        pool.append(ip)
    if pool[0] > pool[1]:
        bad("the DHCP pool starts after it ends")
    if pool[0] <= addr <= pool[1]:
        bad("the gateway address is inside the DHCP pool")
    if net24(root.settings.mgmt_ip) == str(net):
        bad(f"{net} is the home LAN the Pi is managed from")
    for plan in _plans(root):
        if plan.net_id != net_id and net24(plan.segment_ip) == str(net):
            bad(f"{net} is already network {plan.net_id}'s segment")
        dns = ipaddress.ip_address(plan.client_dns) if plan.client_dns else None
        if dns is not None and dns.version == 4 and dns in net:
            bad(f"{net} contains network {plan.net_id}'s client DNS {dns}")
    return str(addr), str(pool[0]), str(pool[1])


def _iface(root, vlan_id: int) -> str:
    iface = f"{root.settings.mgmt_iface.split('.')[0]}.{vlan_id}"
    rows = root.store.list_networks()
    if any(r["vlan_id"] == vlan_id for r in rows) or any(
            p.segment_iface == iface for p in _plans(root)):
        raise HTTPException(422, f"VLAN {vlan_id} is already in use")
    return iface


def _provision(root) -> str:
    """Re-provision the host, re-render the gateway and re-apply every network's xray (each
    config names the segments, LAN and Pi addresses it may not reach). A failure is the
    response's warning: the rows are committed either way, and the next pass retries."""
    result = provision.host_provision(root)
    if getattr(result, "ok", True) is False:
        return result.error or "host provisioning failed"
    net = sync_net(root)
    return "; ".join(w for w in ([] if net.ok else [net.error]) + reapply_all(root) if w)


def reapply_all(root) -> list[str]:
    """Re-apply every network's running xray; returns one line per network that failed."""
    failures = []
    for net_id in root.network_ids():
        res = reapply_active_node(root.network(net_id))
        if res is not None and not res.ok:
            failures.append(f"network {net_id}: {res.error}")
    return failures


# --- endpoints ---
@router.get("/networks", response_model=list[ClientNetworkOut])
def list_networks(request: Request, _: None = Depends(require_auth)):
    root = request.app.state.app_state
    return [_out(root, r) for r in root.store.list_networks()]


def _create(root, body: ClientNetworkIn) -> tuple[int, str]:
    with apply_lock:
        ids = root.store.network_ids()
        net_id = next((n for n in range(2, MAX_NETWORKS + 1) if n not in ids), None)
        if net_id is None:
            raise HTTPException(409, f"all {MAX_NETWORKS - 1} client networks are in use")
        if body.copy_from is not None and body.copy_from not in ids:
            raise HTTPException(422, f"no network {body.copy_from} to copy from")
        iface = _iface(root, body.vlan_id)
        ip, start, end = _segment(root, net_id, body.segment_ip, body.dhcp_start, body.dhcp_end)
        root.store.insert_network(
            id=net_id, name=body.name.strip(), accent=body.accent, vlan_id=body.vlan_id,
            iface=iface, gateway_access=int(body.gateway_access),
            hwid_salt=secrets.token_hex(8), position=net_id, created_at=int(time.time()))
        store = root.store.scoped(net_id)
        for key, value in (("segment_iface", iface), ("segment_ip", ip),
                           ("dhcp_start", start), ("dhcp_end", end)):
            store.set_setting(key, value)
        if body.copy_from is not None:
            src = root.store.scoped(body.copy_from)
            for key in _COPY_KEYS:
                value = src.get_setting(key)
                if value is not None:
                    store.set_setting(key, value)
            store.replace_routing(src.get_routing())
        add_network(root, net_id)
        return net_id, _provision(root)


@router.post("/networks", response_model=ClientNetworkOut, status_code=201)
async def create_network(body: ClientNetworkIn, request: Request, _: None = Depends(require_auth),
                         __: None = Depends(require_csrf)):
    root = request.app.state.app_state
    net_id, warning = await anyio.to_thread.run_sync(_create, root, body)
    start_components(request.app, root.network(net_id))
    return await anyio.to_thread.run_sync(_out, root, _row(root, net_id), warning)


def _patch(root, net_id: int, body: ClientNetworkPatch, client_ip: str | None = None) -> str:
    data = body.model_dump(exclude_none=True)
    with apply_lock:
        _row(root, net_id)
        if data.get("gateway_access") is False and root.network(net_id).store.gateway_access():
            _guard_own_gateway(root, client_ip, net_id)
        segment = {k: data[k] for k in ("segment_ip", "dhcp_start", "dhcp_end") if k in data}
        if segment:                     # validated before anything is written
            plan = NetPlan.from_store(root.network(net_id).store, root.network(net_id).settings)
            new_ip = segment.get("segment_ip", plan.segment_ip)
            moved = net24(new_ip) != net24(plan.segment_ip)   # a new /24 gets the default pool
            ip, start, end = _segment(root, net_id, new_ip,
                                      segment.get("dhcp_start", None if moved else plan.dhcp_start),
                                      segment.get("dhcp_end", None if moved else plan.dhcp_end))
        with root.store.transaction():
            root.store.update_network(net_id, **{k: (int(v) if isinstance(v, bool) else v)
                                                 for k, v in data.items()
                                                 if k in ("name", "accent", "gateway_access")})
            if segment:
                store = root.store.scoped(net_id)
                for key, value in (("segment_ip", ip), ("dhcp_start", start), ("dhcp_end", end)):
                    store.set_setting(key, value)
        return _provision(root) if segment or "gateway_access" in data else ""


@router.patch("/networks/{net_id}", response_model=ClientNetworkOut)
async def patch_network(net_id: int, body: ClientNetworkPatch, request: Request,
                        _: None = Depends(require_auth), __: None = Depends(require_csrf)):
    root = request.app.state.app_state
    warning = await anyio.to_thread.run_sync(_patch, root, net_id, body,
                                             request.client.host if request.client else None)
    return await anyio.to_thread.run_sync(_out, root, _row(root, net_id), warning)


def _retire(root, net_id: int) -> None:
    """Take the network's segment off the host first. Anything left behind refuses the delete:
    its rows hold the only record of what is still owed a removal, and with the network gone no
    rule would cover that interface any more. The segment is put back so the network keeps
    working as it was."""
    with apply_lock:
        _row(root, net_id)
        failures = provision.retire_network(root, net_id)
        if failures:
            _provision(root)
            raise HTTPException(409, "the network's segment could not be removed from the host, "
                                     "so nothing was deleted: " + "; ".join(failures))


def _delete(root, net_id: int) -> None:
    with apply_lock:
        view = root.network(net_id)
        view.supervisor.stop()
        root.store.delete_network(net_id)
        remove_network(root, net_id)
        net_dir = os.path.dirname(view.settings.config_path)
        if os.path.basename(net_dir) == f"net{net_id}":     # never anything shared
            shutil.rmtree(net_dir, ignore_errors=True)
        warning = _provision(root)
        if warning:
            log.warning("re-provision after deleting network %s: %s", net_id, warning)


@router.delete("/networks/{net_id}", status_code=204)
async def delete_network(net_id: int, request: Request, _: None = Depends(require_auth),
                         __: None = Depends(require_csrf)):
    root = request.app.state.app_state
    if net_id == 1:
        raise HTTPException(400, "network 1 cannot be deleted")
    await anyio.to_thread.run_sync(_retire, root, net_id)
    await stop_components(request.app, net_id)
    await anyio.to_thread.run_sync(_delete, root, net_id)
    return Response(status_code=204)


def _access(root) -> AccessIO:
    with root.store.transaction() as conn:
        rows = conn.execute("SELECT src, dst FROM network_access ORDER BY src, dst").fetchall()
    return AccessIO(rows=[(r[0], r[1]) for r in rows],
                    gateway={n: root.store.scoped(n).gateway_access()
                             for n in root.store.network_ids()})


@router.get("/networks/access", response_model=AccessIO)
def get_access(request: Request, _: None = Depends(require_auth)):
    return _access(request.app.state.app_state)


def _guard_own_gateway(root, client_ip: str | None, net_id: int) -> None:
    """Closing the gateway to the network the request comes from would cut off this browser."""
    try:
        ip = ipaddress.ip_address(client_ip or "")
    except ValueError:
        return
    for plan in _plans(root):
        if plan.net_id == net_id and plan.segment_ip and ip in ipaddress.ip_network(
                f"{plan.segment_ip}/24", strict=False):
            raise HTTPException(409, "you are connected from this network: closing its gateway "
                                     "access would cut off this panel. Change it from another network.")


def _put_access(root, body: AccessIO, client_ip: str | None = None) -> AccessIO:
    with apply_lock:
        ids = set(root.store.network_ids())
        for src, dst in body.rows:
            if src not in ids or (dst != "lan" and (not dst.isdigit() or int(dst) not in ids)):
                raise HTTPException(422, f"unknown network in access row {src} → {dst}")
            if dst == str(src):
                raise HTTPException(422, "a network does not need access to itself")
        if not set(body.gateway) <= ids:
            raise HTTPException(422, "unknown network in gateway flags")
        for net_id, on in body.gateway.items():
            if not on and root.network(net_id).store.gateway_access():
                _guard_own_gateway(root, client_ip, net_id)
        root.store.replace_access(list(body.rows), body.gateway)
        res = sync_net(root)
        # Every network's xray config carries what its matrix denies (see `_deny_nets`).
        failures = ([] if res.ok else [res.error]) + reapply_all(root)
        if failures:
            raise HTTPException(502, "the access matrix was saved but not fully applied: "
                                     + "; ".join(failures))
    return _access(root)


@router.put("/networks/access", response_model=AccessIO)
def put_access(body: AccessIO, request: Request, _: None = Depends(require_auth),
               __: None = Depends(require_csrf)):
    return _put_access(request.app.state.app_state, body,
                       request.client.host if request.client else None)
