import type { Node } from "../../api/client";
import { CardHeader } from "../../components/data/CardHeader";
import { KeyValueRows, type KeyValueRow } from "../../components/data/KeyValueRows";
import { GlassCard } from "../../components/ui/GlassCard";
import { t } from "../../i18n";

const mono = (value: string) => (value ? <span className="font-mono">{value}</span> : "—");

/** N5 config for one node: always address, port, transport, security, SNI, fingerprint, flow, note; the rest by kind. */
export function NodeConfigCard({ node }: { node: Node }) {
  const vless = node.protocol !== "trojan" && node.protocol !== "shadowsocks";
  const rows: KeyValueRow[] = [
    { key: t("Protocol"), value: node.protocol || "vless" },
    { key: t("Address"), value: mono(node.address) },
    { key: t("Port"), value: mono(String(node.port)) },
  ];
  // B4: a node that is not VLESS carries none of the VLESS shape, and shadowsocks has no TLS
  // layer of its own — showing empty Transport/SNI rows for it would be inventing fields.
  if (node.protocol === "shadowsocks") {
    rows.push({ key: t("Cipher"), value: mono(node.method) }, { key: t("Password"), value: node.has_password ? t("stored") : "—" });
  } else {
    if (vless) rows.push({ key: t("Transport"), value: node.transport });
    if (!vless) rows.push({ key: t("Password"), value: node.has_password ? t("stored") : "—" });
    rows.push({ key: t("Security"), value: node.security }, { key: "SNI", value: mono(node.sni) });
    if (node.security === "reality") rows.push({ key: t("Public key"), value: mono(node.public_key) }, { key: t("Short ID"), value: mono(node.short_id) });
    if (node.security === "tls") rows.push({ key: "ALPN", value: mono(node.alpn) });
    if (vless && node.transport === "xhttp") rows.push({ key: t("Path"), value: mono(node.path) }, { key: t("Host"), value: mono(node.host) }, { key: t("Mode"), value: node.mode || "—" });
    rows.push({ key: t("Fingerprint"), value: node.fingerprint || "—" });
    if (vless) rows.push({ key: t("Flow"), value: node.transport === "vision" ? mono("xtls-rprx-vision") : "—" });
  }
  rows.push({ key: t("Note"), value: node.note || "—" });
  return (
    <GlassCard aria-label={t("Config")}>
      <CardHeader title={t("Config")} level={3} />
      <KeyValueRows rows={rows} />
    </GlassCard>
  );
}
