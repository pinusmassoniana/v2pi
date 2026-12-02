import { cn } from "../../lib/cn";

/** A client network's colour. Known accents get theme colours; anything else a neutral dot. */
const DOT: Record<string, string> = { g1: "bg-g1", g2: "bg-g2", g3: "bg-g3", warn: "bg-warn" };
export const ACCENTS = ["g2", "g1", "g3", "warn"] as const;

export function NetDot({ accent, className }: { accent: string; className?: string }) {
  return <span aria-hidden className={cn("size-2.5 shrink-0 rounded-full", DOT[accent] ?? "bg-t3", className)} />;
}
