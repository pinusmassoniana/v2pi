import { Copy, Download, Ellipsis, Eye, EyeOff, Plus } from "lucide-react";
import { memo, useId, useState, type FormEvent } from "react";
import type { RwClient } from "../../api/client";
import { RW_WRITE, useConnectionBusy, useWriting } from "../../api/invalidation";
import { Chip } from "../../components/data/Chip";
import { Button } from "../../components/ui/Button";
import { DropdownMenu, DropdownMenuContent, DropdownMenuItem, DropdownMenuTrigger, useAfterMenu } from "../../components/ui/DropdownMenu";
import { Input } from "../../components/ui/Input";
import { Sheet, SheetContent } from "../../components/ui/Sheet";
import { cn } from "../../lib/cn";
import { maskUuid } from "./revocation";
import { Rich } from "./RwFields";
import { MAX_CLIENTS, clientNameIssue } from "./rwForm";
import type { RwClientActions, RwClientCallbacks } from "./useRwClientActions";
import { t } from "../../i18n";

export const CLIENTS_NOTE = (
  <Rich
    strong="text-t1"
    text={t("**Suspend** revokes a device now and keeps its uuid. Use it for a lost phone, where Remove would mean reissuing everything. **.conf** is the full Shadowrocket config, routing rules included, so LAN access works without hand-editing anything. Download it while you are on this network; there is deliberately no public subscription URL. **Copy link** is the plain `vless://` fallback for any other client.")}
  />
);

/**
 * A client uuid is a credential: its first four characters and dots until Reveal, which turns into Hide on the same
 * button. The whole uuid is in the page only while revealed — never in a title or an attribute — and a row hides it
 * again whenever the screen is left (the state is the row's own).
 */
export function MaskedUuid({ client }: { client: RwClient }) {
  const [revealed, setRevealed] = useState(false);
  return (
    <span className="inline-flex min-w-0 items-center gap-1.5">
      {revealed ? (
        <span className="break-all font-mono text-xs text-t1">{client.id}</span>
      ) : (
        <span className="font-mono text-xs text-t2">
          <span aria-hidden>{maskUuid(client.id)}</span>
          <span className="sr-only">{t("uuid hidden")}</span>
        </span>
      )}
      <Button size="sm" variant="ghost" aria-label={t("Reveal uuid of {name}", { name: client.email })} aria-pressed={revealed} className="h-6 px-1.5 text-caption" onClick={() => setRevealed((value) => !value)}>
        {revealed ? <EyeOff size={12} aria-hidden /> : <Eye size={12} aria-hidden />}
        {revealed ? t("Hide") : t("Reveal")}
      </Button>
    </span>
  );
}

export function ClientStatus({ client }: { client: RwClient }) {
  return client.enabled ? <Chip tone="ok">{t("active")}</Chip> : <Chip tone="neutral" plain className="font-semibold uppercase tracking-wide">{t("suspended")}</Chip>;
}

/** Busy flags every row reads: any remote-access write (it also holds the reads), and any connection write for the writes. */
export function useClientBusy() {
  const writing = useWriting(RW_WRITE);
  const connectionBusy = useConnectionBusy();
  return { reads: writing, writes: writing || connectionBusy };
}

const ClientRow = memo(function ClientRow({ client, actions, reads, writes }: { client: RwClient; actions: RwClientCallbacks; reads: boolean; writes: boolean }) {
  return (
    <tr data-client={client.email} className="border-t border-line">
      <td className="py-2 pr-3 text-body font-semibold text-t1">{client.email}</td>
      <td className="py-2 pr-3"><ClientStatus client={client} /></td>
      <td className="py-2 pr-3"><MaskedUuid client={client} /></td>
      <td className="py-2">
        <div data-client-actions className="flex flex-wrap justify-end gap-1.5">
          {client.enabled ? (
            <Button size="sm" aria-label={t("Suspend {name}", { name: client.email })} disabled={writes} onClick={() => actions.onSuspend(client)}>{t("Suspend")}</Button>
          ) : (
            <Button size="sm" aria-label={t("Resume {name}", { name: client.email })} disabled={writes} onClick={() => actions.onResume(client)}>{t("Resume")}</Button>
          )}
          <Button size="sm" aria-label={t("Download .conf for {name}", { name: client.email })} disabled={reads} onClick={() => actions.onConfig(client)}><Download size={13} aria-hidden />.conf</Button>
          <Button size="sm" aria-label={t("Copy link for {name}", { name: client.email })} disabled={reads} onClick={() => actions.onCopyLink(client)}><Copy size={13} aria-hidden />{t("Copy link")}</Button>
          <Button size="sm" variant="danger" aria-label={t("Remove {name}", { name: client.email })} disabled={writes} onClick={() => actions.onRemove(client)}>{t("Remove")}</Button>
        </div>
      </td>
    </tr>
  );
});

/** Desktop: the clients as a real table with column headers; every row's actions named with the client. */
export function ClientsTable({ clients, actions }: { clients: readonly RwClient[]; actions: RwClientCallbacks }) {
  const busy = useClientBusy();
  if (clients.length === 0) return <p className="py-2 text-sm text-t3">{t("No clients yet.")}</p>;
  return (
    <div className="overflow-x-auto">
      <table aria-label={t("Clients")} className="w-full text-left">
        <thead>
          <tr className="text-2xs font-semibold uppercase tracking-wide text-t3">
            <th scope="col" className="pb-1.5 pr-3 font-semibold">{t("Name")}</th>
            <th scope="col" className="pb-1.5 pr-3 font-semibold">{t("Status")}</th>
            <th scope="col" className="pb-1.5 pr-3 font-semibold">UUID</th>
            <th scope="col" className="pb-1.5 text-right font-semibold">{t("Actions")}</th>
          </tr>
        </thead>
        <tbody>
          {clients.map((client) => <ClientRow key={client.id} client={client} actions={actions} reads={busy.reads} writes={busy.writes} />)}
        </tbody>
      </table>
    </div>
  );
}

const ClientCard = memo(function ClientCard({ client, actions, reads, writes }: { client: RwClient; actions: RwClientCallbacks; reads: boolean; writes: boolean }) {
  // Remove's question and Resume's opens only once the menu has closed and given focus back to its trigger.
  const { after, onCloseAutoFocus } = useAfterMenu();
  return (
    <li aria-label={client.email} data-client={client.email} className="glass flex flex-col gap-2 bg-solid p-3">
      <div className="flex items-center gap-2">
        <span className="min-w-0 flex-1 truncate text-sm font-semibold text-t1">{client.email}</span>
        <ClientStatus client={client} />
        <DropdownMenu>
          <DropdownMenuTrigger asChild>
            <Button size="icon" variant="ghost" className="size-8" aria-label={t("More actions for {name}", { name: client.email })} disabled={writes}><Ellipsis size={16} aria-hidden /></Button>
          </DropdownMenuTrigger>
          <DropdownMenuContent onCloseAutoFocus={onCloseAutoFocus}>
            {client.enabled ? (
              <DropdownMenuItem onSelect={() => actions.onSuspend(client)}>{t("Suspend")}</DropdownMenuItem>
            ) : (
              <DropdownMenuItem onSelect={() => after(() => actions.onResume(client))}>{t("Resume")}</DropdownMenuItem>
            )}
            <DropdownMenuItem className="text-bad" onSelect={() => after(() => actions.onRemove(client))}>{t("Remove…")}</DropdownMenuItem>
          </DropdownMenuContent>
        </DropdownMenu>
      </div>
      <MaskedUuid client={client} />
      <div data-client-actions className="grid grid-cols-2 gap-2">
        <Button size="sm" aria-label={t("Download .conf for {name}", { name: client.email })} disabled={reads} onClick={() => actions.onConfig(client)}><Download size={13} aria-hidden />.conf</Button>
        <Button size="sm" aria-label={t("Copy link for {name}", { name: client.email })} disabled={reads} onClick={() => actions.onCopyLink(client)}><Copy size={13} aria-hidden />{t("Copy link")}</Button>
      </div>
    </li>
  );
});

/** Phone: a card per device — name, status, masked uuid, .conf and Copy link, and a ⋯ menu for Suspend / Resume and Remove. */
export function ClientCards({ clients, actions }: { clients: readonly RwClient[]; actions: RwClientCallbacks }) {
  const busy = useClientBusy();
  if (clients.length === 0) return <p className="px-1 text-sm text-t3">{t("No clients yet.")}</p>;
  return (
    <ul aria-label={t("Clients")} className="flex flex-col gap-2">
      {clients.map((client) => <ClientCard key={client.id} client={client} actions={actions} reads={busy.reads} writes={busy.writes} />)}
    </ul>
  );
}

/** Phone: Add client opens a sheet with the name field focused; closing it gives focus back to Add client. */
export function AddClientSheet({ actions, count, onClose }: { actions: Pick<RwClientActions, "add">; count: number; onClose: () => void }) {
  return (
    <Sheet open onOpenChange={(open) => { if (!open) onClose(); }}>
      <SheetContent title={t("Add client")}>
        <AddClientForm actions={actions} count={count} onAdded={onClose} />
      </SheetContent>
    </Sheet>
  );
}

/**
 * The add field: a name the gateway accepts (1–40 letters, digits, dot, dash or underscore), checked before anything
 * is sent; Enter submits. The field clears once the client exists.
 */
export function AddClientForm({ actions, count, onAdded, className }: { actions: Pick<RwClientActions, "add">; count: number; onAdded?: () => void; className?: string }) {
  const id = useId();
  const [name, setName] = useState("");
  const [error, setError] = useState<string | null>(null);
  const busy = useClientBusy();

  async function submit(event: FormEvent) {
    event.preventDefault();
    const issue = clientNameIssue(name);
    setError(issue);
    if (issue) return;
    if (await actions.add(name.trim())) {
      setName("");
      onAdded?.();
    }
  }

  return (
    <form onSubmit={(event) => void submit(event)} className={cn("flex flex-col gap-1", className)}>
      <div className="flex items-center gap-2">
        <label htmlFor={id} className="sr-only">{t("Client name")}</label>
        <Input
          id={id} data-add-client value={name} placeholder="iphone" autoComplete="off" spellCheck={false} className="font-mono" disabled={busy.writes || count >= MAX_CLIENTS}
          aria-invalid={error ? true : undefined} aria-describedby={error ? `${id}-error` : undefined}
          onChange={(event) => { setName(event.target.value); setError(null); }}
        />
        <Button type="submit" size="md" disabled={busy.writes || count >= MAX_CLIENTS}><Plus size={14} aria-hidden />{t("Add")}</Button>
      </div>
      {error ? <p id={`${id}-error`} className="text-caption text-bad">{error}</p> : <p className="text-caption text-t3">{t("Enter submits · 1–40 letters, digits, dot, dash or underscore")}</p>}
    </form>
  );
}
