import { Chip } from "../../../components/data/Chip";
import { t } from "../../../i18n";

/** Whether the live traffic feed is flowing, in the same words on every card that shows it: live · connecting… · stats off. */
export function LiveChip({ disabled, fresh }: { disabled: boolean; fresh: boolean }) {
  if (disabled) return <Chip tone="neutral">{t("stats off")}</Chip>;
  return fresh ? <Chip tone="ok">{t("live")}</Chip> : <Chip tone="neutral">{t("connecting…")}</Chip>;
}
