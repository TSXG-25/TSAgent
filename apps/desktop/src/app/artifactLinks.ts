/** Formats the existing Venus document and Neptune media viewers can open. */
export const DOCUMENT_FILE = /\.(md|txt)$/i;
export const MEDIA_FILE = /\.(svg|png|jpe?g|gif|webp|mp4|webm|wav|mp3|glb)$/i;

export function workItemLink(taskId: string, runId?: string): string {
  const query = new URLSearchParams({ item: taskId });
  if (runId) query.set("attempt", runId);
  return `/w/sun?${query}`;
}
