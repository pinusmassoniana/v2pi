// System › Access: the password form's rules, its strength hint, and the two sentences a rotation needs — the one
// asked before it runs and the one said after. Pure and unit-tested; no value here is ever logged, cached or sent
// anywhere but `POST /password`.
import { z } from "zod";
import { t } from "../../i18n";

/** `PasswordChangeIn`: new_password min 8, max 256; current_password max 256 (api/schemas.py). */
export const MIN_PASSWORD = 8;
export const MAX_PASSWORD = 256;

export const TOO_SHORT = t("at least {n} characters", { n: MIN_PASSWORD });
export const TOO_LONG = t("at most {n} characters", { n: MAX_PASSWORD });
export const MISMATCH = t("does not match");
export const CURRENT_REQUIRED = t("enter your current password");
/** The gateway's own answer to a wrong current password (routes.py), attached to that field. */
export const WRONG_CURRENT = "current password incorrect";

export interface PasswordFormValues {
  current: string;
  next: string;
  confirm: string;
}

export const passwordFormSchema = z
  .object({
    current: z.string().min(1, CURRENT_REQUIRED).max(MAX_PASSWORD, TOO_LONG),
    next: z.string().min(MIN_PASSWORD, TOO_SHORT).max(MAX_PASSWORD, TOO_LONG),
    confirm: z.string(),
  })
  .refine((values) => values.next === values.confirm, { message: MISMATCH, path: ["confirm"] }) satisfies z.ZodType<
    PasswordFormValues,
    PasswordFormValues
  >;

/** Submit is live only once all three rules hold — the Svelte panel's `pwOk`, in the schema's words. */
export function passwordFormValid(values: PasswordFormValues): boolean {
  return passwordFormSchema.safeParse(values).success;
}

/**
 * The strength hint, unchanged from the Svelte panel: case mix, a digit, a symbol and length ≥ 12, capped at "strong".
 * A hint, not a rule — the gateway enforces only the length. Client-only: never sent, never logged.
 */
export function strength(password: string): string {
  if (!password) return "";
  if (password.length < MIN_PASSWORD) return t("too short (min {n})", { n: MIN_PASSWORD });
  let score = 0;
  if (/[a-z]/.test(password) && /[A-Z]/.test(password)) score++;
  if (/\d/.test(password)) score++;
  if (/[^a-zA-Z0-9]/.test(password)) score++;
  if (password.length >= 12) score++;
  return ["weak", "ok", "good", "strong"][Math.min(score, 3)]!;
}

/**
 * Asked first, because of the third side effect: the rotation bumps the session epoch AND deletes every API token row
 * (require_auth short-circuits on a Bearer token and never consults the epoch, so the tokens themselves have to go).
 *
 * `count` is `undefined` when the token list has not loaded: saying "0 API tokens" would be a false promise about an
 * action with no undo, so the clause keeps its warning and loses only the number.
 */
export function passwordConfirm(count: number | undefined): string {
  if (count === undefined) {
    return t("Change the password? Every other signed-in session is signed out, and every API token is deleted. Anything using them stops working until you issue new ones.");
  }
  if (count === 0) return t("Change the password? Every other signed-in session is signed out.");
  return t(
    "Change the password? Every other signed-in session is signed out, and all {n} {n|API token|API tokens} are deleted. Anything using them stops working until you issue new ones.",
    { n: count },
  );
}

/** Said afterwards. This session survives — the handler adopts the new epoch — and the screen says which ones did not. */
export function passwordChangedMessage(count: number | undefined): string {
  if (count === undefined) return t("password changed · other sessions signed out · API tokens revoked");
  if (count === 0) return t("password changed · other sessions signed out");
  return t("password changed · other sessions signed out · {n} {n|API token|API tokens} revoked", { n: count });
}

/** The card's own warning, with the count the confirm will repeat. */
export function passwordNote(count: number | undefined): string {
  if (count === 0) {
    return t("Changing it signs out every other session. This browser stays signed in. Minimum 8 characters; strength is a hint, not a rule.");
  }
  if (count === undefined) {
    return t("Changing it signs out every other session and deletes every API token, this browser stays signed in. Minimum 8 characters; strength is a hint, not a rule.");
  }
  return t(
    "Changing it signs out every other session and deletes all {n} {n|API token|API tokens}, this browser stays signed in. Minimum 8 characters; strength is a hint, not a rule.",
    { n: count },
  );
}

// --- the idle timeout, the other half of this screen's settings ---

/** The gateway's own message for a negative value (config.py SETTINGS_INT_BOUNDS). No invented floor above it. */
export const TIMEOUT_MESSAGE = t("session_timeout_min must be >= 0");

export const idleTimeoutSchema = z.string().refine((value) => /^\d+$/.test(value.trim()), TIMEOUT_MESSAGE);

/** What the operator typed, as a whole number of minutes — or null when it is not one. */
export function parseIdleTimeout(value: string): number | null {
  return idleTimeoutSchema.safeParse(value).success ? Number(value.trim()) : null;
}

export function idleTimeoutMessage(minutes: number): string {
  return minutes === 0 ? t("idle timeout off") : t("idle timeout · {n} min", { n: minutes });
}
