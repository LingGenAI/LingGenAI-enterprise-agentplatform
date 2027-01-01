import { Download, FileClock } from "lucide-react";
import { Button } from "@nous-research/ui/ui/components/button";
import { Spinner } from "@nous-research/ui/ui/components/spinner";
import { cn } from "@/lib/utils";

/** SessionImportPage 的两个展示区（W39 拆分）：列表与预览各持自己的三/四态。 */

export interface SessionImportCopy {
  title?: string;
  subtitle?: string;
  sourceAll?: string;
  sourceClaude?: string;
  sourceCodex?: string;
  unreadable?: (count: number) => string;
  error?: string;
  loading?: string;
  empty?: string;
  turns?: (count: number) => string;
  selectHint?: string;
  previewTitle?: string;
  alreadyImported?: string;
  importing?: string;
  importAction?: string;
}

export function SessionListPanel({
  rows,
  loading,
  selectedId,
  copy,
  onSelect,
}: {
  rows: ForeignRowView[];
  loading: boolean;
  selectedId: string | null;
  copy: SessionImportCopy;
  onSelect: (id: string) => void;
}) {
  if (loading) {
    return (
      <div className="flex items-center gap-2 p-4 text-sm text-text-secondary">
        <Spinner />
        {copy.loading ?? "Loading sessions…"}
      </div>
    );
  }
  if (rows.length === 0) {
    return (
      <p className="p-4 text-sm text-text-tertiary">{copy.empty ?? "No foreign sessions found."}</p>
    );
  }
  return (
    <ul className="min-h-0 flex-1 overflow-y-auto" data-testid="session-import-list">
      {rows.map((row) => {
        const active = row.id === selectedId;
        return (
          <li key={row.id}>
            <button
              type="button"
              onClick={() => onSelect(row.id)}
              aria-pressed={active}
              className={cn(
                "flex w-full flex-col gap-1 border-b border-current/10 px-3 py-2 text-left",
                active ? "bg-midground/10 text-midground" : "text-text-secondary hover:text-midground",
              )}
            >
              <span className="truncate text-sm">{row.title || row.label || row.id}</span>
              <span className="flex items-center gap-2 text-xs text-text-tertiary">
                <span>{row.source}</span>
                <span>{copy.turns?.(row.turn_count) ?? `${row.turn_count} turns`}</span>
              </span>
              {row.excerpt ? (
                <span className="line-clamp-2 text-xs text-text-tertiary">{row.excerpt}</span>
              ) : null}
            </button>
          </li>
        );
      })}
    </ul>
  );
}

export interface ForeignRowView {
  id: string;
  title?: string;
  label?: string;
  source: string;
  turn_count: number;
  excerpt?: string;
}

export function PreviewPanel({
  selectedId,
  loading,
  preview,
  importing,
  copy,
  onImport,
}: {
  selectedId: string | null;
  loading: boolean;
  preview: ForeignPreviewView | null;
  importing: boolean;
  copy: SessionImportCopy;
  onImport: () => void;
}) {
  if (!selectedId) {
    return (
      <p className="text-sm text-text-tertiary">{copy.selectHint ?? "Pick a session to preview it."}</p>
    );
  }
  if (loading) {
    return (
      <div className="flex items-center gap-2 text-sm text-text-secondary">
        <Spinner />
      </div>
    );
  }
  if (!preview) return null;
  return (
    <>
      <div className="mb-3 flex items-center justify-between gap-2">
        <span className="text-sm font-medium text-text-primary">
          {copy.previewTitle ?? "Preview"}
        </span>
        {preview.already_imported ? (
          <span className="text-xs text-text-tertiary">
            {copy.alreadyImported ?? `Imported: ${preview.already_imported}`}
          </span>
        ) : null}
      </div>
      <ul className="min-h-0 flex-1 overflow-y-auto pr-1" data-testid="session-import-messages">
        {preview.messages.map((message, index) => (
          <li key={index} className="mb-2 rounded border border-current/10 p-2">
            <div className="text-xs text-text-tertiary">{message.role}</div>
            <div className="mt-1 whitespace-pre-wrap text-sm text-text-secondary">
              {message.content}
            </div>
          </li>
        ))}
      </ul>
      <div className="mt-3 flex items-center justify-end gap-2">
        <Button size="sm" disabled={importing} onClick={onImport}>
          <Download className="mr-1.5 h-3.5 w-3.5" aria-hidden />
          {importing ? (copy.importing ?? "Importing…") : (copy.importAction ?? "Import session")}
        </Button>
      </div>
    </>
  );
}

export interface ForeignPreviewView {
  already_imported?: string | null;
  messages: Array<{ role: string; content: string }>;
}

export function ImportHeader({ copy }: { copy: SessionImportCopy }) {
  return (
    <header>
      <h1 className="flex items-center gap-2 text-xl font-semibold text-text-primary">
        <FileClock className="h-5 w-5" aria-hidden />
        {copy.title ?? "Import sessions"}
      </h1>
      <p className="mt-1 text-sm text-text-secondary">
        {copy.subtitle ??
          "Browse Claude Code and Codex histories on this host and import a session into this profile."}
      </p>
    </header>
  );
}
