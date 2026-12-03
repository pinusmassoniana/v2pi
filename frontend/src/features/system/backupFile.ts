// System › Backups: what the browser can decide about a picked file before anything is sent, and what the screen says
// after a restore answered. Pure and unit-tested; nothing here fetches, caches or keeps a document.
import type { ApiError, BackupFile, RestoreResult } from "../../api/client";
import { fmtBytes } from "../../lib/format";
import { t } from "../../i18n";

/** `/api/restore`'s body limit (app.py RESTORE_BODY_LIMIT). The middleware refuses above it before auth, and still audits. */
export const MAX_RESTORE_BYTES = 2 * 1024 * 1024;

/** The caps `BackupDocument` enforces, for the card that says what the file can hold. */
export const BACKUP_CAPS = { nodes: 5000, subscriptions: 256, profiles: 256, rules: 256, settings: 64 } as const;

export interface PreCheck {
  ok: boolean;
  label: string;
}

/** A backup document named for the day it was taken. `GET /backup` sends no Content-Disposition — the client names it. */
export function backupFilename(now: Date): string {
  const pad = (n: number) => String(n).padStart(2, "0");
  return `v2pi-backup-${now.getFullYear()}-${pad(now.getMonth() + 1)}-${pad(now.getDate())}.json`;
}

function parsed(text: string): unknown {
  try {
    return JSON.parse(text) as unknown;
  } catch {
    return undefined;
  }
}

/**
 * The four things the browser can tell about a picked file, all before the confirm. Deliberately NOT a check that
 * `nodes` is an array: `BackupDocument.nodes` defaults to `[]`, so a gateway with no nodes exports a valid document
 * the Svelte panel refused in the browser and never sent. Everything else — references, setting bounds, the DHCP
 * range and the lockout guard — is the gateway's to refuse, while it is still serving.
 */
export function backupPreChecks(text: string, size: number): PreCheck[] {
  const value = parsed(text);
  const isObject = value !== null && typeof value === "object" && !Array.isArray(value);
  const underCap = size <= MAX_RESTORE_BYTES;
  return [
    { ok: value !== undefined, label: t("parses as JSON") },
    { ok: isObject, label: t("an object, not an array") },
    { ok: isObject && "schema_version" in (value as object), label: t("carries a schema_version") },
    {
      ok: underCap,
      label: underCap
        ? t("{size}, under the 2 MB the gateway accepts", { size: fmtBytes(size) })
        : t("{size}, over the 2 MB the gateway accepts", { size: fmtBytes(size) }),
    },
  ];
}

/** The same four answers in the three lines a phone sheet has room for. */
export function condensedBackupChecks(text: string, size: number): PreCheck[] {
  const [json, object, schema, cap] = backupPreChecks(text, size) as [PreCheck, PreCheck, PreCheck, PreCheck];
  return [
    { ok: json.ok && object.ok, label: t("parses as JSON, and is an object") },
    schema,
    {
      ok: cap.ok,
      label: cap.ok
        ? t("{size}, under the 2 MB limit", { size: fmtBytes(size) })
        : t("{size}, over the 2 MB limit", { size: fmtBytes(size) }),
    },
  ];
}

export function checksPass(checks: readonly PreCheck[]): boolean {
  return checks.every((check) => check.ok);
}

/** Said instead of sending, so an oversized file gets a sentence rather than a 413 raised before the session is read. */
export function fileTooLarge(size: number): { title: string; text: string } | null {
  if (size <= MAX_RESTORE_BYTES) return null;
  return {
    title: t("That file is larger than 2 MB"),
    text: t("the gateway refuses it before it even looks at your session. Export a fresh backup instead of editing an old one."),
  };
}

/** The contract's sentence: what a restore replaces, and what it leaves alone. Shared by the desktop confirm and the phone sheet, so the two can never drift apart. */
export const RESTORE_SENTENCE = t(
  "Restore replaces every node, subscription, anti-DPI profile, routing rule and panel setting with the ones in this file, and disconnects the gateway. The Reality private key and the remote-access client list are not restored.",
);

/** The contract's sentence, then which file it means. Rendered with the line break by the confirm dialog. */
export function restoreConfirm(filename: string, size: number): string {
  return `${RESTORE_SENTENCE} ${t("Continue?")}\n\n${filename} · ${fmtBytes(size)}`;
}

export interface RestoredMessage {
  message: string;
  /** A restore that had to turn remote access off is not an "ok" — it took access away that nobody asked it to. */
  tone: "ok" | "warn";
}

/** What a successful restore says. Always names the disconnection: the gateway is down even though nothing failed. */
export function restoredMessage(result: RestoreResult): RestoredMessage {
  const { nodes, subscriptions, profiles, routing_rules: rules, rw_disabled: disabled } = result.restored;
  const counts = { nodes, subscriptions, profiles, rules };
  if (!disabled) {
    return {
      message: t(
        "restored {nodes} nodes, {subscriptions} subscriptions, {profiles} profiles, {rules} routing rules. The gateway is disconnected; connect a node when you are ready",
        counts,
      ),
      tone: "ok",
    };
  }
  return {
    message: t(
      "restored {nodes} nodes, {subscriptions} subscriptions, {profiles} profiles, {rules} routing rules. The gateway is disconnected; connect a node when you are ready · remote access was turned off: {disabled}",
      { ...counts, disabled },
    ),
    tone: "warn",
  };
}

/** The persistent line, not a toast: no route reads a snapshot back, so the path is all the operator gets. */
export function snapshotNote(result: RestoreResult): string {
  return t("A copy of what this replaced was saved on the gateway at {path}.", { path: result.pre_restore_snapshot });
}

/**
 * Why `GET /backup` refused: the panel validates its own export and answers 500 when it would fail its own restore —
 * deliberately, so the drift surfaces now rather than during a recovery, when the file is the only copy left.
 */
export function backupFailedMessage(error: unknown): string {
  const detail = error instanceof Error ? error.message : "";
  return detail ? t("backup failed, {error}", { error: detail }) : t("backup failed");
}

/**
 * `POST /restore` re-wraps its refusals by hand: a field failure reads `invalid backup: settings.health_interval: …`
 * and a model-level one — every reference check, the settings-value check, the DHCP-range check and the lockout guard —
 * has an empty `loc`, so it reads `invalid backup: : Value error, …`. A model validator on a nested model (for
 * example `BackupSubscription.bounded_injection`, keyed by list position) instead carries a non-empty loc, so the
 * fragment reads `invalid backup: subscriptions.0: Value error, …` — `Value error, ` can land right after any
 * `: `, not only at the very start. Strip the `invalid backup: ` prefix, the bare leading `: ` of an empty loc, and
 * `Value error, ` wherever pydantic put it, keeping a real loc (like `subscriptions.0`) so the operator still knows
 * which entry was refused.
 */
function refusalDetail(message: string): string {
  let detail = message.startsWith("invalid backup: ") ? message.slice("invalid backup: ".length) : message;
  if (detail.startsWith(": ")) detail = detail.slice(2);
  return detail.replace(/(^|: )Value error, /, "$1");
}

export interface RestoreRefusal {
  message: string;
  /** Kept until dismissed: a 502 whose detail names a recovery describes a gateway that was put back, not one that never moved. */
  sticky: boolean;
}

/**
 * Why a restore did not happen. A 400 is refused before anything is written and the tunnel never moves; a 502 comes
 * from the apply phase, after the rollback, the previous-host restore, the candidate undo and the previous guard.
 */
export function restoreRefusedMessage(error: ApiError): RestoreRefusal {
  if (error.status === 502) {
    return {
      message: t("not restored, the gateway could not apply it: {error}", { error: error.message }),
      sticky: error.message.includes("recovery:"),
    };
  }
  return { message: t("not restored, {error}", { error: refusalDetail(error.message) }), sticky: false };
}


// --- A8: the documents the gateway already holds ---

/** What each kind of stored document is, in words: the daily job's copy, or a restore's safety copy. */
export const KIND_LABEL = { auto: t("daily copy"), "pre-restore": t("taken before a restore") } as const;

export const STORED_NOTE = t(
  "The gateway keeps the newest 7 daily copies and the newest 10 pre-restore snapshots. They live on the box. Download one to have a copy that survives it.",
);

export const NO_STORED = t(
  "Nothing yet. A copy lands here when the daily job runs or when a restore saves what it is replacing.",
);

/** The stamp in a document's name, as a line a person reads. */
export function backupWhen(createdAt: number): string {
  return new Date(createdAt * 1000).toLocaleString([], {
    month: "short", day: "numeric", hour: "2-digit", minute: "2-digit" });
}

/** The snapshot an undo would restore: the newest pre-restore copy, or none. The list is newest first. */
export function newestPreRestore(files: readonly BackupFile[]): BackupFile | null {
  return files.find((file) => file.kind === "pre-restore") ?? null;
}

/** The question before an undo — it names what is being put back, because it replaces everything again. */
export function undoConfirm(file: BackupFile): string {
  return t(
    "Put the configuration back to the copy saved {when}, before the last restore? This replaces everything again and leaves the gateway disconnected. A copy of what it replaces is saved first.",
    { when: backupWhen(file.created_at) },
  );
}
