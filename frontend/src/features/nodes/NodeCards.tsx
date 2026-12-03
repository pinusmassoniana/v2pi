import { Link } from "@tanstack/react-router";
import { memo, type ReactNode } from "react";
import type { Node, NodeHealth } from "../../api/client";
import { Ago } from "../../components/data/Ago";
import { cn } from "../../lib/cn";
import { flagEmoji } from "../../lib/flag";
import { everProbed, type ConnectedState } from "../../lib/nodeHealth";
import { bestReading } from "./list";
import type { NodeListProps } from "./NodeTable";
import { NodeRowActions } from "./NodeRowActions";
import { ActiveLine, ActiveRealPill, FailBadge, ProbePill, StaleBadge } from "./probe";
import { detailLinkSearch } from "./search";
import { t } from "../../i18n";

interface CardProps {
  node: Node;
  health: NodeHealth | undefined;
  active: boolean;
  activeSince: number | null;
  /** The active card's connection; null on every other card. */
  connection: ConnectedState | null;
  dense: boolean;
  /** Select mode: a checkbox instead of the buttons. Null outside it. */
  selected: boolean | null;
  onToggle: (id: number) => void;
}

const noToggle = () => {};

/** "real 42 ms · 5 s ago", "checked 12 min ago", or "not probed". The age ticks on its own (Ago). */
function readingLine(health: NodeHealth | undefined): ReactNode {
  const checkedAt = health?.checked_at;
  if (!everProbed(checkedAt)) return t("not probed");
  const reading = bestReading(health);
  return reading ? (
    <>{t(reading.label)} {reading.ms} ms · <Ago at={checkedAt} /></>
  ) : (
    <>{t("checked")} <Ago at={checkedAt} /></>
  );
}

/**
 * A card is a link to the node's page with its own buttons on top: the link covers the card, the content lets
 * taps through, and only the buttons take them back.
 */
const NodeCard = memo(function NodeCard({ node, health, active, activeSince, connection, dense, selected, onToggle }: CardProps) {
  const flag = flagEmoji(health?.egress_cc);
  const failCount = active ? (health?.fail_count ?? 0) : 0;
  return (
    <li
      data-node-id={node.id}
      data-node-name={node.name}
      data-active={active || undefined}
      data-stale={node.stale || undefined}
      className={cn("glass relative", dense ? "p-2.5" : "p-3.5", node.stale && "opacity-55", active && "shadow-[0_0_0_2px_var(--g2)]")}
    >
      <Link
        to="/nodes/$nodeId"
        params={{ nodeId: String(node.id) }}
        search={detailLinkSearch}
        aria-label={node.name}
        className="absolute inset-0 rounded-[18px] focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-g2"
      />
      <div className="pointer-events-none relative flex items-start gap-3">
        {selected !== null ? (
          <input
            type="checkbox"
            aria-label={t("Select {name}", { name: node.name })}
            checked={selected}
            onChange={() => onToggle(node.id)}
            className="pointer-events-auto mt-0.5 size-5 shrink-0 accent-g2"
          />
        ) : null}
        <div className="min-w-0 flex-1">
          <p className="flex min-w-0 items-center gap-1.5 text-sm font-semibold text-t1">
            <span className="truncate">{flag ? `${flag} ` : ""}{node.name}</span>
            {node.stale ? <StaleBadge /> : null}
            {failCount > 0 ? <FailBadge count={failCount} /> : null}
          </p>
          {active && connection ? <ActiveLine state={connection} since={activeSince} className="text-caption" /> : null}
          <div className="mt-1.5 flex flex-wrap gap-1">
            <ProbePill label="TCP" ok={health?.last_tcp_ok} ms={health?.last_tcp_ms} />
            <ProbePill label="HTTP" ok={health?.last_http_ok} ms={health?.last_http_ms} />
            {active ? <ActiveRealPill label={t("real")} nodeId={node.id} health={health} /> : <ProbePill label={t("real")} ok={health?.last_real_ok} ms={health?.last_real_ms} />}
          </div>
          <p className="mt-1 truncate text-caption text-t3">{readingLine(health)}</p>
        </div>
        {selected === null ? <NodeRowActions node={node} active={active} withMenu={false} className="pointer-events-auto" /> : null}
      </div>
    </li>
  );
});

/** N5 on a phone: one card per node; in select mode a "select all shown" checkbox above them. */
export function NodeCards({ rows, health, activeId, activeSince, connection, dense, selection }: NodeListProps) {
  return (
    <>
      {selection ? (
        <label className="flex min-h-11 items-center gap-2.5 px-1 text-sm text-t2">
          <input
            type="checkbox"
            checked={selection.state === "all"}
            ref={(input) => { if (input) input.indeterminate = selection.state === "some"; }}
            onChange={selection.onToggleAll}
            className="size-5 accent-g2"
          />
          {t("Select all shown")}
        </label>
      ) : null}
      <ul aria-label={t("Nodes")} data-dense={dense || undefined} className="flex flex-col gap-2">
        {rows.map((node) => (
          <NodeCard
            key={node.id}
            node={node}
            health={health.get(node.id)}
            active={node.id === activeId}
            activeSince={node.id === activeId ? activeSince : null}
            connection={node.id === activeId ? connection : null}
            dense={dense}
            selected={selection ? selection.selected.has(node.id) : null}
            onToggle={selection?.onToggle ?? noToggle}
          />
        ))}
      </ul>
    </>
  );
}
