/** Helpers shared by the inbox surfaces (Track W). */

/** Compact one-line preview of an approval payload (never the full blob). */
export function summarizePayload(payload: Record<string, unknown>): string {
  try {
    const text = JSON.stringify(payload);
    return text.length > 120 ? `${text.slice(0, 117)}…` : text;
  } catch {
    return "";
  }
}
