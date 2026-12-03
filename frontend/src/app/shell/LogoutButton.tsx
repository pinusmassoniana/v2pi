import { Button } from "../../components/ui/Button";
import { useAuth } from "../auth";
import { t } from "../../i18n";

export function LogoutButton({ className }: { className?: string }) {
  const { logout } = useAuth();
  return <Button variant="ghost" className={className} onClick={() => void logout()}>{t("Log out")}</Button>;
}
