import type { PreviewNodes } from "../../api/client";
import { t } from "../../i18n";
import { skippedText, skippedTotal } from "./subForm";

/**
 * U9: what a refresh would parse — the URL it was run against, count and format, the truncation note, and the
 * nodes it returned. Rendered only for a result whose target still matches the form (SubscriptionFormSheet
 * hides it behind a "Form changed…" note otherwise), so the URL here is always the one that produced `result`.
 */
export function DryRunResult({ result, url }: { result: PreviewNodes; url: string }) {
  // A6: entries the feed carried that this panel cannot use. Shown here as well as on the card,
  // because a dry-run that returns 6 of a provider's 12 servers is exactly when it is asked.
  const unsupported = skippedTotal(result.skipped);
  return (
    <section aria-label={t("Dry-run result")} className="flex flex-col gap-2 rounded-xl border border-line bg-glass p-3">
      <p className="truncate font-mono text-2xs text-t3" title={url}>{url}</p>
      <p className="text-sm font-semibold text-t1">{t("Dry-run: {n} node(s)", { n: result.count })} · <span className="font-normal text-t2">{result.format}</span></p>
      {result.truncated ? <p className="text-xs text-warn">{t("Showing first {shown} of {n} nodes.", { shown: result.returned_count, n: result.count })}</p> : null}
      {unsupported > 0 ? (
        <p className="text-xs text-t2">
          {t("{n} unsupported {n|entry|entries} left out ({list}), this panel connects VLESS servers only.", { n: unsupported, list: skippedText(result.skipped) })}
        </p>
      ) : null}
      {result.count === 0 ? (
        <p className="text-xs text-t2">{t("No nodes parsed. Check the URL, token, or format.")}</p>
      ) : (
        <div className="max-h-56 overflow-auto">
          <table className="w-full text-left text-caption">
            <thead className="text-2xs uppercase tracking-[.07em] text-t3">
              <tr>
                <th scope="col" className="py-1 pr-2 font-semibold">{t("name")}</th>
                <th scope="col" className="py-1 pr-2 font-semibold">{t("address")}</th>
                <th scope="col" className="py-1 pr-2 font-semibold">{t("port")}</th>
                <th scope="col" className="py-1 pr-2 font-semibold">{t("protocol")}</th>
                <th scope="col" className="py-1 pr-2 font-semibold">{t("transport")}</th>
                <th scope="col" className="py-1 font-semibold">{t("security")}</th>
              </tr>
            </thead>
            <tbody>
              {result.nodes.map((node, index) => (
                <tr key={`${node.address}:${node.port}#${index}`} className="border-t border-line">
                  <td className="max-w-40 truncate py-1 pr-2 text-t1">{node.name}</td>
                  <td className="py-1 pr-2 font-mono text-t2">{node.address}</td>
                  <td className="py-1 pr-2 font-mono text-t2">{node.port}</td>
                  <td className="py-1 pr-2 text-t2">{node.protocol ?? "vless"}</td>
                  <td className="py-1 pr-2 text-t2">{node.transport}</td>
                  <td className="py-1 text-t2">{node.security}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </section>
  );
}
