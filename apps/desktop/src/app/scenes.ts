import type { PlanetKey } from "../components/solar/orbits";

/** Scene registry — the single source of truth for the Sun + 9-planet map.
 *  Semantics follow TSAgent_Implementation_Plan_v1.0 §1.1 (scene id, workspace
 *  name, first-wave capability) and §8.1 (accent). `mode` is live (wired to
 *  real run data) or demo (visual skeleton, capability not installed). */
export type SceneId = "sun" | PlanetKey;

export interface SceneDef {
  id: SceneId;
  /** PlanetKey for planets, "sun" for the core entry. */
  planet: PlanetKey | "sun";
  num: string;
  name: string;
  nameZh: string;
  workspace: string;
  accent: string;
  desc: string;
  descZh: string;
  /** First-wave capability statement from §1.1. */
  mvp: string;
  mode: "live" | "demo";
}

export const SCENES: SceneDef[] = [
  { id: "sun", planet: "sun", num: "00", name: "Sun", nameZh: "太阳", workspace: "Omni", accent: "#F6B94A",
    desc: "Coordinate tasks, conversations and approvals across your workspaces.",
    descZh: "统筹各工作台的任务、会话与审批。",
    mvp: "Task tree · chat · artifacts · delegation · approvals", mode: "live" },
  { id: "mercury", planet: "mercury", num: "01", name: "Mercury", nameZh: "水星", workspace: "Navigator", accent: "#6FD3FF",
    desc: "Browse live pages and hand off research between you and your agent.",
    descZh: "浏览实时页面，在你与智能体之间交接检索任务。",
    mvp: "1–4 live windows · takeover handoff · research → Mars", mode: "live" },
  { id: "venus", planet: "venus", num: "02", name: "Venus", nameZh: "金星", workspace: "Muse", accent: "#D778FF",
    desc: "Write, preview and revise documents with reusable styles.",
    descZh: "使用写作风格生成文稿，预览内容并对比修订。",
    mvp: "Document editing · project and personal styles · revision diff", mode: "live" },
  { id: "earth", planet: "earth", num: "03", name: "Earth", nameZh: "地球", workspace: "Organic Intelligence Lab", accent: "#5FE0B1",
    desc: "Edit your agent’s persona, try a conversation and review its versions.",
    descZh: "调整智能体的人格，在试聊中验证效果并查看历史版本。",
    mvp: "Persona drafts · trial chat · publishing and rollback", mode: "live" },
  { id: "mars", planet: "mars", num: "04", name: "Mars", nameZh: "火星", workspace: "Forge", accent: "#FF6A4D",
    desc: "Work on code in the project editor and review delegated engineering tasks.",
    descZh: "在项目编辑器中编写代码，查看委派任务与验证结果。",
    mvp: "code-server IDE · dev-loop evidence (diff + checks) · delegated runs", mode: "live" },
  { id: "jupiter", planet: "jupiter", num: "05", name: "Jupiter", nameZh: "木星", workspace: "Archive", accent: "#E6B96B",
    desc: "Find artifacts, memories and the runs they came from.",
    descZh: "检索文件、产物与记忆，追溯它们所属的任务。",
    mvp: "File/artifact retrieval · memory/history replay", mode: "live" },
  { id: "saturn", planet: "saturn", num: "06", name: "Saturn", nameZh: "土星", workspace: "Chronos", accent: "#F2D06B",
    desc: "Schedule recurring tasks and inspect their execution history.",
    descZh: "安排周期任务，查看触发记录与执行结果。",
    mvp: "Timed triggers · task status · pause/resume · last run", mode: "live" },
  { id: "uranus", planet: "uranus", num: "07", name: "Uranus", nameZh: "天王星", workspace: "Laboratory", accent: "#57F0E3",
    desc: "Connect tasks on a workflow canvas and follow their execution.",
    descZh: "在画布上连接任务，保存工作流并跟踪执行进度。",
    mvp: "DAG canvas · save/reopen · node profiles/targets · run status", mode: "live" },
  { id: "neptune", planet: "neptune", num: "08", name: "Neptune", nameZh: "海王星", workspace: "Media Studio", accent: "#4DA3FF",
    desc: "Create animations and browse the media produced by your runs.",
    descZh: "按风格制作动画，浏览任务生成的媒体与源文件。",
    mvp: "Animation styles · MP4 rendering · works and source files", mode: "live" },
  { id: "pluto", planet: "pluto", num: "09", name: "Pluto", nameZh: "冥王星", workspace: "Genesis", accent: "#9B7BFF",
    desc: "Collect open questions, examine evidence and judge the results.",
    descZh: "收集待探索的议题，检查证据并评判结果。",
    mvp: "Motifs · candidates · evidence · human judgement", mode: "live" },
];

export const PLANET_SCENES = SCENES.filter((s) => s.planet !== "sun");

export function resolveScene(id: string | undefined): SceneDef | undefined {
  return SCENES.find((s) => s.id === id);
}

export const PLANET_GLYPH: Record<string, string> = {
  sun: "☉", mercury: "☿", venus: "♀", earth: "⊕", mars: "♂",
  jupiter: "♃", saturn: "♄", uranus: "⛢", neptune: "♆", pluto: "♇",
};
