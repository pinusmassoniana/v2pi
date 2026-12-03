import { useMutation, useQueryClient } from "@tanstack/react-query";
import type { Status } from "../../api/client";
import { CONNECTION_WRITE, useApiWrite, useConnectionBusy } from "../../api/invalidation";
import { keys } from "../../api/keys";
import type { Tone } from "../../components/data/types";
import { NetDot } from "../../components/data/NetDot";
import { Toggle } from "../../components/ui/Toggle";
import { notifyError } from "../../components/ui/Toaster";
import { xrayLabel } from "../../features/home/derive";
import { cn } from "../../lib/cn";
import { t } from "../../i18n";

const TEXT: Record<Tone, string> = { ok: "text-ok", warn: "text-warn", bad: "text-bad", neutral: "text-t3" };

// The xray state is an enum compared in code; only its text is translated.
const XRAY_TEXT: Record<ReturnType<typeof xrayLabel>["label"], string> = {
  RUNNING: t("RUNNING"), RECONNECTING: t("RECONNECTING"), STOPPED: t("STOPPED"), "—": "—",
};

export function XrayCard({ status, className }: { status?: Status; className?: string }) {
  // The same reading as Home's xray chip: running wins, then a supervisor error, then stopped.
  const xray = xrayLabel(status);
  const running = xray.label === "RUNNING";
  const queryClient = useQueryClient();
  const start = useApiWrite("xrayStart");
  const stop = useApiWrite("xrayStop");
  const busy = useConnectionBusy();
  const toggle = useMutation({
    mutationKey: CONNECTION_WRITE,
    mutationFn: async (on: boolean) => {
      await (on ? start() : stop());
      // The write succeeded: show the new state now instead of flicking back to the old one until the
      // status refetch (already started by the write's invalidation) lands — and stay busy until it has.
      queryClient.setQueryData<Status>(keys.status, (old) => (old ? { ...old, running: on, xray_state: on ? "working" : "stopped" } : old));
      await queryClient.getQueryCache().find({ queryKey: keys.status, exact: true })?.promise?.catch(() => undefined);
    },
    onError: (error) => notifyError(error, t("xray-core toggle failed")),
  });
  const nets = status?.networks ?? [];
  return (
    <div className={cn("glass flex flex-col gap-2 rounded-2xl p-3", className)}>
      <div className="flex items-center gap-3">
        <div className="min-w-0">
          <p className="text-xs font-semibold text-t1">xray-core</p>
          <p className={cn("text-caption font-semibold tracking-wide", TEXT[xray.tone])}>{XRAY_TEXT[xray.label]}</p>
        </div>
        <div className="ml-auto">
          <Toggle label="xray-core" checked={running} disabled={!status || busy} onCheckedChange={(on) => toggle.mutate(on)} />
        </div>
      </div>
      {nets.length > 1 ? (
        <ul aria-label={t("xray per network")} className="flex flex-col gap-1 border-t border-line pt-2">
          {nets.map((n) => (
            <li key={n.id} className="flex items-center gap-2 text-caption text-t2">
              <NetDot accent={n.accent} className="size-2" />{n.name}
              <span className={cn("ml-auto font-semibold", n.xray_running ? "text-ok" : "text-t3")}>{n.xray_running ? t("running") : t("stopped")}</span>
            </li>
          ))}
        </ul>
      ) : null}
    </div>
  );
}
