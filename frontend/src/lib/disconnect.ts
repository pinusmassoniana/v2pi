import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useCallback } from "react";
import { CONNECTION_BUSY, CONNECTION_WRITE, isConnectionBusy, useApiWrite } from "../api/invalidation";
import { confirm } from "../components/confirm";
import { notifyError, notifyOk } from "../components/ui/Toaster";
import { t } from "../i18n";

/** The Disconnect confirmation, word for word, wherever it is asked. */
export function disconnectMessage(name: string): string {
  return t("Disconnect from {name}? Devices lose the tunnel until a node is connected again.", { name });
}

/**
 * Disconnect, the same everywhere (Home's status block, a Nodes row, card, detail or form banner): ask first; since
 * another connection write may have started while the question was open, check again before sending; then
 * disconnect as a connection write (CONNECTION_WRITE), so every connection control waits for it.
 */
export function useDisconnect() {
  const queryClient = useQueryClient();
  const disconnectWrite = useApiWrite("disconnect");
  const { mutate, isPending } = useMutation({
    mutationKey: CONNECTION_WRITE,
    mutationFn: ({ id, net }: { id: number; name: string; net?: number }) => (net === undefined ? disconnectWrite(id) : disconnectWrite(id, net)),
    onSuccess: (_result, { name }) => notifyOk(t("Disconnected from {name}", { name })),
    onError: (error) => notifyError(error, t("disconnect failed")),
  });
  /** `net` disconnects one network (Servers' Connect menu); omitted, the current scope. */
  const disconnect = useCallback(async (id: number, name: string, net?: number) => {
    if (!(await confirm(disconnectMessage(name), { confirmLabel: t("Disconnect") }))) return;
    if (isConnectionBusy(queryClient)) {
      notifyError(null, CONNECTION_BUSY);
      return;
    }
    mutate({ id, name, net });
  }, [queryClient, mutate]);
  return { disconnect, busy: isPending };
}
