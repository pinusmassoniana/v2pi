import { useQuery } from "@tanstack/react-query";
import { Link } from "@tanstack/react-router";
import type { NetworkBrief, Node, Status, TrafficFrame } from "../../../api/client";
import { queries } from "../../../api/keys";
import { useTrafficIfOpen } from "../../../api/traffic";
import { CardHeader } from "../../../components/data/CardHeader";
import { GlassCard } from "../../../components/ui/GlassCard";
import { Pill } from "../../../components/ui/Pill";
import { fmtRate, fmtUptimeCoarse } from "../../../lib/format";
import { cn } from "../../../lib/cn";
import { t } from "../../../i18n";

const BAR: Record<string, string> = { g1: "bg-g1", g2: "bg-g2", g3: "bg-g3", warn: "bg-warn" };

type NetFrame = NonNullable<TrafficFrame["networks"]>[string];

function Connection({ net, nodes, frame, now }: { net: NetworkBrief; nodes?: Node[]; frame?: NetFrame; now?: number }) {
  const node = net.active_node_id ? nodes?.find((n) => n.id === net.active_node_id) : undefined;
  const active = frame?.active?.node_id === net.active_node_id ? frame?.active : null;
  const rate = frame?.outbounds?.proxy;
  const up = net.state === "connected";
  return (
    <Link to="/gateway/networks/$netId" params={{ netId: String(net.id) }}
      className="grid w-full grid-cols-[6px_1.1fr_1.6fr_1fr_1fr] items-center gap-4 overflow-hidden rounded-xl border border-line bg-glass py-2.5 pr-3 text-left hover:bg-glass-2 max-md:grid-cols-[6px_1fr_1fr]">
      <span className={cn("h-full min-h-12 w-1.5", BAR[net.accent] ?? "bg-t3")} />
      <span className="min-w-0">
        <span className="block truncate font-semibold text-t1">{net.name}</span>
        {net.vlan_id ? <span className="block font-mono text-caption text-t3">VLAN {net.vlan_id}</span> : null}
      </span>
      <span className="min-w-0">
        <span className="flex items-center gap-2"><span className="text-t3">→</span><span className="truncate font-semibold text-t1">{node?.name ?? (net.active_node_id ? t("node #{id}", { id: net.active_node_id }) : t("not connected"))}</span></span>
        {active?.egress_ip ? <span className="block truncate pl-5 font-mono text-caption text-t2">{active.egress_cc ? `${active.egress_cc} · ` : ""}{active.egress_ip}</span> : null}
        {node ? <span className="block truncate pl-5 text-caption text-t3">{node.protocol} · {node.transport}/{node.security}</span> : null}
      </span>
      <span className="flex flex-col items-start gap-1 max-md:hidden">
        <Pill tone={up ? "ok" : net.xray_running ? "warn" : "bad"} dot>{up ? t("tunnel up") : net.xray_running ? t("no node") : t("down")}</Pill>
        {up && net.active_since && now ? <span className="text-caption text-t3">{t("for {time}", { time: fmtUptimeCoarse(now - net.active_since) })}</span> : null}
      </span>
      <span className="min-w-0 text-right max-md:hidden">
        <span className="block text-sm"><b className="text-t1">↓ {rate ? fmtRate(rate.down_bps) : "—"}</b> <span className="text-t3">↑ {rate ? fmtRate(rate.up_bps) : "—"}</span></span>
        <span className="block text-caption text-t3">{active?.latency_ms != null ? `${active.latency_ms} ms` : "—"}</span>
      </span>
    </Link>
  );
}

/** Every network and the exit it uses, side by side. Shown once there is more than one network. */
export function ConnectionsCard({ status, className }: { status?: Status; className?: string }) {
  const nodes = useQuery(queries.nodes());   // Overview polls nodes; this reads the cache
  const traffic = useTrafficIfOpen();
  const nets = status?.networks ?? [];
  if (nets.length < 2) return null;
  const frames = traffic.fresh ? traffic.live?.networks : undefined;
  return (
    <GlassCard aria-label={t("Connections")} className={className}>
      <CardHeader title={t("Connections")} detail={t("each network and the exit it uses")} />
      <div className="flex flex-col gap-1.5">
        {nets.map((n) => <Connection key={n.id} net={n} nodes={nodes.data} frame={frames?.[String(n.id)]} now={status?.server_now} />)}
      </div>
    </GlassCard>
  );
}
