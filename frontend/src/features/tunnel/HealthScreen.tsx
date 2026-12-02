import { zodResolver } from "@hookform/resolvers/zod";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useMemo, type ReactNode } from "react";
import { Controller, useForm, useWatch } from "react-hook-form";
import type { Settings } from "../../api/client";
import { SETTINGS_WRITE, useApiWrite, useConnectionBusy, useSettingsBusy } from "../../api/invalidation";
import { keys, queries } from "../../api/keys";
import { useUnsavedGuard } from "../../app/guard";
import { CardHeader } from "../../components/data/CardHeader";
import { Button } from "../../components/ui/Button";
import { TextField } from "../../components/ui/Field";
import { GlassCard } from "../../components/ui/GlassCard";
import { ErrorState, Skeleton } from "../../components/ui/States";
import { Pill } from "../../components/ui/Pill";
import { Toggle } from "../../components/ui/Toggle";
import { notifyError, notifyOk } from "../../components/ui/Toaster";
import { cn } from "../../lib/cn";
import {
  ACTIVE_CHECK_EXPLAINER, DEMOTION_NOTE, MAX_PROBE_URL, NO_REAPPLY_NOTE, SAVED_MESSAGE, healthFormSchema, healthFormToPatch, settingsToHealthForm,
  type HealthFormValues,
} from "./healthForm";
import { HealthStateStrip } from "./HealthStateStrip";
import { useLiveSettingSwitch, type LiveSwitchKey } from "../gateway/GatewayDnsCard";
import { IncidentsCard } from "./IncidentsCard";
import { FailoverOrderCard } from "./FailoverScreen";

type HealthPatch = ReturnType<typeof healthFormToPatch>;

function SwitchRow({ title, text, children, className }: { title: string; text: string; children: ReactNode; className?: string }) {
  return (
    <div className={cn("flex items-center justify-between gap-3 rounded-xl border border-line bg-glass px-3 py-2.5", className)}>
      <div className="min-w-0">
        <p className="text-sm font-semibold text-t1">{title}</p>
        <p className="text-caption text-t3">{text}</p>
      </div>
      {children}
    </div>
  );
}

/**
 * Where auto-failover goes, in priority order: the operator's failover order while it has nodes, the healthiest server
 * from all of them only while it is empty. The step in effect is marked.
 */
function SwitchTarget() {
  const failover = useQuery(queries.failover());
  const count = failover.data?.order.length;
  const steps = [
    { title: "Your failover order", text: count ? `${count} node${count === 1 ? "" : "s"}, top to bottom · takes priority` : "empty · add nodes below to take control", on: !!count },
    { title: "Healthiest server from all", text: "automatic pick · used only while the failover order is empty", on: count === 0 },
  ];
  return (
    <div role="group" aria-label="Where failover switches to" className="flex flex-col gap-1.5">
      <p className="text-caption font-semibold text-t2">Where it switches to</p>
      <ol className="flex flex-col gap-1.5">
        {steps.map((step, i) => (
          <li key={step.title} className={cn("flex items-center gap-3 rounded-xl border border-line bg-glass px-3 py-2", !step.on && count !== undefined && "opacity-60")}>
            <span className="w-5 shrink-0 text-center font-mono text-sm font-semibold text-t2">{i + 1}</span>
            <div className="min-w-0 flex-1">
              <p className="text-sm font-semibold text-t1">{step.title}</p>
              <p className="text-caption text-t3">{step.text}</p>
            </div>
            {step.on ? <Pill tone="ok">in use</Pill> : null}
          </li>
        ))}
      </ol>
    </div>
  );
}

function Help({ children }: { children: ReactNode }) {
  return <p className="-mt-1 text-caption text-t3">{children}</p>;
}

/**
 * G3 and G4: one form over both cards — a plain container, not a <form>: radix switches inside a form add hidden
 * checkboxes of their own. It follows the gateway's settings wherever the operator has not typed
 * (keepDirtyValues), and a save sends only the settings that changed — a partial PUT /settings that re-applies nothing.
 */
function HealthForm({ settings }: { settings: Settings }) {
  const queryClient = useQueryClient();
  const baseline = useMemo(() => settingsToHealthForm(settings), [settings]);
  const { register, control, handleSubmit, reset, getValues, setValue, formState: { errors, isDirty } } = useForm<HealthFormValues>({
    resolver: zodResolver(healthFormSchema),
    defaultValues: baseline,
    values: baseline,
    resetOptions: { keepDirtyValues: true },
    mode: "onChange",
  });
  useUnsavedGuard(isDirty);
  const [master, sweep] = useWatch({ control, name: ["health_enabled", "health_sweep_enabled"] });
  const putSettings = useApiWrite("putSettings");
  // One settings write at a time across both settings keys, shared with every other settings card and the gateway DNS
  // switch — and PUT /settings takes the gateway's apply lock whatever it writes, which an Apply to host can hold for
  // three minutes, so a connection write blocks this Save too.
  const settingsBusy = useSettingsBusy();
  const connectionBusy = useConnectionBusy();
  const saving = settingsBusy || connectionBusy;
  const save = useMutation({
    mutationKey: SETTINGS_WRITE,
    mutationFn: (patch: HealthPatch) => putSettings(patch),
    onSuccess: () => notifyOk(SAVED_MESSAGE),
    onError: (error) => {
      // What was stored is not known after a failure: read the settings again.
      void queryClient.invalidateQueries({ queryKey: keys.settings });
      notifyError(error, "health settings were not saved");
    },
  });

  const submit = handleSubmit((values) => {
    const patch = healthFormToPatch(values, baseline);
    if (Object.keys(patch).length === 0) return;
    save.mutate(patch, {
      onSuccess: (saved) => {
        queryClient.setQueryData(keys.settings, saved);
        // Reset clean so the saved fields follow the gateway again, then put back anything typed
        // while the save was in flight — reset alone would inherit keepDirtyValues and wipe it.
        const next = settingsToHealthForm(saved);
        const edited = getValues();
        reset(next, { keepDirtyValues: false });
        for (const name of Object.keys(next) as (keyof HealthFormValues)[]) {
          const submitted = name === "health_probe_url" ? values.health_probe_url.trim() : values[name];
          if (edited[name] !== submitted) setValue(name, edited[name] as never, { shouldDirty: true, shouldValidate: true });
        }
      },
    });
  });
  const invalid = Object.keys(errors).length > 0;

  const failoverOn = useWatch({ control, name: "failover_enabled" });
  const number = { type: "number", inputMode: "numeric" } as const;

  return (
    <div className="flex flex-col gap-3">
      <div className="grid items-start gap-3 md:grid-cols-2">
        <GlassCard aria-label="Health checks" className="flex flex-col gap-3">
          <CardHeader title="Health checks" className="mb-0" aside={
            <Controller control={control} name="health_enabled" render={({ field }) => <Toggle label="Health checks" checked={field.value} onCheckedChange={field.onChange} />} />
          } />
          <p className="-mt-1 text-sm text-t2">Watches whether the connected node really works. Auto-failover needs this on.</p>
          <div className={cn("flex flex-col gap-3", !master && "opacity-60")}>
            <TextField label="Active-server check interval" hint="seconds" {...number} min={10} disabled={!master} error={errors.active_seconds?.message} {...register("active_seconds")} />
            <Help>floor 10 s · default 60</Help>
            <TextField label="Probe URL" hint={`≤ ${MAX_PROBE_URL} characters`} type="url" autoComplete="off" className="font-mono text-xs" disabled={!master} error={errors.health_probe_url?.message} {...register("health_probe_url")} />
            <p className="text-xs leading-relaxed text-t2">{ACTIVE_CHECK_EXPLAINER}</p>
            <SwitchRow title="Server sweep" text="TCP + direct HTTPS across the whole pool, for the Servers list. Failover does not need it.">
              <Controller
                control={control}
                name="health_sweep_enabled"
                render={({ field }) => <Toggle label="Server sweep" checked={field.value} disabled={!master} onCheckedChange={field.onChange} />}
              />
            </SwitchRow>
            <TextField label="Server sweep interval" hint="minutes" {...number} min={1} disabled={!master || !sweep} error={errors.sweep_minutes?.message} {...register("sweep_minutes")} />
            <Help>stored as seconds · floor 1 min · default 30</Help>
          </div>
        </GlassCard>

        <GlassCard aria-label="Auto-failover" className="flex flex-col gap-3">
          <CardHeader title="Auto-failover" className="mb-0" aside={
            <Controller control={control} name="failover_enabled" render={({ field }) => <Toggle label="Auto-failover" checked={field.value} onCheckedChange={field.onChange} />} />
          } />
          <p className="-mt-1 text-sm text-t2">Moves to a standby node when the connected one fails, and back once it recovers.</p>
          {!master ? <p className="text-xs text-warn">health checks are off, so failover can never fire</p> : null}
          <div className={cn("flex flex-col gap-3", !failoverOn && "opacity-60")}>
            <SwitchTarget />
            <TextField label="Failed checks before switching" hint="checks" {...number} min={1} max={1000} error={errors.hysteresis?.message} {...register("hysteresis")} />
            <TextField label="Minimum time between switches" hint="seconds" {...number} min={0} error={errors.cooldown_seconds?.message} {...register("cooldown_seconds")} />
            <TextField label="Healthy time before switching back" hint="minutes" {...number} min={1} max={1440} error={errors.failback_minutes?.message} {...register("failback_minutes")} />
            <TextField label="Check standby nodes every" hint="seconds" {...number} min={10} max={3600} error={errors.real_interval?.message} {...register("real_interval")} />
            <TextField label="Standby nodes checked at once" hint="per 20 s" {...number} min={1} max={20} error={errors.probe_batch?.message} {...register("probe_batch")} />
            <p className="text-xs leading-relaxed text-t2">Each standby check starts a separate xray on the gateway, so the live connection is untouched.</p>
            <p className="flex flex-wrap items-center gap-2 text-xs text-t2">
              {DEMOTION_NOTE}
              <span className="rounded-full bg-glass-2 px-2 py-0.5 text-2xs font-semibold text-t3">fixed · not a setting</span>
            </p>
          </div>
        </GlassCard>
      </div>

      <FailoverOrderCard failoverOn={failoverOn} failbackMin={settings.failback_minutes} />

      <div className="glass flex items-center gap-3 bg-solid p-2.5 max-md:sticky max-md:bottom-24 max-md:z-20">
        <p className="min-w-0 flex-1 text-caption text-t3">{isDirty ? <span className="font-semibold text-warn">● unsaved changes · </span> : null}{NO_REAPPLY_NOTE}</p>
        <Button variant="primary" disabled={!isDirty || invalid || saving} onClick={() => void submit()}>{save.isPending ? "Saving…" : "Save"}</Button>
      </div>
    </div>
  );
}

interface TrafficSwitch { key: LiveSwitchKey; title: string; text: string }

/** The switches on the traffic-exceptions card. Each is its own live write, outside the form: unlike the form, they re-apply the tunnel. */
const TRAFFIC_SWITCHES: readonly TrafficSwitch[] = [
  { key: "tailnet_failopen", title: "Tailscale direct when the node is down", text: "Tailscale goes through the tunnel; only while the node is unreachable does it go direct, so the tailnet stays up. Nothing else leaves the tunnel." },
  { key: "cf_tunnel_keep_ip", title: "Cloudflare Tunnel", text: "Keep the edge address cloudflared picked instead of re-resolving its name. Turn off only if a tunnel misbehaves." },
];

function useTrafficSwitch({ key, title }: TrafficSwitch) {
  return useLiveSettingSwitch(key, title,
    ({ on, active }) => (active ? `${title} ${on ? "on" : "off"} · applied to the live tunnel` : "saved, applies on next Connect"));
}

function TrafficSwitchRow({ spec }: { spec: TrafficSwitch }) {
  const sw = useTrafficSwitch(spec);
  return (
    <SwitchRow title={spec.title} text={spec.text}>
      <Toggle label={spec.title} checked={sw.settings.data?.[spec.key] ?? false} disabled={sw.busy || !sw.settings.data} onCheckedChange={(on) => void sw.flip(on)} />
    </SwitchRow>
  );
}

/** Traffic exceptions: per-service switches, saved as soon as they are flipped. */
function TrafficExceptionsCard() {
  return (
    <GlassCard aria-label="Traffic exceptions" className="flex flex-col gap-3">
      <CardHeader title="Traffic exceptions" className="mb-0" />
      {TRAFFIC_SWITCHES.map((spec) => <TrafficSwitchRow key={spec.key} spec={spec} />)}
      <p className="text-caption text-t3">saved as soon as you flip it · re-applies the live tunnel</p>
    </GlassCard>
  );
}

/** Tunnel › Health & failover: health checks, auto-failover and its order on one screen; settings read once (refetched after writes), the state strip from the status poll. */
export function Health() {
  const settings = useQuery(queries.settings());
  return (
    <div className="flex flex-col gap-3">
      <HealthStateStrip />
      <IncidentsCard />
      {settings.data ? (
        <HealthForm settings={settings.data} />
      ) : settings.isError ? (
        <ErrorState message="Health settings did not load" onRetry={() => void settings.refetch()} />
      ) : (
        <div aria-busy className="grid gap-3 md:grid-cols-2">
          <Skeleton className="h-96" />
          <Skeleton className="h-96" />
        </div>
      )}
      {/* mounted with the screen, so its switches share the one settings read */}
      <TrafficExceptionsCard />
    </div>
  );
}
