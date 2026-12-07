// Tunnel › Failover list: the priority list as rows, joined with node, subscription and health data. Pure and unit-tested.
import type { FailoverState, Node, NodeHealth, Subscription } from "../../api/client";
import type { PillTone } from "../../components/ui/Pill";
import { t } from "../../i18n";

export interface FailoverRow {
  id: number;
  rank: number;
  name: string;
  source: string;
  active: boolean;
  tone: PillTone;
  state: string;
  /** Seconds of unbroken successful real checks, or null when the node is not currently passing. */
  healthyFor: number | null;
}

/** Where a node came from: its subscription's name, or "manual" for a server added by hand. */
export function nodeSource(node: Node, subs: readonly Subscription[]): string {
  if (node.subscription_id === null) return t("manual");
  return subs.find((sub) => sub.id === node.subscription_id)?.name ?? t("subscription");
}

function stateOf(health: NodeHealth | undefined): { tone: PillTone; state: string } {
  if (!health || health.last_real_ok === null) return { tone: "neutral", state: t("not checked yet") };
  if (health.last_real_ok) return { tone: "ok", state: health.last_real_ms !== null ? t("up · {ms} ms", { ms: health.last_real_ms }) : t("up") };
  return { tone: "bad", state: t("down · {n} failed", { n: health.fail_count }) };
}

export function failoverRows(
  failover: Pick<FailoverState, "order" | "ok_since">, nodes: readonly Node[], health: readonly NodeHealth[], subs: readonly Subscription[],
  activeId: number | null, nowMs: number,
): FailoverRow[] {
  const rows: FailoverRow[] = [];
  for (const id of failover.order) {
    const node = nodes.find((n) => n.id === id);
    if (!node) continue;
    const since = failover.ok_since[String(id)];
    rows.push({
      id, rank: rows.length + 1, name: node.name, source: nodeSource(node, subs), active: id === activeId,
      ...stateOf(health.find((h) => h.node_id === id)),
      healthyFor: since === undefined ? null : Math.max(0, Math.round(nowMs / 1000 - since)),
    });
  }
  return rows;
}

/** "12 min" / "1 h 5 min" / "< 1 min". */
export function fmtHealthy(seconds: number): string {
  const min = Math.floor(seconds / 60);
  if (min < 1) return t("< 1 min");
  return min < 60 ? t("{m} min", { m: min }) : t("{h} h {m} min", { h: Math.floor(min / 60), m: min % 60 });
}

/** The order with one node moved by `delta` places (clamped). */
export function moved(order: readonly number[], id: number, delta: number): number[] {
  const from = order.indexOf(id);
  const to = Math.max(0, Math.min(order.length - 1, from + delta));
  const next = [...order];
  if (from < 0 || from === to) return next;
  next.splice(from, 1);
  next.splice(to, 0, id);
  return next;
}

// --- Add-nodes picker: country (from the flag in the name, else the last egress check) and subscription ---

/** "DE" from the first flag emoji in a name (two regional-indicator letters), or null. */
export function flagCountry(name: string): string | null {
  const match = /([\u{1F1E6}-\u{1F1FF}])([\u{1F1E6}-\u{1F1FF}])/u.exec(name);
  if (!match) return null;
  return String.fromCharCode(...[match[1]!, match[2]!].map((c) => c.codePointAt(0)! - 0x1f1e6 + 65));
}

/** The node's country: its name's flag, else where its last check came out, else null. */
export function nodeCountry(node: Node, health: NodeHealth | undefined): string | null {
  return flagCountry(node.name) ?? health?.egress_cc?.toUpperCase() ?? null;
}

/** "🇩🇪" for "DE". */
export function flagOf(code: string): string {
  return String.fromCodePoint(...[...code].map((c) => 0x1f1e6 + c.charCodeAt(0) - 65));
}

/** The country's name in the interface language ("Germany" / "Германия"); the code itself if unknown. */
export function countryName(code: string, lang: string): string {
  try {
    return new Intl.DisplayNames([lang], { type: "region" }).of(code) ?? code;
  } catch {
    return code;
  }
}

export interface PickerNode { id: number; name: string; source: string; tone: PillTone; state: string; country: string | null; subId: number | null; }
export interface PickerGroup { country: string | null; label: string; nodes: PickerNode[]; }
/** `country: null` picks the nodes whose country is not known. */
export interface PickerFilter { query: string; sub: number | "all" | "manual"; country: string | null | "all"; }

export function pickerNodes(
  candidates: readonly Node[], health: readonly NodeHealth[], subs: readonly Subscription[],
): PickerNode[] {
  return candidates.map((node) => {
    const h = health.find((row) => row.node_id === node.id);
    return { id: node.id, name: node.name, source: nodeSource(node, subs), country: nodeCountry(node, h), subId: node.subscription_id, ...stateOf(h) };
  });
}

function matches(node: PickerNode, filter: Omit<PickerFilter, "country">): boolean {
  if (filter.sub === "manual" ? node.subId !== null : filter.sub !== "all" && node.subId !== filter.sub) return false;
  const q = filter.query.trim().toLowerCase();
  return !q || node.name.toLowerCase().includes(q) || node.source.toLowerCase().includes(q);
}

/** Countries among what the search and subscription leave, with counts, most nodes first; unknown last. */
export function countryCounts(nodes: readonly PickerNode[], filter: PickerFilter, lang: string): { country: string | null; label: string; n: number }[] {
  const counts = new Map<string | null, number>();
  for (const node of nodes) if (matches(node, filter)) counts.set(node.country, (counts.get(node.country) ?? 0) + 1);
  return [...counts].map(([country, n]) => ({ country, n, label: country ? countryName(country, lang) : t("unknown country") }))
    .sort((a, b) => (a.country === null ? 1 : 0) - (b.country === null ? 1 : 0) || b.n - a.n || a.label.localeCompare(b.label, lang));
}

/** The filtered nodes grouped by country, countries by name and nodes by name; unknown country last. */
export function pickerGroups(nodes: readonly PickerNode[], filter: PickerFilter, lang: string): PickerGroup[] {
  const groups = new Map<string | null, PickerNode[]>();
  for (const node of nodes) {
    if (!matches(node, filter) || (filter.country !== "all" && node.country !== filter.country)) continue;
    groups.set(node.country, [...(groups.get(node.country) ?? []), node]);
  }
  return [...groups].map(([country, list]) => ({
    country, label: country ? countryName(country, lang) : t("unknown country"),
    nodes: list.sort((a, b) => a.name.localeCompare(b.name, lang, { numeric: true })),
  })).sort((a, b) => (a.country === null ? 1 : 0) - (b.country === null ? 1 : 0) || a.label.localeCompare(b.label, lang));
}
