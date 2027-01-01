import { useCallback, useEffect, useMemo, useState } from "react";
import { useNavigate } from "react-router";
import { GatewayClient } from "@/lib/gatewayClient";
import { useProfileScope } from "@/contexts/useProfileScope";
import { useI18n } from "@/i18n";
import { cn } from "@/lib/utils";
import { ImportHeader, PreviewPanel, SessionListPanel } from "./SessionImportPanels";

type ForeignSource = "claude" | "codex";
type SourceFilter = "all" | ForeignSource;

interface ForeignSessionRow {
  id: string;
  source: ForeignSource;
  label: string;
  title: string;
  cwd: string | null;
  mtime: number;
  turn_count: number;
  excerpt: string;
}

interface ForeignPage {
  sessions: ForeignSessionRow[];
  next_offset: number | null;
  host: string;
  unreadable: number;
}

interface ForeignTurn {
  role: string;
  content: string;
}

interface ForeignPreview {
  messages: ForeignTurn[];
  total: number;
  truncated: boolean;
  already_imported: string | null;
  cwd: string | null;
}

interface ForeignImportResult {
  session_id: string;
  already_imported: boolean;
}

/**
 * /session-import (Track W, desktop parity): browses the Claude Code / Codex
 * session histories the serving gateway can see (`session.foreign.list`),
 * previews one (`session.foreign.preview`) and imports it into this profile
 * (`session.foreign.import`), then opens it in the embedded chat.
 */

export default function SessionImportPage() {
  const { t } = useI18n();
  const copy = t.sessionImportPage ?? {};
  const navigate = useNavigate();
  const { profile } = useProfileScope();
  const gw = useMemo(() => new GatewayClient(), []);
  const [source, setSource] = useState<SourceFilter>("all");
  const [rows, setRows] = useState<ForeignSessionRow[]>([]);
  const [unreadable, setUnreadable] = useState(0);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [preview, setPreview] = useState<ForeignPreview | null>(null);
  const [previewLoading, setPreviewLoading] = useState(false);
  const [importing, setImporting] = useState(false);

  const profileParams = useCallback(
    (extra: Record<string, unknown> = {}): Record<string, unknown> => ({
      ...extra,
      ...(profile ? { profile } : {}),
    }),
    [profile],
  );

  // Connect once per page mount; close the socket on unmount.
  useEffect(() => {
    let cancelled = false;
    gw.connect()
      .then(() => {
        if (!cancelled) setError("");
      })
      .catch((exc: Error) => {
        if (!cancelled) setError(exc.message || (copy.error ?? "Could not load foreign sessions."));
      })
      .finally(() => {
        if (!cancelled) setLoading(false);
      });
    return () => {
      cancelled = true;
      gw.close();
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [gw]);

  // Reload the list whenever the source filter changes.
  useEffect(() => {
    let cancelled = false;
    setLoading(true);
    setError("");
    setSelectedId(null);
    setPreview(null);
    gw.connect()
      .then(() =>
        gw.request<ForeignPage>(
          "session.foreign.list",
          profileParams({
            limit: 50,
            offset: 0,
            ...(source === "all" ? {} : { source }),
          }),
        ),
      )
      .then((page) => {
        if (cancelled) return;
        setRows(page?.sessions ?? []);
        setUnreadable(page?.unreadable ?? 0);
      })
      .catch((exc: Error) => {
        if (!cancelled) setError(exc.message || (copy.error ?? "Could not load foreign sessions."));
      })
      .finally(() => {
        if (!cancelled) setLoading(false);
      });
    return () => {
      cancelled = true;
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [gw, source, profile]);

  const selectSession = useCallback(
    (id: string) => {
      setSelectedId(id);
      setPreview(null);
      setPreviewLoading(true);
      void gw
        .request<ForeignPreview>("session.foreign.preview", profileParams({ id }))
        .then((result) => setPreview(result))
        .catch((exc: Error) =>
          setError(exc.message || (copy.error ?? "Could not load foreign sessions.")),
        )
        .finally(() => setPreviewLoading(false));
    },
    [copy.error, gw, profileParams],
  );

  const doImport = useCallback(async () => {
    if (!selectedId || importing) return;
    setImporting(true);
    setError("");
    try {
      const result = await gw.request<ForeignImportResult>(
        "session.foreign.import",
        profileParams({ id: selectedId }),
      );
      const sessionId = result.session_id;
      void navigate(`/chat?resume=${encodeURIComponent(sessionId)}`);
    } catch (exc) {
      setError(exc instanceof Error ? exc.message : (copy.error ?? "Could not load foreign sessions."));
    } finally {
      setImporting(false);
    }
  }, [copy.error, gw, importing, navigate, profileParams, selectedId]);

  const filters: Array<{ value: SourceFilter; label: string }> = [
    { value: "all", label: copy.sourceAll ?? "All" },
    { value: "claude", label: copy.sourceClaude ?? "Claude Code" },
    { value: "codex", label: copy.sourceCodex ?? "Codex" },
  ];

  return (
    <div className="mx-auto flex w-full max-w-5xl flex-col gap-4" data-testid="session-import-page">
      <ImportHeader copy={copy} />

      <div className="flex flex-wrap items-center gap-2" role="group" aria-label="Source">
        {filters.map((filter) => (
          <button
            key={filter.value}
            type="button"
            aria-pressed={source === filter.value}
            onClick={() => setSource(filter.value)}
            className={cn(
              "rounded border px-3 py-1 text-sm",
              source === filter.value
                ? "border-midground/60 text-midground"
                : "border-current/15 text-text-secondary hover:text-midground",
            )}
          >
            {filter.label}
          </button>
        ))}
        {unreadable > 0 ? (
          <span className="text-xs text-text-tertiary">
            {copy.unreadable?.(unreadable) ?? `${unreadable} unreadable`}
          </span>
        ) : null}
      </div>

      {error ? (
        <p role="alert" className="text-sm text-red-400" data-testid="session-import-error">
          {error}
        </p>
      ) : null}

      <div className="grid min-h-[20rem] grid-cols-1 gap-3 md:grid-cols-[minmax(16rem,0.9fr)_minmax(0,1.4fr)]">
        <section
          aria-label="Sessions"
          className="flex max-h-[60dvh] flex-col overflow-hidden rounded-lg border border-current/15"
        >
          <SessionListPanel
            rows={rows}
            loading={loading}
            selectedId={selectedId}
            copy={copy}
            onSelect={selectSession}
          />
        </section>

        <section
          aria-label={copy.previewTitle ?? "Preview"}
          data-testid="session-import-preview"
          className="flex max-h-[60dvh] flex-col overflow-hidden rounded-lg border border-current/15 p-4"
        >
          <PreviewPanel
            selectedId={selectedId}
            loading={previewLoading}
            preview={preview}
            importing={importing}
            copy={copy}
            onImport={() => void doImport()}
          />
        </section>
      </div>
    </div>
  );
}
