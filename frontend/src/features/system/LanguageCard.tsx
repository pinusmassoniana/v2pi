import { CardHeader } from "../../components/data/CardHeader";
import { SegmentedField } from "../../components/ui/Field";
import { GlassCard } from "../../components/ui/GlassCard";
import { LANGS, getLang, setLang, t, type Lang } from "../../i18n";

/** The interface language — this browser only, like the theme. Switching reloads the page. */
export function LanguageCard() {
  return (
    <GlassCard aria-label={t("Language")}>
      <CardHeader title={t("Language")} detail={t("this browser only · the page reloads")} />
      <SegmentedField
        legend={t("Interface language")}
        name="interface-language"
        options={LANGS}
        value={getLang()}
        onValueChange={(next) => { if (next !== getLang()) setLang(next as Lang); }}
      />
    </GlassCard>
  );
}
