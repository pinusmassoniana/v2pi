import { Plus, X } from "lucide-react";
import { useFieldArray, useWatch, type Control, type FieldErrors, type UseFormRegister } from "react-hook-form";
import { Button } from "../../components/ui/Button";
import { Input } from "../../components/ui/Input";
import { Select } from "../../components/ui/Select";
import { cn } from "../../lib/cn";
import { MAX_NOISES, NEW_NOISE, NOISE_TYPES, type ProfileFormValues } from "./profileForm";
import { t } from "../../i18n";

export interface NoiseRowsProps {
  control: Control<ProfileFormValues>;
  register: UseFormRegister<ProfileFormValues>;
  errors: FieldErrors<ProfileFormValues>;
}

/** T3 UDP noise: up to 32 rows of type, packet and delay, each labelled by its number; rows keep their inputs when one above goes. */
export function NoiseRows({ control, register, errors }: NoiseRowsProps) {
  const { fields, append, remove } = useFieldArray({ control, name: "noises" });
  const types = useWatch({ control, name: "noises" });
  return (
    <div className="flex flex-col gap-2">
      {fields.length > 0 ? (
        <div className="grid grid-cols-[5.5rem_minmax(0,1fr)_minmax(0,1fr)_2rem] gap-x-2 px-0.5 text-2xs font-semibold text-t3" aria-hidden>
          <span>{t("Type")}</span><span>{t("Packet")}</span><span>{t("Delay · ms")}</span><span />
        </div>
      ) : null}
      {fields.map((field, index) => {
        const n = index + 1;
        const rowErrors = errors.noises?.[index];
        const problem = rowErrors?.packet?.message ?? rowErrors?.delay?.message;
        return (
          <div key={field.id} data-noise-row={n} className="flex flex-col gap-1">
            <div className="grid grid-cols-[5.5rem_minmax(0,1fr)_minmax(0,1fr)_2rem] items-center gap-2">
              <Select aria-label={t("Noise {n} type", { n })} className="h-9 px-2" {...register(`noises.${index}.type`)}>
                {NOISE_TYPES.map((type) => <option key={type} value={type}>{type}</option>)}
              </Select>
              <Input
                aria-label={t("Noise {n} packet", { n })}
                placeholder={types?.[index]?.type === "rand" ? "50-150" : t("packet")}
                aria-invalid={rowErrors?.packet ? true : undefined}
                className={cn("h-9 font-mono text-xs", rowErrors?.packet && "border-bad/60")}
                {...register(`noises.${index}.packet`)}
              />
              <Input
                aria-label={t("Noise {n} delay", { n })}
                placeholder="10-16"
                aria-invalid={rowErrors?.delay ? true : undefined}
                className={cn("h-9 font-mono text-xs", rowErrors?.delay && "border-bad/60")}
                {...register(`noises.${index}.delay`)}
              />
              <Button size="icon" variant="ghost" className="size-8" aria-label={t("Remove noise {n}", { n })} onClick={() => remove(index)}>
                <X size={15} aria-hidden />
              </Button>
            </div>
            {problem ? <p className="text-caption text-bad">{t("Noise {n} {problem}", { n, problem })}</p> : null}
          </div>
        );
      })}
      <div className="flex items-center gap-3">
        <Button size="sm" variant="ghost" className="border border-dashed border-line" disabled={fields.length >= MAX_NOISES} onClick={() => append({ ...NEW_NOISE })}>
          <Plus size={14} aria-hidden />{t("Add noise")}
        </Button>
        <span className="text-caption text-t3">{fields.length} / {MAX_NOISES}</span>
      </div>
    </div>
  );
}
