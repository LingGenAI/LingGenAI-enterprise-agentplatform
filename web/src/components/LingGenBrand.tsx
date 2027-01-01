import { cn } from "@/lib/utils";

export interface LingGenBrandProps {
  /** Icon-only rendering (collapsed sidebar, compact headers). */
  collapsed?: boolean;
  /** Secondary line under the wordmark, e.g. 企业智能体平台. */
  subtitle?: string;
  className?: string;
}

const MARK_SRC = "/linggenai-mark.png";

/**
 * LingGenAI brand lockup: the approved blue mark plus the wordmark.
 *
 * The mark is generated from `branding/assets/source-logo.png` by
 * `python -m branding.assets` (web/public/linggenai-mark.png) — never edit the
 * PNG by hand; re-run the asset tool so desktop and web stay in sync.
 */
export function LingGenBrand({ collapsed = false, subtitle, className }: LingGenBrandProps) {
  return (
    <span className={cn("flex min-w-0 items-center gap-2", className)} data-testid="linggen-brand">
      <img
        src={MARK_SRC}
        alt=""
        aria-hidden
        draggable={false}
        className="h-7 w-7 shrink-0 select-none object-contain"
      />
      {!collapsed && (
        <span className="flex min-w-0 flex-col leading-tight">
          <span className="truncate text-[1rem] font-bold tracking-[0.02em] text-midground">
            LingGenAI
          </span>
          {subtitle ? (
            <span className="truncate text-[0.68rem] tracking-[0.06em] text-text-tertiary">
              {subtitle}
            </span>
          ) : null}
        </span>
      )}
    </span>
  );
}
