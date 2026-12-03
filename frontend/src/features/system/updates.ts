// B2: the words for the release check. Pure, and deliberately its own module — the command
// palette says them too, and importing them from PanelScreen would pull the whole System screen
// into the shell chunk.
import type { Diagnostics } from "../../api/client";
import { agoLabel } from "../../lib/dashboard";
import { t } from "../../i18n";

/** The panel reports a newer release; it cannot install one (the container has no Docker socket). */
export const UPDATE_HINT = t("Deploying is still yours: re-pin V2PI_IMAGE on the gateway and recreate the container.");

/** What the Check button says afterwards: what is available, or that everything is current. */
export function updateOutcome(data: Diagnostics): string {
  if (data.update_error) return t("release check failed, {error}", { error: data.update_error });
  const behind = [
    data.app_update_available ? t("panel {version}", { version: data.latest_app_version }) : "",
    data.xray_update_available ? `xray ${data.latest_xray_version}` : "",
  ].filter(Boolean);
  return behind.length ? t("available: {list}", { list: behind.join(" · ") }) : t("already on the newest release");
}

/** "checked 3 h ago", "never checked", or the reason the last check did not land. */
export function updateCheckLine(
  data: Pick<Diagnostics, "update_checked_at" | "update_error" | "update_check_enabled">,
  nowSec: number,
): string {
  const when = data.update_checked_at === null
    ? t("never checked")
    : t("checked {ago}", { ago: agoLabel(data.update_checked_at, nowSec) });
  const how = data.update_check_enabled ? t("daily · through the tunnel when one is up") : t("daily check off");
  return data.update_error ? t("{when} · failed: {error}", { when, error: data.update_error }) : `${when} · ${how}`;
}
