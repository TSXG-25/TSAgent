import { Icon } from "../../app/ui";
import { t } from "../../app/i18n";

export default function OmniLanding({ onExample }: { onExample: (text: string) => void }) {
  return <div className="omni-landing">
    <span className="omni-landing-mark"><Icon name="orbit" size={26} /></span>
    <h3 className="omni-landing-title">{t("sun.chat-title")}</h3>
    <p className="omni-landing-sub">{t("sun.chat-hint")}</p>
    <div className="wi-actions">{[t("chat.ex1"), t("chat.ex2")].map(text =>
      <button key={text} type="button" className="btn compact" onClick={() => onExample(text + " ")}>{text}</button>)}</div>
  </div>;
}
