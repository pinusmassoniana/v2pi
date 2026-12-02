import { useQueryClient } from "@tanstack/react-query";
import { useEffect } from "react";
import type { NetworkBrief } from "../../api/client";
import { useNetworkScope } from "../../api/scope";
import { NetDot } from "../../components/data/NetDot";
import { cn } from "../../lib/cn";

/** Which network a per-network screen shows and edits. Hidden while there is only one. */
export function NetSwitcher({ networks }: { networks?: NetworkBrief[] }) {
  const [scope, setScope] = useNetworkScope();
  const queryClient = useQueryClient();
  const pick = (id: number) => {
    if (id === scope) return;
    setScope(id);
    // Every cached read belongs to the old network: drop it rather than show it under the new name.
    void queryClient.resetQueries();
  };
  // A deleted network (or a stale bookmark) falls back to network 1.
  useEffect(() => {
    if (networks && !networks.some((n) => n.id === scope)) pick(1);
  });
  if (!networks || networks.length < 2) return null;
  return (
    <div className="glass inline-flex max-w-full gap-0.5 self-start overflow-x-auto rounded-xl p-1" role="tablist" aria-label="Network">
      {networks.map((n) => (
        <button
          key={n.id} type="button" role="tab" aria-selected={n.id === scope} onClick={() => pick(n.id)}
          className={cn("flex min-h-9 items-center gap-2 whitespace-nowrap rounded-lg px-3 text-xs font-semibold text-t3 hover:text-t1",
            n.id === scope && "bg-glass-2 text-t1 shadow-[inset_0_0_0_1px_var(--line)]")}
        >
          <NetDot accent={n.accent} />{n.name}
          {n.vlan_id ? <span className="font-mono text-2xs text-t3">VLAN {n.vlan_id}</span> : null}
        </button>
      ))}
    </div>
  );
}

/** Screens that show one network's settings, so the switcher sits above them. */
export const SCOPED_PATHS = ["/tunnel/routing", "/tunnel/anti-dpi", "/tunnel/health", "/tunnel/failover", "/system/logs"];
