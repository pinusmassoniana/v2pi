import { useQuery } from "@tanstack/react-query";
import { Activity, ChevronDown, Ellipsis } from "lucide-react";
import type { Node, NetworkBrief, Status } from "../../api/client";
import { queries } from "../../api/keys";
import { NetDot } from "../../components/data/NetDot";
import { Button } from "../../components/ui/Button";
import {
  DropdownMenu, DropdownMenuContent, DropdownMenuItem, DropdownMenuSeparator, DropdownMenuTrigger, useAfterMenu,
} from "../../components/ui/DropdownMenu";
import { cn } from "../../lib/cn";
import { useNetworkConnect, useNodeConnection, useNodeRemoval, useNodeTest } from "./useNodeActions";
import { t } from "../../i18n";

// A row subscribes to the network briefs only: a status poll that changes nothing else re-renders no row.
const selectNetworks = (status: Status) => status.networks;

/** Which networks run on this node right now (and whose copy it is), once there are several networks. */
export function NetworkUse({ node }: { node: Node }) {
  const networks = useQuery({ ...queries.status(), select: selectNetworks }).data ?? [];
  if (networks.length < 2) return null;
  const owner = node.network_id ? networks.find((n) => n.id === node.network_id) : undefined;
  return (
    <>
      {networks.filter((n) => n.active_node_id === node.id).map((n) => (
        <span key={n.id} className="inline-flex items-center gap-1 rounded-full border border-ok/30 bg-ok/10 px-1.5 text-2xs font-semibold text-ok">
          <NetDot accent={n.accent} className="size-1.5" />{n.name}
        </span>
      ))}
      {owner ? <span className="rounded-full border border-line px-1.5 text-2xs text-t3">{t("{name}'s copy", { name: owner.name })}</span> : null}
    </>
  );
}

/** Connect split by network: one item per network that may use this node; a network already on it disconnects. */
function ConnectMenu({ node, networks, disabled, reason }: { node: Node; networks: NetworkBrief[]; disabled: boolean; reason: string | null }) {
  const actions = useNetworkConnect(node);
  // A per-network subscription copy belongs to one network only.
  const nets = node.network_id ? networks.filter((n) => n.id === node.network_id) : networks;
  const here = nets.filter((n) => n.active_node_id === node.id);
  return (
    <DropdownMenu>
      <DropdownMenuTrigger asChild>
        <Button size="sm" variant={here.length ? "secondary" : "primary"} disabled={disabled || actions.busy} title={reason ?? undefined} aria-label={t("Connect {name}", { name: node.name })}>
          {actions.busy ? t("Working…") : here.length ? t("Connected · {n}", { n: here.length }) : t("Connect")}<ChevronDown size={14} aria-hidden />
        </Button>
      </DropdownMenuTrigger>
      <DropdownMenuContent className="min-w-64">
        <p className="px-2.5 pb-1 pt-1.5 text-2xs font-semibold uppercase tracking-[.07em] text-t3">{t("Connect in network")}</p>
        {nets.map((n) => {
          const on = n.active_node_id === node.id;
          return (
            <DropdownMenuItem key={n.id} onSelect={() => (on ? actions.disconnect(n.id) : actions.connect(n.id, n.name))}
              hint={on ? t("connected here · select to disconnect") : n.active_node_id ? t("switches this network") : t("not connected")} className={on ? "text-ok" : undefined}>
              <NetDot accent={n.accent} className="size-2" />{n.name}
              {on ? <span aria-hidden className="ml-auto">✓</span> : null}
            </DropdownMenuItem>
          );
        })}
      </DropdownMenuContent>
    </DropdownMenu>
  );
}

/** Edit, Clone and Export open a form or dialog the screen owns; each item shows only when its handler is given. */
export interface NodeMenuCallbacks {
  onEdit?: (node: Node) => void;
  onClone?: (node: Node) => void;
  onExport?: (node: Node) => void;
}

export const NO_MENU_CALLBACKS: NodeMenuCallbacks = {};

export const DISCONNECT_FIRST = t("Disconnect first");

export interface NodeRowActionsProps {
  node: Node;
  active: boolean;
  menu?: NodeMenuCallbacks;
  /** Phone cards show Connect and Test only; editing lives on the node page. */
  withMenu?: boolean;
  className?: string;
}

/** N6, N7 and the ⋯ menu (N13–N16): Connect or Disconnect, Test, then Edit, Clone, Export and Delete or Detach. */
export function NodeRowActions({ node, active, menu = NO_MENU_CALLBACKS, withMenu = true, className }: NodeRowActionsProps) {
  const connection = useNodeConnection(node, active);
  const test = useNodeTest(node);
  const removal = useNodeRemoval();
  // Let the menu close and hand focus back before an item opens a dialog of its own.
  const { after: afterMenu, onCloseAutoFocus } = useAfterMenu();
  const manual = node.subscription_id === null;
  const { onEdit, onClone, onExport } = menu;
  const networks = useQuery({ ...queries.status(), select: selectNetworks }).data ?? [];   // the shell polls status; this reads the cache

  return (
    <div className={cn("flex items-center justify-end gap-1.5", className)}>
      {networks.length > 1 ? (
        <ConnectMenu node={node} networks={networks} disabled={connection.disabled} reason={connection.reason} />
      ) : (
        <Button
          size="sm"
          variant={active ? "danger" : "primary"}
          disabled={connection.disabled}
          title={connection.reason ?? undefined}
          aria-label={t("{action} {name}", { action: connection.label, name: node.name })}
          onClick={connection.toggle}
        >
          {connection.label}
        </Button>
      )}
      <Button
        size="icon"
        className="size-8"
        disabled={test.busy}
        aria-label={test.busy ? t("Testing {name}", { name: node.name }) : t("Test {name}", { name: node.name })}
        title={t("Test: TCP, HTTP and a real request through this node")}
        onClick={test.run}
      >
        <Activity size={15} aria-hidden className={test.busy ? "animate-pulse" : undefined} />
      </Button>
      {withMenu ? (
        <DropdownMenu>
          <DropdownMenuTrigger asChild>
            <Button size="icon" variant="ghost" className="size-8" aria-label={t("More actions for {name}", { name: node.name })}>
              <Ellipsis size={16} aria-hidden />
            </Button>
          </DropdownMenuTrigger>
          <DropdownMenuContent onCloseAutoFocus={onCloseAutoFocus}>
            {onEdit ? (
              <DropdownMenuItem disabled={active} hint={active ? DISCONNECT_FIRST : undefined} onSelect={() => afterMenu(() => onEdit(node))}>
                {t("Edit")}
              </DropdownMenuItem>
            ) : null}
            {onClone ? <DropdownMenuItem onSelect={() => afterMenu(() => onClone(node))}>{t("Clone")}</DropdownMenuItem> : null}
            {onExport ? <DropdownMenuItem onSelect={() => afterMenu(() => onExport(node))}>{t("Export")}</DropdownMenuItem> : null}
            {onEdit || onClone || onExport ? <DropdownMenuSeparator /> : null}
            {manual ? (
              <DropdownMenuItem
                disabled={active || removal.busy}
                hint={active ? DISCONNECT_FIRST : undefined}
                onSelect={() => afterMenu(() => void removal.deleteNode(node))}
                className="text-bad"
              >
                {t("Delete…")}
              </DropdownMenuItem>
            ) : (
              <DropdownMenuItem disabled={removal.busy} onSelect={() => afterMenu(() => void removal.detachNode(node))}>
                {t("Detach to Servers")}
              </DropdownMenuItem>
            )}
          </DropdownMenuContent>
        </DropdownMenu>
      ) : null}
    </div>
  );
}
