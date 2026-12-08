import { useEffect, useState, type FormEvent } from "react";
import catalog from "../../../../../skills/code-animation-prompts/references/catalog.json";
import { submitToPlanet } from "../../app/delegate";
import { t, type I18nKey } from "../../app/i18n";
import type { RunCtx } from "../../app/runCtx";

const skillPath = "../../../../../skills/code-animation-prompts/";
const stills = import.meta.glob<string>("../../../../../skills/code-animation-prompts/assets/library/风格提示词/**/*.jpg", {
  eager: true, import: "default", query: "?url",
});
const missingHelp: Record<string, I18nKey> = {
  ffmpeg: "nep.need-ffmpeg",
  playwright: "nep.need-playwright",
  chromium: "nep.need-chromium",
  local_sidecar: "nep.need-sidecar",
};
const sizes = [
  { label: "1920 × 1080", width: 1920, height: 1080 },
  { label: "1280 × 720", width: 1280, height: 720 },
  { label: "1080 × 1920", width: 1080, height: 1920 },
  { label: "1080 × 1080", width: 1080, height: 1080 },
];

export default function NeptuneGenerate({ ctx, onStarted }: { ctx: RunCtx; onStarted: (runId: string) => void }) {
  const { service, sessionId } = ctx;
  const [series, setSeries] = useState("");
  const [query, setQuery] = useState("");
  const [selected, setSelected] = useState<(typeof catalog.entries)[number]>(catalog.entries[0]);
  const [body, setBody] = useState("");
  const [duration, setDuration] = useState(12);
  const [size, setSize] = useState(0);
  const [missing, setMissing] = useState<string[] | null>(null);
  const [checkError, setCheckError] = useState("");
  const [sending, setSending] = useState(false);
  const [sendError, setSendError] = useState("");

  useEffect(() => {
    if (!sessionId) return;
    let current = true;
    void service.getAnimationRenderStatus({ sessionId }).then((status) => {
      if (current) setMissing(status.missing);
    }, (error: unknown) => {
      if (current) setCheckError(String(error));
    });
    return () => { current = false; };
  }, [service, sessionId]);

  const keyword = query.trim().toLowerCase();
  const styles = catalog.entries.filter((style) => (
    (!series || style.series === series) && [style.id, style.name, style.description, ...style.tags]
      .some((text) => text.toLowerCase().includes(keyword))
  ));
  const disabled = !sessionId || missing?.length !== 0 || sending || !body.trim()
    || !Number.isInteger(duration) || duration < 1;

  async function generate(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setSending(true);
    setSendError("");
    try {
      const { width, height } = sizes[size];
      const runId = await submitToPlanet(ctx, "neptune", body.trim(), [], {
        animation: { styleId: selected.id, durationSeconds: duration, width, height },
      });
      onStarted(runId);
    } catch (error) {
      setSendError(error instanceof Error ? error.message : String(error));
    } finally {
      setSending(false);
    }
  }

  return (
    <div className="nep-generate">
      <section className="nep-gallery" aria-label={t("nep.styles")}>
        <div className="nep-gallery-tools">
          <input type="search" aria-label={t("nep.search-styles")} placeholder={t("nep.search-styles")} value={query} onChange={(e) => setQuery(e.target.value)} />
          <select aria-label={t("nep.series")} value={series} onChange={(e) => setSeries(e.target.value)}>
            <option value="">{t("nep.all-series")}</option>
            {catalog.series.map((group) => <option key={group.id} value={group.id}>{group.name}</option>)}
          </select>
        </div>
        {styles.length === 0 && <p className="omni-empty">{t("nep.no-styles")}</p>}
        <div className="nep-style-grid">
          {styles.map((style) => (
            <button className="nep-style" key={style.id} type="button" aria-pressed={selected.id === style.id} onClick={() => setSelected(style)}>
              <span className="nep-style-still">
                {style.image ? <img src={stills[skillPath + style.image]} loading="lazy" alt="" /> : t("nep.text-style")}
              </span>
              <span className="nep-style-name"><code>{style.id}</code> {style.name}</span>
            </button>
          ))}
        </div>
      </section>
      <form className="nep-settings" onSubmit={(e) => void generate(e)}>
        {selected.image && <img className="nep-settings-still" src={stills[skillPath + selected.image]} alt="" />}
        <h3>{selected.id} {selected.name}</h3>
        <p className="nep-style-description">{selected.description}</p>
        <label>{t("nep.animation-content")}
          <textarea required rows={4} value={body} onChange={(e) => setBody(e.target.value)} />
        </label>
        <div className="nep-size-row">
          <label>{t("nep.duration")}
            <input type="number" min={1} required value={duration || ""} onChange={(e) => setDuration(Number(e.target.value))} />
          </label>
          <label>{t("nep.dimensions")}
            <select value={size} onChange={(e) => setSize(Number(e.target.value))}>
              {sizes.map((option, i) => <option key={option.label} value={i}>{option.label}</option>)}
            </select>
          </label>
        </div>
        <button className="btn" type="submit" disabled={disabled}>{t(sending ? "nep.submitting" : "nep.generate-mp4")}</button>
        <div role="status" className="nep-render-status">
          {checkError || (missing === null ? t("nep.check-renderer") : missing.map((dependency) => (
            <div key={dependency}>{t(missingHelp[dependency])}</div>
          )))}
        </div>
        {sendError && <p className="omni-empty" role="alert">{sendError}</p>}
      </form>
    </div>
  );
}
