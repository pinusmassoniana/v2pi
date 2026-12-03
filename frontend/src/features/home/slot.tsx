import type { ReactNode } from "react";

/**
 * A translated sentence with one element inside it: `withSlot(t("since {slot}"), <b>…</b>)`. The whole sentence is
 * one dictionary entry, so the element sits wherever the language puts it instead of being glued to fragments.
 */
export function withSlot(template: string, node: ReactNode, name = "slot"): ReactNode {
  const marker = `{${name}}`;
  const at = template.indexOf(marker);
  if (at < 0) return template;
  return <>{template.slice(0, at)}{node}{template.slice(at + marker.length)}</>;
}
