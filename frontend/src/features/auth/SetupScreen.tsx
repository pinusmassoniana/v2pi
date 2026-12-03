import { zodResolver } from "@hookform/resolvers/zod";
import { useState } from "react";
import { useForm } from "react-hook-form";
import { z } from "zod";
import { api, errText } from "../../api/client";
import { Button } from "../../components/ui/Button";
import { FieldShell } from "../../components/ui/Field";
import { Input } from "../../components/ui/Input";
import { t } from "../../i18n";
import { AuthLayout, PasswordField, VERBATIM } from "./AuthLayout";

function schemaFor(bootstrapRequired: boolean) {
  return z
    .object({
      username: z.string().min(1, t("username is required")),
      password: z.string().min(8, t("password too short (min 8 characters)")),
      confirm: z.string(),
      bootstrapToken:
        bootstrapRequired
          ? z.string().trim().min(1, t("the one-time bootstrap token is required"))
          : z.string(),
    })
    .refine((v) => v.password === v.confirm, { message: t("passwords don't match"), path: ["confirm"] });
}

interface Values { username: string; password: string; confirm: string; bootstrapToken: string }

export function SetupScreen({ bootstrapRequired, onDone }: { bootstrapRequired: boolean; onDone: () => void }) {
  const [error, setError] = useState("");
  const [shown, setShown] = useState(false);
  const { register, handleSubmit, formState } = useForm<Values>({
    resolver: zodResolver(schemaFor(bootstrapRequired)),
    mode: "onTouched",
    defaultValues: { username: "", password: "", confirm: "", bootstrapToken: "" },
  });
  const { errors } = formState;
  // Each field's own error under it, tied to it; the alert line is for what the server said.
  const described = (id: string, err: unknown) => ({ "aria-invalid": err ? true : undefined, "aria-describedby": err ? `${id}-error` : undefined });

  const submit = handleSubmit(async ({ username, password, bootstrapToken }) => {
    setError("");
    try {
      await api.setup(username, password, bootstrapToken.trim());   // creates the credential AND opens a session
      await api.ensureCsrf();
      onDone();
    } catch (err) {
      setError(errText(err, t("setup failed")));
    }
  });

  return (
    <AuthLayout>
      <form onSubmit={submit} className="flex flex-col gap-3" noValidate>
        <p className="text-sm text-t2">{t("Create the administrator account for this gateway.")}</p>
        {bootstrapRequired ? (
          <FieldShell id="setup-token" label={t("One-time bootstrap token")} error={errors.bootstrapToken?.message}>
            <Input
              id="setup-token" autoComplete="off" placeholder={t("token from the gateway console or file")} {...VERBATIM}
              {...described("setup-token", errors.bootstrapToken)} {...register("bootstrapToken")}
            />
          </FieldShell>
        ) : null}
        <FieldShell id="setup-username" label={t("Username")} error={errors.username?.message}>
          <Input
            id="setup-username" placeholder={t("username")} autoComplete="username" required {...VERBATIM}
            {...described("setup-username", errors.username)} {...register("username")}
          />
        </FieldShell>
        <FieldShell id="setup-password" label={t("Password")} hint={<span id="setup-password-hint">{t("at least 8 characters")}</span>} error={errors.password?.message}>
          <PasswordField
            id="setup-password" placeholder={t("password")} autoComplete="new-password" required
            aria-invalid={errors.password ? true : undefined}
            aria-describedby={["setup-password-hint", errors.password ? "setup-password-error" : ""].filter(Boolean).join(" ")}
            shown={shown} onToggle={() => setShown((v) => !v)} {...register("password")}
          />
        </FieldShell>
        <FieldShell id="setup-confirm" label={t("Confirm password")} error={errors.confirm?.message}>
          <PasswordField
            id="setup-confirm" placeholder={t("confirm password")} autoComplete="new-password" required enterKeyHint="done"
            {...described("setup-confirm", errors.confirm)}
            shown={shown} onToggle={() => setShown((v) => !v)} {...register("confirm")}
          />
        </FieldShell>
        {error ? <p role="alert" className="err text-sm text-bad">{error}</p> : null}
        <Button type="submit" variant="primary" disabled={formState.isSubmitting}>
          {formState.isSubmitting ? "…" : t("Create account")}
        </Button>
      </form>
    </AuthLayout>
  );
}
