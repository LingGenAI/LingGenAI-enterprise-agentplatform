import React from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";
import { LingGenBrand } from "./LingGenBrand";
import { AnimatedNavIcon } from "./AnimatedNavIcon";

describe("LingGenBrand", () => {
  it("renders the LingGenAI mark and wordmark", () => {
    const html = renderToStaticMarkup(React.createElement(LingGenBrand));
    expect(html).toContain("LingGenAI");
    expect(html).toContain("/linggenai-mark.png");
    expect(html).not.toContain("Hermes");
  });

  it("shows the subtitle when provided and hides the wordmark when collapsed", () => {
    const withSubtitle = renderToStaticMarkup(
      React.createElement(LingGenBrand, { subtitle: "企业智能体平台" }),
    );
    expect(withSubtitle).toContain("企业智能体平台");

    const collapsed = renderToStaticMarkup(React.createElement(LingGenBrand, { collapsed: true }));
    expect(collapsed).toContain("/linggenai-mark.png");
    expect(collapsed).not.toContain(">LingGenAI<");
  });
});

describe("AnimatedNavIcon", () => {
  const Dot = ({ className }: { className?: string }) =>
    React.createElement("svg", { className, "data-testid": "dot" });

  it("marks the active state for CSS motion gating", () => {
    const active = renderToStaticMarkup(
      React.createElement(AnimatedNavIcon, { icon: Dot, active: true }),
    );
    expect(active).toContain('data-active="true"');
    expect(active).toContain("nav-icon-anim");

    const idle = renderToStaticMarkup(React.createElement(AnimatedNavIcon, { icon: Dot }));
    expect(idle).toContain('data-active="false"');
  });
});
