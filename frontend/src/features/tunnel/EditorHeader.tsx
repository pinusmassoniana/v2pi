import { ChevronLeft, Plus } from "lucide-react";
import type { TuningProfile } from "../../api/client";
import { Button } from "../../components/ui/Button";
import { ActiveBadge } from "./ProfileParts";
import type { Editing } from "./useProfileEditor";
import { t } from "../../i18n";

export interface EditorHeaderProps {
  editing: Editing;
  /** The profile being edited, once the list has it. */
  profile: TuningProfile | undefined;
  dirty: boolean;
  onNew: () => void;
  /** Phone: back to the list. */
  onBack?: () => void;
}

/** The editor's title: which profile it saves to, its live state and use, unsaved edits, and New while editing one. */
export function EditorHeader({ editing, profile, dirty, onNew, onBack }: EditorHeaderProps) {
  const existing = typeof editing === "number";
  return (
    <div className="flex flex-wrap items-center gap-2">
      {onBack ? (
        <Button size="icon" variant="ghost" className="-ml-1.5" aria-label={t("Back to profiles")} onClick={onBack}>
          <ChevronLeft size={18} aria-hidden />
        </Button>
      ) : null}
      <div className="min-w-0 flex-1 basis-52">
        <h2 className="text-title font-bold text-t1">{existing ? t("Editing profile · id {id}", { id: editing }) : t("New profile")}</h2>
        {existing && profile ? (
          <p className="mt-0.5 flex flex-wrap items-center gap-1.5 text-caption text-t3">
            <span className="font-semibold text-t2">{profile.name}</span>
            {profile.is_active ? <ActiveBadge /> : null}
            <span>{t("used by {n} {n|node|nodes}", { n: profile.node_count })}</span>
          </p>
        ) : null}
      </div>
      {dirty ? <span className="rounded-full bg-warn/12 px-2 py-0.5 text-caption font-semibold text-warn">{t("● unsaved changes")}</span> : null}
      {existing ? (
        <Button size="sm" onClick={onNew}><Plus size={14} aria-hidden />{t("New")}</Button>
      ) : null}
    </div>
  );
}
