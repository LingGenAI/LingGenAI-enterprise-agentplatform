/**
 * Pure helpers behind the ⌘/Ctrl+K command palette (Track W).
 *
 * Kept separate from the component so filtering and grouping are unit-testable
 * without a DOM: the component only renders what these return.
 */

export type PaletteGroup = "navigation" | "actions" | "sessions";

export interface PaletteEntry {
  id: string;
  label: string;
  hint?: string;
  group: PaletteGroup;
  /** Route to navigate to (navigation + session entries). */
  path?: string;
  /** Action id for entries in the `actions` group. */
  action?: string;
}

export interface PaletteSection {
  group: PaletteGroup;
  items: PaletteEntry[];
}

/** Case-insensitive, whitespace-tokenized match against label + hint. */
export function filterPaletteEntries(query: string, entries: PaletteEntry[]): PaletteEntry[] {
  const tokens = query.trim().toLowerCase().split(/\s+/).filter(Boolean);
  if (tokens.length === 0) return entries;
  return entries.filter((entry) => {
    const haystack = `${entry.label} ${entry.hint ?? ""}`.toLowerCase();
    return tokens.every((token) => haystack.includes(token));
  });
}

/** Bucket entries by section, preserving the canonical group order. */
export function groupPaletteEntries(entries: PaletteEntry[]): PaletteSection[] {
  const order: PaletteGroup[] = ["navigation", "actions", "sessions"];
  const buckets = new Map<PaletteGroup, PaletteEntry[]>();
  for (const entry of entries) {
    const bucket = buckets.get(entry.group);
    if (bucket) bucket.push(entry);
    else buckets.set(entry.group, [entry]);
  }
  return order
    .map((group) => ({ group, items: buckets.get(group) ?? [] }))
    .filter((section) => section.items.length > 0);
}
