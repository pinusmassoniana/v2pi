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

const schema = z.object({ username: z.string().min(1, t("enter the username")), password: z.string().min(1, t("enter the password")) });
type Values = z.infer<typeof schema>;

export function LoginScreen({ onLogin }: { onLogin: () => void }) {
  const [error, setError] = useState("");
  const [shown, setShown] = useState(false);
  const { register, handleSubmit, formState } = useForm<Values>({
    resolver: zodResolver(schema),
    mode: "onTouched",
    defaultValues: { username: "", password: "" },
  });

  const { errors } = formState;
  const submit = handleSubmit(async ({ username, password }) => {
    setError("");
    try {
      await api.login(username, password);
      await api.ensureCsrf();
      onLogin();
    } catch (err) {
      setError(errText(err, t("login failed")));
    }
  });

  return (
    <AuthLayout>
      <form onSubmit={submit} className="flex flex-col gap-3" noValidate>
        <FieldShell id="login-username" label={t("Username")} error={errors.username?.message}>
          <Input
            id="login-username" placeholder={t("username")} autoComplete="username" required {...VERBATIM}
            aria-invalid={errors.username ? true : undefined} aria-describedby={errors.username ? "login-username-error" : undefined}
            {...register("username")}
          />
        </FieldShell>
        <FieldShell id="login-password" label={t("Password")} error={errors.password?.message}>
          <PasswordField
            id="login-password" placeholder={t("password")} autoComplete="current-password" required enterKeyHint="go"
            aria-invalid={errors.password ? true : undefined} aria-describedby={errors.password ? "login-password-error" : undefined}
            shown={shown} onToggle={() => setShown((v) => !v)} {...register("password")}
          />
        </FieldShell>
        {error ? <p role="alert" className="err text-sm text-bad">{error}</p> : null}
        <Button type="submit" variant="primary" disabled={formState.isSubmitting}>
          {formState.isSubmitting ? "…" : t("Log in")}
        </Button>
      </form>
    </AuthLayout>
  );
}
