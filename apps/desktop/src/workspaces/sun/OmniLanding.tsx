import { SpotlightButton } from "../../design-system/SpotlightButton";
import { Icon } from "../../app/ui";
import { SCENES } from "../../app/scenes";
import { t, type I18nKey } from "../../app/i18n";
import { prefillDraft } from "../../app/draftStore";

/** Omni empty-conversation landing — DeepSeek-style centered entry.
 *  Every suggestion is a real route: the text is prefilled into the
 *  Omni composer's draft and submitting it runs the
 *  @planet delegation, same as typing it by hand. */

const SUGGESTED = ["mercury", "venus", "mars", "earth", "uranus", "saturn"] as const;

const accentOf = (planet: string) => SCENES.find((s) => s.planet === planet)?.accent ?? "var(--planet-accent)";

export default function OmniLanding({ draftKey }: { draftKey: string }) {
  return (
    <div className="omni-landing">
      <span className="omni-landing-mark"><Icon name="orbit" size={26} /></span>
      <h3 className="omni-landing-title">{t("landing.headline")}</h3>
      <p className="omni-landing-sub">{t("landing.sub")}</p>
      <div className="omni-landing-grid">
        {SUGGESTED.map((p) => (
          <SpotlightButton className="omni-landing-chip" key={p} title={t(`landing.sug.${p}.hint` as I18nKey)}
            onClick={() => prefillDraft(draftKey, t(`landing.sug.${p}.prompt` as I18nKey))}>
            <span className="landing-chip-head">
              <i className="landing-dot" style={{ background: accentOf(p) }} />
              <strong>{t(`landing.sug.${p}.label` as I18nKey)}</strong>
              <em>@{p}</em>
            </span>
            <small>{t(`landing.sug.${p}.hint` as I18nKey)}</small>
          </SpotlightButton>
        ))}
      </div>
      <p className="omni-landing-foot">{t("landing.hint")}</p>
    </div>
  );
}
