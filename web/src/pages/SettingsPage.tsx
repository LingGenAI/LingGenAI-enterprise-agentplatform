import { Link } from "react-router";
import { Check, Palette, Type } from "lucide-react";
import { useI18n } from "@/i18n";
import { useTheme } from "@/themes";
import { useMotionPreference } from "@/hooks/useMotionPreference";
import type { MotionPreference } from "@/lib/motion-preference";
import { cn } from "@/lib/utils";

interface LinkGroup {
  title: string;
  links: Array<{ to: string; label: string }>;
}

const MOTION_OPTIONS: Array<{
  value: MotionPreference;
  labelKey: "motionSystem" | "motionOn" | "motionOff";
  fallback: string;
}> = [
  { value: "system", labelKey: "motionSystem", fallback: "Match system" },
  { value: "on", labelKey: "motionOn", fallback: "On" },
  { value: "off", labelKey: "motionOff", fallback: "Off" },
];

/**
 * Unified settings center (Track W): the appearance controls (theme, font,
 * motion — OpenBot-style Appearance → Motion) plus grouped jump links to the
 * existing configuration pages, so the sidebar keeps one Settings entry.
 */
export default function SettingsPage() {
  const { t } = useI18n();
  const { themeName, availableThemes, setTheme, fontId, fontChoices, setFont } = useTheme();
  const { preference: motionPreference, setPreference: setMotionPreference } = useMotionPreference();
  const copy = t.settingsPage ?? {};
  const nav = t.app.nav;

  const groups: LinkGroup[] = [
    {
      title: nav.models,
      links: [{ to: "/models", label: nav.models }],
    },
    {
      title: t.settingsPage?.linksTitle ?? "Connect",
      links: [
        { to: "/channels", label: "Channels" },
        { to: "/mcp", label: "MCP" },
        { to: "/webhooks", label: "Webhooks" },
        { to: "/pairing", label: "Pairing" },
      ],
    },
    {
      title: nav.skills,
      links: [
        { to: "/skills", label: nav.skills },
        { to: "/plugins", label: nav.plugins },
      ],
    },
    {
      title: nav.config,
      links: [
        { to: "/config", label: nav.config },
        { to: "/env", label: nav.keys },
        { to: "/system", label: t.app.system },
        { to: "/logs", label: nav.logs },
        { to: "/docs", label: nav.documentation },
      ],
    },
    {
      title: nav.profiles,
      links: [
        { to: "/usage", label: "用量" },
        { to: "/profiles", label: nav.profiles },
        { to: "/inbox", label: nav.inbox ?? "Inbox" },
      ],
    },
  ];

  return (
    <div className="mx-auto flex w-full max-w-3xl flex-col gap-5" data-testid="settings-page">
      <header>
        <h1 className="text-xl font-semibold text-text-primary">
          {copy.title ?? "Settings"}
        </h1>
        <p className="mt-1 text-sm text-text-secondary">
          {copy.subtitle ?? "Appearance, models, connections and system in one place."}
        </p>
      </header>

      <section
        className="rounded-lg border border-current/15 p-4"
        aria-label={copy.appearanceTitle ?? "Appearance"}
        data-testid="settings-appearance"
      >
        <h2 className="flex items-center gap-2 text-sm font-semibold text-text-primary">
          <Palette className="h-4 w-4" aria-hidden />
          {copy.appearanceTitle ?? "Appearance"}
        </h2>
        <p className="mt-1 text-xs text-text-tertiary">
          {copy.appearanceHint ?? "Theme, font and motion for this browser."}
        </p>

        <div className="mt-4 flex flex-col gap-2">
          <span className="text-xs font-medium tracking-wide text-text-secondary">
            {copy.theme ?? "Theme"}
          </span>
          <div className="grid grid-cols-2 gap-2 sm:grid-cols-3" role="group" aria-label={copy.theme ?? "Theme"}>
            {availableThemes.map((theme) => {
              const active = theme.name === themeName;
              return (
                <button
                  key={theme.name}
                  type="button"
                  aria-pressed={active}
                  onClick={() => setTheme(theme.name)}
                  className={cn(
                    "flex items-center justify-between gap-2 rounded border px-3 py-2 text-left text-sm",
                    active
                      ? "border-midground/60 text-midground"
                      : "border-current/15 text-text-secondary hover:text-midground",
                  )}
                >
                  <span className="truncate">{theme.label}</span>
                  {active ? <Check className="h-3.5 w-3.5 shrink-0" aria-hidden /> : null}
                </button>
              );
            })}
          </div>
        </div>

        <div className="mt-4 flex flex-col gap-2">
          <span className="flex items-center gap-1.5 text-xs font-medium tracking-wide text-text-secondary">
            <Type className="h-3.5 w-3.5" aria-hidden />
            {copy.font ?? "Font"}
          </span>
          <div className="flex flex-wrap gap-2" role="group" aria-label={copy.font ?? "Font"}>
            {fontChoices.map((font) => {
              const active = font.id === fontId;
              return (
                <button
                  key={font.id}
                  type="button"
                  aria-pressed={active}
                  onClick={() => setFont(font.id)}
                  style={{ fontFamily: font.stack }}
                  className={cn(
                    "rounded border px-3 py-1.5 text-sm",
                    active
                      ? "border-midground/60 text-midground"
                      : "border-current/15 text-text-secondary hover:text-midground",
                  )}
                >
                  {font.label}
                </button>
              );
            })}
          </div>
        </div>

        <div className="mt-4 flex flex-col gap-2">
          <span className="text-xs font-medium tracking-wide text-text-secondary">
            {copy.motion ?? "Motion"}
          </span>
          <div className="flex flex-wrap gap-2" role="group" aria-label={copy.motion ?? "Motion"}>
            {MOTION_OPTIONS.map((option) => {
              const active = motionPreference === option.value;
              return (
                <button
                  key={option.value}
                  type="button"
                  aria-pressed={active}
                  onClick={() => setMotionPreference(option.value)}
                  className={cn(
                    "rounded border px-3 py-1.5 text-sm",
                    active
                      ? "border-midground/60 text-midground"
                      : "border-current/15 text-text-secondary hover:text-midground",
                  )}
                >
                  {t.theme?.[option.labelKey] ?? option.fallback}
                </button>
              );
            })}
          </div>
        </div>
      </section>

      <section
        className="rounded-lg border border-current/15 p-4"
        aria-label={copy.linksTitle ?? "All settings"}
        data-testid="settings-links"
      >
        <h2 className="text-sm font-semibold text-text-primary">
          {copy.linksTitle ?? "All settings"}
        </h2>
        <div className="mt-3 grid grid-cols-1 gap-4 sm:grid-cols-2">
          {groups.map((group) => (
            <div key={group.title}>
              <div className="mb-1 text-xs tracking-[0.08em] text-text-tertiary">{group.title}</div>
              <ul className="flex flex-col">
                {group.links.map((link) => (
                  <li key={link.to}>
                    <Link
                      to={link.to}
                      className="block rounded px-2 py-1.5 text-sm text-text-secondary hover:bg-midground/10 hover:text-midground"
                    >
                      {link.label}
                    </Link>
                  </li>
                ))}
              </ul>
            </div>
          ))}
        </div>
      </section>
    </div>
  );
}
