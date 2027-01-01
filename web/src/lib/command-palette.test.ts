import { describe, expect, it } from "vitest";
import {
  filterPaletteEntries,
  groupPaletteEntries,
  type PaletteEntry,
} from "./command-palette";

const ENTRIES: PaletteEntry[] = [
  { id: "nav:/sessions", label: "Sessions", hint: "/sessions", group: "navigation", path: "/sessions" },
  { id: "nav:/inbox", label: "Inbox", hint: "/inbox", group: "navigation", path: "/inbox" },
  { id: "action:theme", label: "Switch theme", group: "actions", action: "toggle-theme" },
  { id: "session:abc", label: "Weekly sync notes", hint: "action items", group: "sessions", path: "/chat?resume=abc" },
];

describe("filterPaletteEntries", () => {
  it("returns every entry for an empty or whitespace query", () => {
    expect(filterPaletteEntries("", ENTRIES)).toHaveLength(ENTRIES.length);
    expect(filterPaletteEntries("   ", ENTRIES)).toHaveLength(ENTRIES.length);
  });

  it("matches case-insensitively against label and hint", () => {
    expect(filterPaletteEntries("SESSION", ENTRIES).map((e) => e.id)).toEqual([
      "nav:/sessions",
    ]);
    expect(filterPaletteEntries("WEEKLY Sync", ENTRIES).map((e) => e.id)).toEqual([
      "session:abc",
    ]);
    expect(filterPaletteEntries("action items", ENTRIES).map((e) => e.id)).toEqual([
      "session:abc",
    ]);
  });

  it("requires every whitespace token to match (AND semantics)", () => {
    expect(filterPaletteEntries("weekly action", ENTRIES).map((e) => e.id)).toEqual([
      "session:abc",
    ]);
    expect(filterPaletteEntries("weekly nope", ENTRIES)).toEqual([]);
  });
});

describe("groupPaletteEntries", () => {
  it("buckets by section in canonical order and drops empty sections", () => {
    const sections = groupPaletteEntries([
      ENTRIES[3],
      ENTRIES[1],
      ENTRIES[2],
      ENTRIES[0],
    ]);
    expect(sections.map((s) => s.group)).toEqual(["navigation", "actions", "sessions"]);
    expect(sections[0].items.map((e) => e.id)).toEqual(["nav:/inbox", "nav:/sessions"]);
    expect(sections[1].items.map((e) => e.id)).toEqual(["action:theme"]);
    expect(sections[2].items.map((e) => e.id)).toEqual(["session:abc"]);

    expect(groupPaletteEntries([ENTRIES[2]]).map((s) => s.group)).toEqual(["actions"]);
  });
});
