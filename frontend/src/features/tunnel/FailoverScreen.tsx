import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import type { FailoverState } from "../../api/client";
import { serverNow } from "../../api/clock";
import { SLOW_POLL_MS } from "../../api/cadence";
import { useApiWrite } from "../../api/invalidation";
import { keys, queries } from "../../api/keys";
import { usePolledQuery } from "../../api/live";
import { CardHeader } from "../../components/data/CardHeader";
import { cardFallback } from "../../components/data/CardState";
import { cn } from "../../lib/cn";
import { Button } from "../../components/ui/Button";
import { GlassCard } from "../../components/ui/GlassCard";
import { Pill } from "../../components/ui/Pill";
import { Select } from "../../components/ui/Select";
import { notifyError } from "../../components/ui/Toaster";
import { failoverRows, fmtHealthy, moved, nodeSource, type FailoverRow } from "./failoverList";
import { t } from "../../i18n";

/** The list itself. With `onMove`/`onRemove` it is the editor; without, the read-only Overview card body. */
export function FailoverListView({ rows, failbackMin, onMove, onRemove, busy }: {
  rows: FailoverRow[]; failbackMin?: number; busy?: boolean;
  onMove?: (id: number, delta: number) => void; onRemove?: (id: number) => void;
}) {
  return (
    <ol aria-label={t("Failover order")} className="flex flex-col gap-1.5">
      {rows.map((row) => (
        <li key={row.id} className="flex items-center gap-3 rounded-xl border border-line bg-glass px-3 py-2">
          <span className="w-6 shrink-0 text-center font-mono text-sm font-semibold text-t2">{row.rank}</span>
          <div className="min-w-0 flex-1">
            <p className="truncate text-sm font-semibold text-t1">
              {row.name}
              {row.active ? <span className="ml-2 rounded-full bg-glass-2 px-2 py-0.5 text-2xs font-semibold text-t2">{t("connected")}</span> : null}
            </p>
            <p className="truncate text-caption text-t3">
              {row.source}
              {row.healthyFor !== null ? ` · ${t("healthy {time}", { time: fmtHealthy(row.healthyFor) })}` : ""}
              {row.healthyFor !== null && failbackMin !== undefined && !row.active
                ? row.healthyFor >= failbackMin * 60 ? ` · ${t("ready to switch back")}` : ` · ${t("switch back after {n} min", { n: failbackMin })}`
                : ""}
            </p>
          </div>
          <Pill tone={row.tone} dot>{row.state}</Pill>
          {onMove && onRemove ? (
            <div className="flex shrink-0 gap-1">
              <Button size="icon" variant="ghost" aria-label={t("Move {name} up", { name: row.name })} disabled={busy || row.rank === 1} onClick={() => onMove(row.id, -1)}>↑</Button>
              <Button size="icon" variant="ghost" aria-label={t("Move {name} down", { name: row.name })} disabled={busy || row.rank === rows.length} onClick={() => onMove(row.id, 1)}>↓</Button>
              <Button size="icon" variant="ghost" aria-label={t("Remove {name}", { name: row.name })} disabled={busy} onClick={() => onRemove(row.id)}>✕</Button>
            </div>
          ) : null}
        </li>
      ))}
    </ol>
  );
}

/**
 * Tunnel › Health & failover: the ordered nodes auto-failover moves along. Every change is saved at once, apart from
 * the screen's Save. `failoverOn` is the Auto-failover switch as it stands on the screen; off, the order is shown
 * dimmed, because nothing follows it.
 */
export function FailoverOrderCard({ failoverOn, failbackMin }: { failoverOn: boolean; failbackMin?: number }) {
  const queryClient = useQueryClient();
  const status = useQuery(queries.status());
  const failover = usePolledQuery(queries.failover(), SLOW_POLL_MS);
  const nodes = usePolledQuery(queries.nodes(), SLOW_POLL_MS);
  const health = usePolledQuery(queries.nodeHealth(), SLOW_POLL_MS);
  const subs = usePolledQuery(queries.subs(), SLOW_POLL_MS);
  const [pick, setPick] = useState("");
  const putOrder = useApiWrite("putFailoverOrder");
  const write = useMutation({
    mutationFn: (order: number[]) => putOrder(order),
    onSuccess: (saved) => queryClient.setQueryData<FailoverState>(keys.failover, saved),
    onError: (error) => { void queryClient.invalidateQueries({ queryKey: keys.failover }); notifyError(error, t("the failover order was not saved")); },
  });

  const fallback = cardFallback([failover, nodes, health, subs], t("The failover order did not load"), "h-44");
  const order = failover.data?.order ?? [];
  const rows = failover.data
    ? failoverRows(failover.data, nodes.data ?? [], health.data ?? [], subs.data ?? [], status.data?.active_node_id ?? null, serverNow())
    : [];
  const candidates = (nodes.data ?? []).filter((n) => !order.includes(n.id));

  return (
    <GlassCard aria-label={t("Failover order")} className="flex flex-col gap-3">
      <CardHeader
        title={t("Failover order")}
        detail={<Pill>{t("priority")}</Pill>}
        aside={<span className="text-caption text-t3">{t("{n} {n|node|nodes} · saved as you change it", { n: rows.length })}</span>}
        className="mb-0"
      />
      <p className="-mt-1 text-sm text-t2">
        {t("Takes priority over the automatic pick: while this list has nodes, failover moves only along it, top to bottom. Empty, it picks the healthiest server from all.")}
      </p>
      {!failoverOn ? <p className="text-xs text-warn">{t("Auto-failover is off, so nothing follows this order until it is turned on.")}</p> : null}
      {fallback ?? (
        <div className={cn("flex flex-col gap-3", !failoverOn && "opacity-60")}>
          {rows.length === 0 ? (
            <p className="text-sm text-t3">{t("Empty — the automatic pick is in use. Add nodes to make failover follow your order instead.")}</p>
          ) : (
            <FailoverListView rows={rows} failbackMin={failbackMin} busy={write.isPending}
              onMove={(id, delta) => write.mutate(moved(order, id, delta))}
              onRemove={(id) => write.mutate(order.filter((n) => n !== id))} />
          )}
          <div className="flex gap-2">
            <Select aria-label={t("Node to add")} className="min-w-0 flex-1" value={pick} onChange={(e) => setPick(e.target.value)} disabled={candidates.length === 0}>
              <option value="">{candidates.length === 0 ? t("every node is on the list") : t("Add a node…")}</option>
              {candidates.map((n) => <option key={n.id} value={n.id}>{n.name} · {nodeSource(n, subs.data ?? [])}</option>)}
            </Select>
            <Button disabled={!pick || write.isPending} onClick={() => { write.mutate([...order, Number(pick)]); setPick(""); }}>{t("Add")}</Button>
          </div>
          <p className="text-xs leading-relaxed text-t2">
            {t("When the connected node fails, the service moves to the first node below it that is up, skipping any that are down. Once a higher node has been healthy for the set time, it moves back. Nodes not on the list are never used while it has entries; if every listed node is down, it stays put.")}
          </p>
        </div>
      )}
    </GlassCard>
  );
}
