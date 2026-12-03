import { useMutation, useQueryClient } from "@tanstack/react-query";
import type { Network, Node, Status } from "../../../api/client";
import { CONNECTION_BUSY, CONNECTION_WRITE, isConnectionBusy, useApiWrite, useConnectionBusy } from "../../../api/invalidation";
import { keys } from "../../../api/keys";
import { useTraffic } from "../../../api/traffic";
import { openPalette } from "../../../app/shell/palette";
import { confirm } from "../../../components/confirm";
import { Chip } from "../../../components/data/Chip";
import { StatusOrb } from "../../../components/data/StatusOrb";
import { Uptime } from "../../../components/data/Uptime";
import { Button } from "../../../components/ui/Button";
import { GlassCard } from "../../../components/ui/GlassCard";
import { Pill } from "../../../components/ui/Pill";
import { Skeleton } from "../../../components/ui/States";
import { notifyError, notifyOk } from "../../../components/ui/Toaster";
import { cn } from "../../../lib/cn";
import { useDisconnect } from "../../../lib/disconnect";
import { splitLeadingFlag } from "../../../lib/flag";
import { killSwitchState } from "../../../lib/network";
import { SLOW_LATENCY_MS } from "../../../lib/nodeHealth";
import {
  ROLLBACK_TARGET_CHANGED, activeFlag, activeNode, activeNodeLabel, hasConfigDrift, liveLatency, nodeEndpoint, poolSize, probeFor,
  labelWords, nodeLabel, rollbackStillValid, tunnelLabel, xrayLabel,
} from "../derive";
import { withSlot } from "../slot";
import { t } from "../../../i18n";

export interface StatusBlockProps {
  status: Status | undefined;
  /** The status poll is failing: values are the last known ones, dimmed, and the tunnel reads UNKNOWN. */
  statusError: boolean;
  network: Network | undefined;
  nodes: Node[] | undefined;
  className?: string;
}

/** O4 + O12: the tunnel, the node, the chips, and Switch node / Roll back / Disconnect. */
export function StatusBlock({ status, statusError, network, nodes, className }: StatusBlockProps) {
  const traffic = useTraffic();
  const queryClient = useQueryClient();
  const rollbackWrite = useApiWrite("rollback");
  const disconnect = useDisconnect();
  const connectionBusy = useConnectionBusy();
  const rollback = useMutation({
    mutationKey: CONNECTION_WRITE,
    mutationFn: (target: string) => rollbackWrite().then((result) => ({ ok: Boolean(result?.ok), target })),
    onSuccess: ({ ok, target }) => notifyOk(ok ? t("Rolled back to {node}", { node: target }) : t("Nothing to roll back")),
    onError: (error) => notifyError(error, t("roll back failed")),
  });

  if (!status) {
    return (
      <GlassCard aria-label={t("Status")} aria-busy className={className}>
        <Skeleton className="h-36" />
      </GlassCard>
    );
  }

  const probe = probeFor(traffic.disabled ? null : traffic.live, status.active_node_id);
  // A frame that stopped updating still shows its latency, dimmed, but decides nothing about the tunnel.
  const liveStale = !traffic.disabled && !traffic.fresh;
  const tunnel = tunnelLabel(status, statusError, traffic.fresh ? probe : null);
  const online = tunnel.label === "ONLINE";
  const latency = liveLatency(probe);
  const active = activeNode(nodes, status.active_node_id);
  const activeName = activeNodeLabel(status, nodes);
  // One flag: the egress one when a probe reported it, else the one the name starts with.
  const named = splitLeadingFlag(activeName);
  const flag = activeFlag(probe) || named.flag;
  const prevId = status.prev_active_node_id;
  // Offered only when the gateway says a rollback would work (§12.5); the previous node only supplies the name.
  const prevName = status.rollback_available === true && prevId !== null && prevId !== status.active_node_id
    ? nodeLabel(nodes, prevId)
    : null;
  const xray = xrayLabel(status);
  const kill = killSwitchState(network);
  const pool = poolSize(network?.segment);
  const clients = network?.status.dhcp_clients;
  const busy = connectionBusy;   // this block's own writes, or any other connection write

  // A slow node reads amber here as on the connection path, with the word, not the colour alone.
  const slow = latency !== null && latency > SLOW_LATENCY_MS;
  const orb = online
    ? { value: latency === null ? "—" : String(latency), caption: latency === null ? labelWords("ONLINE") : "ms", tone: slow ? "warn" as const : "ok" as const, note: slow ? t("slow") : undefined }
    : tunnel.label === "UNKNOWN"
      ? { value: "—", caption: labelWords("UNKNOWN"), tone: "neutral" as const }
      : { value: "×", caption: labelWords("OFFLINE"), tone: "bad" as const };

  async function onRollback(target: string, targetId: number | null) {
    if (!(await confirm(t("Roll back the live config to {node}?", { node: target }), { confirmLabel: t("Roll back") }))) return;
    // Another connection write may have started while the dialog was open.
    if (isConnectionBusy(queryClient)) {
      notifyError(null, CONNECTION_BUSY);
      return;
    }
    // The status poll kept running while the dialog was open: roll back only to what was confirmed.
    if (!rollbackStillValid(queryClient.getQueryData<Status>(keys.status), targetId)) {
      notifyError(null, ROLLBACK_TARGET_CHANGED);
      return;
    }
    rollback.mutate(target);
  }

  return (
    <GlassCard aria-label={t("Status")} data-stale={statusError || undefined} className={cn("transition-opacity duration-200", statusError && "opacity-60", className)}>
      <div className="flex items-center gap-4">
        <StatusOrb value={orb.value} caption={orb.caption} tone={orb.tone} note={orb.note} dim={online && liveStale} />
        <div className="min-w-0 flex-1">
          <div className="flex flex-wrap items-center gap-2.5">
            <Pill tone={tunnel.tone} dot>{t("Tunnel {state}", { state: labelWords(tunnel.label) })}</Pill>
            <span className="text-caption text-t3">{withSlot(t("uptime {slot}"), <Uptime since={status.active_since} running={online} className="text-t1" />)}</span>
          </div>
          <p className="mt-1.5 truncate text-heading font-bold tracking-tight">
            {flag ? `${flag} ` : ""}{named.name}
          </p>
          {active ? <p className="truncate text-xs text-t2">{nodeEndpoint(active)}</p> : null}
          <div className="mt-2.5 flex flex-wrap gap-1.5">
            <Chip tone={xray.tone}>xray <b>{labelWords(xray.label)}</b></Chip>
            {hasConfigDrift(status) ? <Chip tone="bad" plain>{t("stale config")}</Chip> : null}
            <Chip tone={kill.tone}>kill-switch <b>{t(kill.label)}</b></Chip>
            <Chip plain>{t("clients")} <b>{clients ?? "—"}{clients !== undefined && pool !== null ? ` / ${pool}` : ""}</b></Chip>
          </div>
        </div>
      </div>
      <div className="mt-3.5 grid grid-cols-2 gap-2 border-t border-line pt-3 md:flex">
        <Button variant="primary" className="col-span-2" onClick={() => openPalette("nodes")}>
          {t("Switch node")} <kbd aria-hidden className="hidden rounded-md bg-bg/20 px-1.5 text-2xs md:inline">⌘K</kbd>
        </Button>
        {prevName !== null ? (
          <Button disabled={busy} onClick={() => void onRollback(prevName, prevId)}>
            <span aria-hidden>↺</span> {rollback.isPending ? t("Rolling back…") : t("Roll back to {node}", { node: prevName })}
          </Button>
        ) : null}
        {status.active_node_id !== null ? (
          <Button variant="danger" className="md:ml-auto" disabled={busy} onClick={() => void disconnect.disconnect(status.active_node_id!, activeName)}>
            {disconnect.busy ? t("Disconnecting…") : t("Disconnect")}
          </Button>
        ) : null}
      </div>
    </GlassCard>
  );
}
