import type { ComponentType } from "react";
import { cn } from "@/lib/utils";

export interface AnimatedNavIconProps {
  icon: ComponentType<{ className?: string }>;
  /** Marks the glyph as the active nav item so CSS can run its attention pulse. */
  active?: boolean;
  className?: string;
}

/**
 * OpenBot-inspired animated navigation icon.
 *
 * The lucide glyph sits inside a span that CSS animates on parent hover
 * (`.group/nav`) and gently pulses while active. Every animation is gated by
 * `html[data-motion="on"]` in `index.css`, so the Motion setting and the OS
 * `prefers-reduced-motion` flag both turn it off without JS work per icon.
 */
export function AnimatedNavIcon({ icon: Icon, active = false, className }: AnimatedNavIconProps) {
  return (
    <span
      aria-hidden
      data-active={active ? "true" : "false"}
      className={cn("nav-icon-anim inline-flex shrink-0", className)}
    >
      <Icon className="h-3.5 w-3.5" />
    </span>
  );
}
