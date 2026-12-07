// A4/B1 Devices: which leases are still unpinned, what a pinned device's name and traffic read as,
// and the words the card uses. Pure and unit-tested; no rendering here.
import type { DhcpClient, Reservation } from "../../api/client";
import { compactBytes } from "../../lib/format";
import { sortLeases } from "./leases";
import { t } from "../../i18n";

/** backend ReservationIn.name / MAX_RESERVATIONS */
export const MAX_NAME = 32;

export const PIN_HINT = t(
  "A pinned device always gets the same address from this gateway, which is what lets a routing rule "
  + "and a traffic counter name it. Pinning restarts the segment's DHCP server; devices keep their "
  + "current address until they renew.");

export const UNPIN_CONFIRM = t(
  "Unpin this device? It goes back to any free address, and its traffic stops being counted. "
  + "A routing rule naming that address is left as it is.");

export const NAME_MESSAGE = t("letters, digits and hyphens only");

/** The backend's `_HOSTNAME_RE`, so a name is refused here before it reaches dnsmasq's config. */
const NAME_RE = /^[A-Za-z0-9]([A-Za-z0-9-]{0,30}[A-Za-z0-9])?$/;

export function nameIssue(name: string): string | null {
  const trimmed = name.trim();
  if (!trimmed) return null;                       // a nameless reservation is fine
  return NAME_RE.test(trimmed) ? null : NAME_MESSAGE;
}

/** Leases with no reservation yet, in address order — the ones the card offers a Pin button for. */
export function unpinnedLeases(leases: readonly DhcpClient[], reservations: readonly Reservation[]): DhcpClient[] {
  const pinned = new Set(reservations.map((r) => r.mac.toLowerCase()));
  return sortLeases(leases.filter((lease) => !pinned.has(lease.mac.toLowerCase())));
}

/** What a pinned device is called: its own name, else the hostname its lease carries, else its address. */
export function deviceLabel(reservation: Reservation, leases: readonly DhcpClient[] = []): string {
  if (reservation.name) return reservation.name;
  const lease = leases.find((item) => item.mac.toLowerCase() === reservation.mac.toLowerCase());
  return lease?.hostname || reservation.ip;
}

/** "1.2 GB down · 240 MB up", or the honest "nothing yet" for a device that has not been seen. */
export function usageText(reservation: Pick<Reservation, "up_bytes" | "down_bytes">): string {
  const total = reservation.up_bytes + reservation.down_bytes;
  if (total <= 0) return t("no traffic recorded");
  return t("{down} down · {up} up", { down: compactBytes(reservation.down_bytes), up: compactBytes(reservation.up_bytes) });
}

/** "in the last 24 h" / "in the last 60 min", for whatever window the gateway reported. */
export function windowText(windowSec: number): string {
  if (windowSec % 86_400 === 0) return t("in the last {n} d", { n: windowSec / 86_400 });
  if (windowSec % 3_600 === 0) return t("in the last {n} h", { n: windowSec / 3_600 });
  return t("in the last {n} min", { n: Math.max(1, Math.round(windowSec / 60)) });
}

/** Busiest first, so the card answers "who is using the bandwidth" without reading every row. */
export function byUsage(reservations: readonly Reservation[]): Reservation[] {
  return [...reservations].sort(
    (a, b) => (b.up_bytes + b.down_bytes) - (a.up_bytes + a.down_bytes) || a.ip.localeCompare(b.ip));
}

export const EXCEPTIONS_HINT = t(
  "Direct: IPv4 address:port pairs this device reaches over TCP around the tunnel, through the gateway's own "
  + "uplink. A-only: domains this device gets IPv4 answers for only — its IPv6 DNS is refused so it asks over "
  + "IPv4. Everything else it sends still goes through the tunnel.");

/** "a, b  c" → ["a", "b", "c"]: the fields take commas or spaces. */
export function splitList(text: string): string[] {
  return text.split(/[\s,]+/).map((part) => part.trim()).filter(Boolean);
}

/** The short line a pinned row shows for its exceptions, or "" when it has none. */
export function exceptionsText(reservation: Pick<Reservation, "direct" | "a_only">): string {
  const parts: string[] = [];
  if (reservation.direct.length) parts.push(t("direct: {list}", { list: reservation.direct.join(", ") }));
  if (reservation.a_only.length) parts.push(t("A only: {list}", { list: reservation.a_only.join(", ") }));
  return parts.join(" · ");
}
