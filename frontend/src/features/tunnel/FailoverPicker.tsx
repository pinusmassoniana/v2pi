import { Plus, Search } from "lucide-react";
import { useMemo, useState } from "react";
import type { Node, NodeHealth, Subscription } from "../../api/client";
import { Button } from "../../components/ui/Button";
import { Input } from "../../components/ui/Input";
import { Pill } from "../../components/ui/Pill";
import { Select } from "../../components/ui/Select";
import { Sheet, SheetContent } from "../../components/ui/Sheet";
import { cn } from "../../lib/cn";
import { getLang, t } from "../../i18n";
import { countryCounts, flagOf, pickerGroups, pickerNodes, type PickerFilter } from "./failoverList";

/**
 * Add nodes to the failover order: search, narrow by subscription and country, tick several, add them in the
 * order they were ticked. Nodes already on the order are not offered.
 */
export function FailoverPicker({ candidates, health, subs, onAdd, onClose }: {
  candidates: readonly Node[]; health: readonly NodeHealth[]; subs: readonly Subscription[];
  onAdd: (ids: number[]) => void; onClose: () => void;
}) {
  const lang = getLang();
  const [filter, setFilter] = useState<PickerFilter>({ query: "", sub: "all", country: "all" });
  const [picked, setPicked] = useState<number[]>([]);
  const nodes = useMemo(() => pickerNodes(candidates, health, subs), [candidates, health, subs]);
  const countries = countryCounts(nodes, filter, lang);
  const groups = pickerGroups(nodes, filter, lang);
  const hasManual = candidates.some((n) => n.subscription_id === null);
  const toggle = (id: number) => setPicked((now) => (now.includes(id) ? now.filter((x) => x !== id) : [...now, id]));
  const chip = (active: boolean) => cn(
    "inline-flex min-h-8 shrink-0 items-center gap-1.5 whitespace-nowrap rounded-full border px-2.5 text-xs font-semibold transition-colors",
    active ? "border-g2 bg-glass-2 text-t1" : "border-line text-t2 hover:text-t1",
  );

  return (
    <Sheet open dirty={picked.length > 0} onOpenChange={(open) => { if (!open) onClose(); }}>
      <SheetContent title={t("Add nodes")}>
        <div className="flex flex-col gap-3">
          <div className="relative">
            <Search size={14} aria-hidden className="pointer-events-none absolute left-3 top-1/2 -translate-y-1/2 text-t3" />
            <Input aria-label={t("Search nodes")} placeholder={t("name or city")} className="pl-8" type="search"
              value={filter.query} onChange={(e) => setFilter({ ...filter, query: e.target.value })}
              autoCapitalize="none" autoCorrect="off" spellCheck={false} />
          </div>
          <Select aria-label={t("Subscription")} value={String(filter.sub)}
            onChange={(e) => {
              const v = e.target.value;
              setFilter({ ...filter, sub: v === "all" || v === "manual" ? v : Number(v), country: "all" });
            }}>
            <option value="all">{t("All subscriptions")}</option>
            {subs.map((s) => <option key={s.id} value={s.id}>{s.name}</option>)}
            {hasManual ? <option value="manual">{t("manual")}</option> : null}
          </Select>
          <div role="group" aria-label={t("Country")} className="-mx-5 flex gap-1.5 overflow-x-auto px-5 pb-1 md:mx-0 md:flex-wrap md:overflow-visible md:px-0 md:pb-0">
            <button type="button" aria-pressed={filter.country === "all"} className={chip(filter.country === "all")}
              onClick={() => setFilter({ ...filter, country: "all" })}>
              {t("All")}
            </button>
            {countries.map((c) => (
              <button key={c.country ?? "?"} type="button" aria-pressed={filter.country === c.country}
                className={chip(filter.country === c.country)}
                onClick={() => setFilter({ ...filter, country: filter.country === c.country ? "all" : c.country })}>
                {c.country ? <span aria-hidden>{flagOf(c.country)}</span> : null}{c.label}
                <span className="font-mono text-t3">{c.n}</span>
              </button>
            ))}
          </div>

          {groups.length === 0 ? (
            <p className="py-6 text-center text-sm text-t3">{t("No nodes match.")}</p>
          ) : groups.map((group) => (
            <section key={group.country ?? "?"} aria-label={group.label}>
              <h3 className="sticky -top-5 z-10 -mx-1 bg-solid px-1 py-1 text-2xs font-semibold uppercase tracking-[.07em] text-t3">
                {group.country ? `${flagOf(group.country)} ` : ""}{group.label} · {group.nodes.length}
              </h3>
              <ul className="flex flex-col divide-y divide-line">
                {group.nodes.map((node) => (
                  <li key={node.id}>
                    <label className="flex min-h-11 cursor-pointer items-center gap-3 py-1.5">
                      <input type="checkbox" className="size-4 shrink-0 accent-g2" checked={picked.includes(node.id)}
                        onChange={() => toggle(node.id)} />
                      <span className="min-w-0 flex-1">
                        <span className="block truncate text-sm text-t1">{node.name}</span>
                        <span className="block truncate text-caption text-t3">{node.source}</span>
                      </span>
                      {picked.includes(node.id) ? (
                        <span className="font-mono text-xs font-semibold text-g2" aria-label={t("added as number {n}", { n: picked.indexOf(node.id) + 1 })}>
                          #{picked.indexOf(node.id) + 1}
                        </span>
                      ) : null}
                      <Pill tone={node.tone} dot>{node.state}</Pill>
                    </label>
                  </li>
                ))}
              </ul>
            </section>
          ))}

          <div className="sticky -bottom-5 z-20 -mx-5 -mb-5 flex justify-end gap-2 border-t border-line bg-solid px-5 py-3">
            <Button onClick={onClose}>{t("Cancel")}</Button>
            <Button variant="primary" disabled={picked.length === 0} onClick={() => { onAdd(picked); onClose(); }}>
              <Plus size={14} aria-hidden />{t("Add ({n})", { n: picked.length })}
            </Button>
          </div>
        </div>
      </SheetContent>
    </Sheet>
  );
}
