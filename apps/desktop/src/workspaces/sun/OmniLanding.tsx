import { Icon } from "../../app/ui";
import { t } from "../../app/i18n";

export default function OmniLanding() {
  return <div className="omni-landing">
    <span className="omni-landing-mark"><Icon name="orbit" size={26} /></span>
    <h3 className="omni-landing-title">{t("sun.chat-title")}</h3>
    <p className="omni-landing-sub">{t("sun.chat-hint")}</p>
  </div>;
}
