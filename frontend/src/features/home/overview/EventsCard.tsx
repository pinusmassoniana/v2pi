import { Link } from "@tanstack/react-router";
import type { Network } from "../../../api/client";
import { CardHeader } from "../../../components/data/CardHeader";
import { EventFeed } from "../../../components/data/EventFeed";
import { GlassCard } from "../../../components/ui/GlassCard";
import { cardFallback, staleNotice, type CardQuery } from "../../../components/data/CardState";
import { clockTime, eventLevel, recentEvents } from "../derive";
import { t } from "../../../i18n";

/** O11: the last six gateway events, newest first. */
export function EventsCard({ network, className }: { network: CardQuery & { data: Network | undefined }; className?: string }) {
  const fallback = cardFallback([network], t("Events did not load"), "h-40");
  const header = (
    <CardHeader
      title={t("Events")}
      aside={<Link to="/system/logs" className="text-caption text-t2 hover:text-t1">{t("All logs")}</Link>}
    />
  );
  if (fallback || !network.data) {
    return <GlassCard aria-label={t("Events")} aria-busy={!network.isError || undefined} className={className}>{header}{fallback}</GlassCard>;
  }
  const items = recentEvents(network.data.events).map((event, index) => ({
    key: `${event.ts}-${index}`, time: clockTime(event.ts), level: eventLevel(event.kind), kind: event.kind, detail: event.detail,
  }));
  return (
    <GlassCard aria-label={t("Events")} className={className}>
      {header}
      {staleNotice([network], t("Events did not refresh"))}
      <EventFeed items={items} />
    </GlassCard>
  );
}
