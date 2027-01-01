import { useCallback, useEffect, useMemo, useRef, useState, type KeyboardEvent } from "react";
import { createPortal } from "react-dom";
import { useNavigate } from "react-router";
import { Search } from "lucide-react";
import { api } from "@/lib/api";
import { useI18n } from "@/i18n";
import { useTheme } from "@/themes";
import { useMotionPreference } from "@/hooks/useMotionPreference";
import { cn } from "@/lib/utils";
import {
  filterPaletteEntries,
  groupPaletteEntries,
  type PaletteEntry,
  type PaletteGroup,
} from "@/lib/command-palette";

export interface CommandPaletteNavItem {
  path: string;
  label: string;
}

export interface CommandPaletteProps {
  onClose: () => void;
  onToggleSidebar: () => void;
  navItems: CommandPaletteNavItem[];
}

const SECTION_KEY: Record<PaletteGroup, "navigation" | "actions" | "sessions"> = {
  navigation: "navigation",
  actions: "actions",
  sessions: "sessions",
};

/**
 * Global command palette (⌘/Ctrl+K, Track W): jump to any page, run shell
 * actions, or search sessions (FTS5 via `/api/sessions/search`).
 *
 * Mounted only while open (App renders it conditionally), so every opening
 * starts from empty state; closing unmounts and drops the session hits.
 * Keyboard: ↑/↓ move, Enter runs, Esc closes. Rendered through a portal so it
 * paints above every page surface.
 */
export function CommandPalette({ onClose, onToggleSidebar, navItems }: CommandPaletteProps) {
  const { t } = useI18n();
  const navigate = useNavigate();
  const { themeName, availableThemes, setTheme } = useTheme();
  const { enabled: motionEnabled, setPreference: setMotionPreference } = useMotionPreference();
  const [query, setQuery] = useState("");
  const [index, setIndex] = useState(0);
  const [sessionEntries, setSessionEntries] = useState<PaletteEntry[]>([]);
  const inputRef = useRef<HTMLInputElement>(null);

  const copy = useMemo(() => t.commandPalette ?? {}, [t.commandPalette]);
  const title = copy.title ?? "Command palette";
  const emptyLabel = copy.empty ?? "No matches";
  const trimmed = query.trim();

  useEffect(() => {
    const frame = requestAnimationFrame(() => inputRef.current?.focus());
    return () => cancelAnimationFrame(frame);
  }, []);

  // Session search (FTS5) — debounced, only for a 2+ character query.
  useEffect(() => {
    if (trimmed.length < 2) return;
    let cancelled = false;
    const timer = setTimeout(() => {
      void api
        .searchSessions(trimmed)
        .then((resp) => {
          if (cancelled) return;
          const rows = (resp?.results ?? []).slice(0, 8).map<PaletteEntry>((row) => ({
            id: `session:${row.session_id}`,
            label: row.title || row.preview || row.session_id,
            hint: row.snippet || undefined,
            group: "sessions",
            path: `/chat?resume=${encodeURIComponent(row.session_id)}`,
          }));
          setSessionEntries(rows);
        })
        .catch(() => {
          if (!cancelled) setSessionEntries([]);
        });
    }, 180);
    return () => {
      cancelled = true;
      clearTimeout(timer);
    };
  }, [trimmed]);

  const runAction = useCallback(
    (action: string) => {
      switch (action) {
        case "toggle-theme": {
          const names = availableThemes.map((theme) => theme.name);
          const at = names.indexOf(themeName);
          const next = names.length > 0 ? names[(at + 1) % names.length] : "default";
          setTheme(next);
          return;
        }
        case "toggle-motion":
          setMotionPreference(motionEnabled ? "off" : "on");
          return;
        case "toggle-sidebar":
          onToggleSidebar();
          return;
        case "reload":
          window.location.reload();
          return;
        default:
          return;
      }
    },
    [availableThemes, motionEnabled, onToggleSidebar, setMotionPreference, setTheme, themeName],
  );

  const baseEntries = useMemo<PaletteEntry[]>(() => {
    const nav: PaletteEntry[] = navItems.map((item) => ({
      id: `nav:${item.path}`,
      label: item.label,
      hint: item.path,
      group: "navigation",
      path: item.path,
    }));
    const actions: PaletteEntry[] = [
      {
        id: "action:toggle-theme",
        label: copy.actionToggleTheme ?? "Switch theme",
        group: "actions",
        action: "toggle-theme",
      },
      {
        id: "action:toggle-motion",
        label: copy.actionToggleMotion ?? "Toggle motion",
        group: "actions",
        action: "toggle-motion",
      },
      {
        id: "action:toggle-collapse",
        label: copy.actionCollapseSidebar ?? "Collapse / expand sidebar",
        group: "actions",
        action: "toggle-sidebar",
      },
      {
        id: "action:reload",
        label: copy.actionReload ?? "Reload page",
        group: "actions",
        action: "reload",
      },
    ];
    return [...nav, ...actions];
  }, [copy, navItems]);

  // Session hits only participate once the query is long enough (the effect
  // above stops updating them below 2 chars, so stale rows must stay hidden).
  const visibleSessions = useMemo(
    () => (trimmed.length >= 2 ? sessionEntries : []),
    [sessionEntries, trimmed],
  );
  const filtered = useMemo(
    () => filterPaletteEntries(query, [...baseEntries, ...visibleSessions]),
    [baseEntries, query, visibleSessions],
  );
  const sections = useMemo(() => groupPaletteEntries(filtered), [filtered]);
  // Index into the flat filtered list, clamped when the result set shrinks.
  const activeIndex = filtered.length === 0 ? 0 : Math.min(index, filtered.length - 1);

  // Flat list position per entry id (sections bucket `filtered` without
  // reordering, so the index into `filtered` is the keyboard-selection index).
  const indexById = useMemo(
    () => new Map(filtered.map((entry, i) => [entry.id, i])),
    [filtered],
  );

  const runEntry = useCallback(
    (entry: PaletteEntry) => {
      onClose();
      if (entry.group === "actions" && entry.action) {
        runAction(entry.action);
        return;
      }
      if (entry.path) void navigate(entry.path);
    },
    [navigate, onClose, runAction],
  );

  const onInputKeyDown = useCallback(
    (event: KeyboardEvent<HTMLInputElement>) => {
      if (event.key === "Escape") {
        event.preventDefault();
        onClose();
        return;
      }
      if (event.key === "ArrowDown") {
        event.preventDefault();
        setIndex(filtered.length === 0 ? 0 : (activeIndex + 1) % filtered.length);
        return;
      }
      if (event.key === "ArrowUp") {
        event.preventDefault();
        setIndex(
          filtered.length === 0 ? 0 : (activeIndex - 1 + filtered.length) % filtered.length,
        );
        return;
      }
      if (event.key === "Enter") {
        event.preventDefault();
        const entry = filtered[activeIndex];
        if (entry) runEntry(entry);
      }
    },
    [activeIndex, filtered, onClose, runEntry],
  );

  const activeEntry = filtered[activeIndex];
  const activeId = activeEntry ? `palette-option-${activeEntry.id}` : undefined;

  return createPortal(
    <div
      className="fixed inset-0 z-[120] flex items-start justify-center bg-black/60 p-4 pt-[12vh]"
      role="presentation"
      onMouseDown={(event) => {
        if (event.target === event.currentTarget) onClose();
      }}
    >
      <div
        role="dialog"
        aria-modal="true"
        aria-label={title}
        data-testid="command-palette"
        className="w-full max-w-xl overflow-hidden rounded-lg border border-current/20 bg-background-base text-text-primary shadow-[0_24px_60px_-16px_rgba(0,0,0,0.7)]"
      >
        <div className="flex items-center gap-2 border-b border-current/15 px-3 py-2">
          <Search className="h-4 w-4 shrink-0 text-text-tertiary" aria-hidden />
          <input
            ref={inputRef}
            value={query}
            onChange={(event) => {
              setQuery(event.target.value);
              setIndex(0);
            }}
            onKeyDown={onInputKeyDown}
            placeholder={copy.placeholder ?? "Search pages, sessions and actions…"}
            aria-label={title}
            role="combobox"
            aria-expanded="true"
            aria-controls="command-palette-list"
            aria-activedescendant={activeId}
            className="min-w-0 flex-1 bg-transparent text-sm text-text-primary outline-none placeholder:text-text-tertiary"
          />
        </div>

        {filtered.length === 0 ? (
          <p className="px-4 py-6 text-center text-sm text-text-tertiary">{emptyLabel}</p>
        ) : (
          <div
            id="command-palette-list"
            role="listbox"
            aria-label={title}
            className="max-h-[60dvh] overflow-y-auto py-1"
          >
            {sections.map((section) => (
              <div key={section.group} role="group" aria-label={SECTION_KEY[section.group]}>
                <div className="px-3 pb-1 pt-2 text-xs tracking-[0.08em] text-text-tertiary">
                  {copy[SECTION_KEY[section.group]] ?? SECTION_KEY[section.group]}
                </div>
                {section.items.map((entry) => {
                  const flatIndex = indexById.get(entry.id) ?? 0;
                  const isActive = flatIndex === activeIndex;
                  return (
                    <button
                      key={entry.id}
                      id={`palette-option-${entry.id}`}
                      type="button"
                      role="option"
                      aria-selected={isActive}
                      onMouseEnter={() => setIndex(flatIndex)}
                      onClick={() => runEntry(entry)}
                      className={cn(
                        "flex w-full items-baseline gap-3 px-4 py-2 text-left text-sm",
                        isActive
                          ? "bg-midground/10 text-midground"
                          : "text-text-secondary hover:text-midground",
                      )}
                    >
                      <span className="min-w-0 flex-1 truncate">{entry.label}</span>
                      {entry.hint ? (
                        <span className="max-w-[45%] truncate text-xs text-text-tertiary">
                          {entry.hint}
                        </span>
                      ) : null}
                    </button>
                  );
                })}
              </div>
            ))}
          </div>
        )}
      </div>
    </div>,
    document.body,
  );
}
