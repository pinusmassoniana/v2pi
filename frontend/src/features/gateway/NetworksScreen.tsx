import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Link, useNavigate, useParams } from "@tanstack/react-router";
import { Network } from "./NetworkScreen";
import { ArrowLeft, Plus } from "lucide-react";
import { useState, type ReactNode } from "react";
import type { ClientNetwork, ClientNetworkPatch, NetworkAccess, NetworkBrief, Node } from "../../api/client";
import { useApiWrite } from "../../api/invalidation";
import { keys, queries } from "../../api/keys";
import { getScope, setScope } from "../../api/scope";
import { confirm } from "../../components/confirm";
import { CardHeader } from "../../components/data/CardHeader";
import { ACCENTS, NetDot } from "../../components/data/NetDot";
import { Button } from "../../components/ui/Button";
import { TextField } from "../../components/ui/Field";
import { GlassCard } from "../../components/ui/GlassCard";
import { Pill } from "../../components/ui/Pill";
import { Select } from "../../components/ui/Select";
import { Sheet, SheetContent } from "../../components/ui/Sheet";
import { Toggle } from "../../components/ui/Toggle";
import { notifyError, notifyOk, notifyWarn } from "../../components/ui/Toaster";
import { cn } from "../../lib/cn";

/* ---------- access matrix helpers ---------- */

export const allowed = (a: NetworkAccess | undefined, from: number, to: string) =>
  !!a?.rows.some(([f, t]) => f === from && t === to);
export const gatewayOn = (a: NetworkAccess | undefined, id: number) => a?.gateway[String(id)] ?? id === 1;

export function flipped(a: NetworkAccess, from: number, to: string): NetworkAccess {
  if (to === "gateway") return { ...a, gateway: { ...a.gateway, [String(from)]: !gatewayOn(a, from) } };
  const rows = allowed(a, from, to)
    ? a.rows.filter(([f, t]) => !(f === from && t === to))
    : [...a.rows, [from, to] as [number, string]];
  return { ...a, rows };
}

/** The suggested /24 for a VLAN: 192.168.<(vlan-1)·10>, the convention network 1 starts (VLAN 2 → .10). */
export function suggestedPrefix(vlan: number): string {
  return `192.168.${Math.min(254, Math.max(1, (vlan - 1) * 10))}`;
}

/** Closing a network's gateway access cuts its devices off this panel and SSH: ask first. */
async function confirmed(a: NetworkAccess, from: number, to: string, name: string): Promise<boolean> {
  if (to !== "gateway" || !gatewayOn(a, from)) return true;
  return confirm(`Close the gateway to ${name}? Devices there lose this panel and SSH on the Pi. If you are on ${name} now, you will be cut off.`, { confirmLabel: "Close" });
}

function useAccessWrite() {
  const queryClient = useQueryClient();
  const putAccess = useApiWrite("putAccess");
  return useMutation({
    mutationFn: (body: NetworkAccess) => putAccess(body),
    onSuccess: (data) => queryClient.setQueryData(keys.access, data),
    onError: (error) => notifyError(error, "Access change failed"),
  });
}

function stateOf(brief?: NetworkBrief): { tone: "ok" | "warn" | "bad"; label: string } {
  if (!brief) return { tone: "warn", label: "unknown" };
  if (brief.state === "connected") return { tone: "ok", label: "tunnel up" };
  return brief.xray_running ? { tone: "warn", label: "no node" } : { tone: "bad", label: "down" };
}

function nodeName(nodes: Node[] | undefined, id: number | null | undefined) {
  if (!id) return "— not connected";
  return nodes?.find((n) => n.id === id)?.name ?? `node #${id}`;
}

function NetName({ net }: { net: Pick<ClientNetwork, "accent" | "name" | "vlan_id"> }) {
  return (
    <span className="inline-flex min-w-0 items-center gap-2">
      <NetDot accent={net.accent} />
      <span className="truncate font-semibold text-t1">{net.name}</span>
      {net.vlan_id ? <span className="font-mono text-caption text-t3">VLAN {net.vlan_id}</span> : null}
    </span>
  );
}

function Row({ label, hint, children }: { label: string; hint?: string; children: ReactNode }) {
  return (
    <div className="flex items-center justify-between gap-3 py-2">
      <div className="min-w-0">
        <p className="text-sm text-t1">{label}</p>
        {hint ? <p className="text-caption text-t3">{hint}</p> : null}
      </div>
      <div className="shrink-0">{children}</div>
    </div>
  );
}

function KV({ k, v, mono }: { k: string; v: ReactNode; mono?: boolean }) {
  return (
    <div className="flex items-baseline justify-between gap-3 py-1">
      <span className="text-caption text-t3">{k}</span>
      <span className={cn("truncate text-sm text-t1", mono && "font-mono text-xs")}>{v}</span>
    </div>
  );
}

const subnet = (n: ClientNetwork) => `${n.segment_ip.split(".").slice(0, 3).join(".")}.0/24`;

/* ---------- matrix ---------- */

function AccessMatrix({ nets, access }: { nets: ClientNetwork[]; access: NetworkAccess }) {
  const write = useAccessWrite();
  const cols: { id: string; label: ReactNode }[] = [
    { id: "gateway", label: "Gateway" },
    { id: "lan", label: <span className="inline-flex items-center gap-1.5"><span className="size-2.5 rounded-full border border-t3" />Home LAN</span> },
    ...nets.map((n) => ({ id: String(n.id), label: <span className="inline-flex items-center gap-1.5"><NetDot accent={n.accent} />{n.name}</span> })),
  ];
  return (
    <GlassCard aria-label="Access between networks">
      <CardHeader title="Access between networks" detail="row can open connections to column" />
      <div className="overflow-x-auto">
        <table aria-label="Access matrix" className="w-full min-w-[520px] border-separate border-spacing-1 text-sm">
          <thead>
            <tr>
              <th className="w-36 text-left text-2xs font-semibold uppercase tracking-[.07em] text-t3">From ↓ · To →</th>
              {cols.map((c) => <th key={c.id} className="px-2 text-left text-xs font-semibold text-t2">{c.label}</th>)}
            </tr>
          </thead>
          <tbody>
            {nets.map((from) => (
              <tr key={from.id}>
                <th className="text-left"><span className="inline-flex items-center gap-2 text-xs font-semibold text-t1"><NetDot accent={from.accent} />{from.name}</span></th>
                {cols.map((to) => {
                  if (to.id === String(from.id)) return <td key={to.id} className="rounded-lg bg-glass px-2 py-2 text-center text-t3">—</td>;
                  const on = to.id === "gateway" ? gatewayOn(access, from.id) : allowed(access, from.id, to.id);
                  const toName = to.id === "gateway" ? "gateway" : to.id === "lan" ? "home LAN" : nets.find((n) => String(n.id) === to.id)?.name;
                  return (
                    <td key={to.id}>
                      <button
                        type="button" disabled={write.isPending}
                        onClick={async () => { if (await confirmed(access, from.id, to.id, from.name)) write.mutate(flipped(access, from.id, to.id)); }}
                        aria-pressed={on} aria-label={`${from.name} to ${toName}: ${on ? "allowed" : "blocked"}`}
                        className={cn("flex w-full items-center justify-center gap-1.5 rounded-lg border px-2 py-2 text-xs font-semibold transition-colors disabled:opacity-60",
                          on ? "border-ok/30 bg-ok/10 text-ok" : "border-line bg-glass text-t3 hover:text-t2")}
                      >
                        {on ? "→ allowed" : "blocked"}
                      </button>
                    </td>
                  );
                })}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      <p className="mt-2 text-xs leading-relaxed text-t2">
        One-way: replies to an allowed connection always come back. <b className="text-t1">Gateway</b> is the Pi itself (this panel, SSH);
        DNS and DHCP always answer. Internet always goes through each network's own tunnel.
      </p>
    </GlassCard>
  );
}

/* ---------- add ---------- */

function AddNetworkSheet({ open, onOpenChange, nets }: { open: boolean; onOpenChange: (v: boolean) => void; nets: ClientNetwork[] }) {
  const create = useApiWrite("createNetwork");
  const navigate = useNavigate();
  const nextVlan = Math.max(2, ...nets.map((n) => n.vlan_id ?? 2)) + 1;
  const [name, setName] = useState("");
  const [vlan, setVlan] = useState(String(nextVlan));
  const [ip, setIp] = useState("");
  const [copyFrom, setCopyFrom] = useState("");
  const [gateway, setGateway] = useState(false);
  const vlanNum = Number(vlan);
  const prefix = suggestedPrefix(Number.isInteger(vlanNum) ? vlanNum : nextVlan);
  const segmentIp = ip.trim() || `${prefix}.1`;
  const mutation = useMutation({
    mutationFn: () => create({ name: name.trim(), vlan_id: vlanNum, segment_ip: segmentIp, gateway_access: gateway,
      accent: ACCENTS[nets.length % ACCENTS.length], copy_from: copyFrom ? Number(copyFrom) : null }),
    onSuccess: (net) => {
      onOpenChange(false);
      if (net.warning) notifyWarn(`${net.name} created, but: ${net.warning}`);
      else notifyOk(`${net.name} created on ${net.iface}`);
      void navigate({ to: "/gateway/networks/$netId", params: { netId: String(net.id) } });
    },
    onError: (error) => notifyError(error, "Could not create the network"),
  });
  return (
    <Sheet open={open} onOpenChange={onOpenChange}>
      <SheetContent title="Add network">
        <form className="flex flex-col gap-3" onSubmit={(e) => { e.preventDefault(); mutation.mutate(); }}>
          <TextField label="Name" required maxLength={32} value={name} onChange={(e) => setName(e.target.value)} />
          <TextField label="VLAN id" hint={`creates eth0.${vlan}`} inputMode="numeric" value={vlan} onChange={(e) => setVlan(e.target.value)} />
          <TextField label="Gateway address" hint={`the Pi's address in this network; ${prefix}.0/24`} placeholder={`${prefix}.1`} value={ip} onChange={(e) => setIp(e.target.value)} />
          <label className="flex flex-col gap-1 text-xs font-semibold text-t2">Start tunnel settings from
            <Select value={copyFrom} onChange={(e) => setCopyFrom(e.target.value)}>
              <option value="">Defaults</option>
              {nets.map((n) => <option key={n.id} value={n.id}>Copy from {n.name}</option>)}
            </Select>
          </label>
          <Row label="Access to the gateway" hint="this panel and SSH from the new network"><Toggle label="Access to the gateway" checked={gateway} onCheckedChange={setGateway} /></Row>
          <p className="text-caption text-t3">
            DHCP hands out .30 – .200. Access to the home LAN and other networks starts blocked; change it in the matrix.
            Your switch must carry VLAN {vlan} tagged to the Pi. Pick the exit server on Servers.
          </p>
          <div className="flex justify-end gap-2">
            <Button type="button" onClick={() => onOpenChange(false)}>Cancel</Button>
            <Button type="submit" variant="primary" disabled={!name.trim() || mutation.isPending}>{mutation.isPending ? "Creating…" : "Create network"}</Button>
          </div>
        </form>
      </SheetContent>
    </Sheet>
  );
}

/* ---------- list ---------- */

export function Networks() {
  const nets = useQuery(queries.networks());
  const access = useQuery(queries.access());
  const status = useQuery(queries.status());
  const nodes = useQuery(queries.nodes());
  const [adding, setAdding] = useState(false);
  const briefs = status.data?.networks ?? [];
  const list = nets.data ?? [];
  return (
    <>
      <GlassCard aria-label="Client networks">
        <CardHeader title="Client networks" detail={`${list.length} on ${list[0]?.iface.split(".")[0] ?? "eth0"}`}
          aside={<Button variant="primary" size="sm" onClick={() => setAdding(true)}><Plus size={14} aria-hidden />Add network</Button>} />
        {nets.isError ? <p className="text-sm text-bad">Could not load the networks.</p> : null}
        <ul className="flex flex-col gap-1.5">
          {list.map((n) => {
            const brief = briefs.find((b) => b.id === n.id);
            const st = stateOf(brief);
            return (
              <li key={n.id}>
                <Link to="/gateway/networks/$netId" params={{ netId: String(n.id) }}
                  className="grid w-full grid-cols-[1.4fr_1fr_1.4fr_auto] items-center gap-3 rounded-xl border border-line bg-glass px-3 py-2.5 text-left hover:bg-glass-2">
                  <span className="min-w-0"><NetName net={n} /><span className="block font-mono text-caption text-t3">{n.iface} · {subnet(n)}</span></span>
                  <span className="text-caption text-t2">
                    LAN {allowed(access.data, n.id, "lan") ? "allowed" : "blocked"}<br />
                    <span className="text-t3">gateway {gatewayOn(access.data, n.id) ? "reachable" : "closed"}</span>
                  </span>
                  <span className="min-w-0 truncate text-caption text-t1">{nodeName(nodes.data, brief?.active_node_id ?? n.active_node_id)}</span>
                  <Pill tone={st.tone} dot>{st.label}</Pill>
                </Link>
              </li>
            );
          })}
        </ul>
      </GlassCard>
      {access.data && list.length ? <AccessMatrix nets={list} access={access.data} /> : null}
      <AddNetworkSheet key={String(adding)} open={adding} onOpenChange={setAdding} nets={list} />
    </>
  );
}

/* ---------- detail ---------- */

function EditCard({ net }: { net: ClientNetwork }) {
  const patch = useApiWrite("patchNetwork");
  const [form, setForm] = useState({ name: net.name, accent: net.accent, segment_ip: net.segment_ip, dhcp_start: net.dhcp_start, dhcp_end: net.dhcp_end });
  const changed = Object.fromEntries(Object.entries(form).filter(([k, v]) => net[k as keyof typeof form] !== v)) as ClientNetworkPatch;
  const mutation = useMutation({
    mutationFn: () => patch(net.id, changed),
    onSuccess: (out) => (out.warning ? notifyWarn(`Saved, but: ${out.warning}`) : notifyOk("Saved and applied")),
    onError: (error) => notifyError(error, "Could not save the network"),
  });
  const set = (k: keyof typeof form) => (e: { target: { value: string } }) => setForm({ ...form, [k]: e.target.value });
  return (
    <GlassCard aria-label="Addressing">
      <CardHeader title="Name & addressing" detail={net.iface} />
      <form className="flex flex-col gap-3" onSubmit={(e) => { e.preventDefault(); mutation.mutate(); }}>
        <div className="grid gap-3 md:grid-cols-2">
          <TextField label="Name" maxLength={32} value={form.name} onChange={set("name")} />
          <label className="flex flex-col gap-1 text-xs font-semibold text-t2">Colour
            <Select value={form.accent} onChange={set("accent")}>{ACCENTS.map((a) => <option key={a} value={a}>{a}</option>)}</Select>
          </label>
          {net.id === 1 ? null : (
            <>
              <TextField label="Gateway address" value={form.segment_ip} onChange={set("segment_ip")} />
              <span />
              <TextField label="DHCP from" value={form.dhcp_start} onChange={set("dhcp_start")} />
              <TextField label="DHCP to" value={form.dhcp_end} onChange={set("dhcp_end")} />
            </>
          )}
        </div>
        {net.id === 1 ? (
          <p className="text-caption text-t3">Its segment, DHCP, DNS and kill-switch are below.</p>
        ) : null}
        <div className="flex justify-end">
          <Button type="submit" variant="primary" disabled={!Object.keys(changed).length || mutation.isPending}>{mutation.isPending ? "Applying…" : "Save & apply"}</Button>
        </div>
      </form>
    </GlassCard>
  );
}

function AccessCard({ net, nets, access }: { net: ClientNetwork; nets: ClientNetwork[]; access: NetworkAccess }) {
  const write = useAccessWrite();
  const flip = async (to: string) => { if (await confirmed(access, net.id, to, net.name)) write.mutate(flipped(access, net.id, to)); };
  return (
    <GlassCard aria-label="Access">
      <CardHeader title="Access" detail="from this network" />
      <div className="divide-y divide-line">
        <Row label="Gateway" hint="this panel and SSH on the Pi">
          <Toggle label="Gateway" checked={gatewayOn(access, net.id)} disabled={write.isPending} onCheckedChange={() => void flip("gateway")} />
        </Row>
        <Row label="Home LAN">
          <Toggle label="Home LAN" checked={allowed(access, net.id, "lan")} disabled={write.isPending} onCheckedChange={() => void flip("lan")} />
        </Row>
        {nets.filter((o) => o.id !== net.id).map((o) => (
          <Row key={o.id} label={`→ ${o.name}`} hint={`${subnet(o)} · ${allowed(access, o.id, String(net.id)) ? `${o.name} can reach this one` : `${o.name} can't reach this one`}`}>
            <Toggle label={`To ${o.name}`} checked={allowed(access, net.id, String(o.id))} disabled={write.isPending} onCheckedChange={() => void flip(String(o.id))} />
          </Row>
        ))}
      </div>
      <p className="mt-1 text-caption text-t3">Same switches as the matrix on Networks.</p>
    </GlassCard>
  );
}

export function NetworkDetail() {
  const { netId } = useParams({ from: "/gateway/networks/$netId" });
  const id = Number(netId);
  const nets = useQuery(queries.networks());
  const access = useQuery(queries.access());
  const status = useQuery(queries.status());
  const nodes = useQuery(queries.nodes());
  const remove = useApiWrite("deleteNetwork");
  const navigate = useNavigate();
  const del = useMutation({
    mutationFn: () => remove(id),
    onSuccess: () => {
      if (getScope() === id) setScope(1);
      notifyOk("Network deleted");
      void navigate({ to: "/gateway/networks" });
    },
    onError: (error) => notifyError(error, "Could not delete the network"),
  });
  const net = nets.data?.find((n) => n.id === id);
  if (nets.isPending) return <p className="text-sm text-t3">Loading…</p>;
  if (!net) return <p className="text-sm text-t2">No network {netId}. <Link to="/gateway/networks" className="text-t1 underline">All networks</Link></p>;
  const brief = status.data?.networks?.find((b) => b.id === id);
  const st = stateOf(brief);
  const askDelete = async () => {
    if (await confirm(`Delete ${net.name}? Its VLAN interface, DHCP and xray are removed from the Pi, and its devices lose the network.`, { confirmLabel: "Delete" })) del.mutate();
  };
  return (
    <>
      <div className="flex flex-wrap items-center gap-3">
        <Button asChild variant="ghost" size="sm"><Link to="/gateway/networks"><ArrowLeft size={14} aria-hidden />Networks</Link></Button>
        <span className="text-heading font-bold"><NetName net={net} /></span>
        <Pill tone={st.tone} dot>{st.label}</Pill>
        <span className="ml-auto">
          <Button size="sm" variant="danger" disabled={id === 1 || del.isPending} title={id === 1 ? "The first network can't be deleted" : undefined} onClick={() => void askDelete()}>Delete</Button>
        </span>
      </div>
      <div className="grid items-start gap-3 md:grid-cols-[3fr_2fr]">
        <div className="flex flex-col gap-3">
          <GlassCard aria-label="Exit">
            <CardHeader title="Exit" detail="own server, own failover list" />
            <KV k="Connected to" v={nodeName(nodes.data, brief?.active_node_id ?? net.active_node_id)} />
            <KV k="Automatic failover" v={brief?.failover_enabled ? "on" : "off"} />
            <p className="mt-2 text-caption text-t3">
              Pick its server on <Link to="/nodes" className="text-t1 underline">Servers</Link> (Connect ▾); its routing, Anti-DPI profile and failover list are under Tunnel with {net.name} selected.
            </p>
          </GlassCard>
          <EditCard key={JSON.stringify(net)} net={net} />
        </div>
        <div className="flex flex-col gap-3">
          {access.data && nets.data ? <AccessCard net={net} nets={nets.data} access={access.data} /> : null}
          <GlassCard aria-label="xray process">
            <CardHeader title="xray process" detail="separate per network" />
            <KV k="State" v={brief?.xray_running ? <span className="text-ok">running</span> : <span className="text-t3">stopped</span>} />
            <KV k="Interface" v={net.iface} mono />
            <KV k="Subnet" v={subnet(net)} mono />
            <KV k="DHCP" v={`${net.dhcp_start} – ${net.dhcp_end}`} mono />
          </GlassCard>
        </div>
      </div>
      {id === 1 ? (
        <section aria-label="Segment, DHCP and DNS" className="flex flex-col gap-3">
          <h2 className="mt-2 px-1 text-2xs font-semibold uppercase tracking-[.07em] text-t3">Segment, DHCP &amp; DNS</h2>
          <Network />
        </section>
      ) : null}
    </>
  );
}
