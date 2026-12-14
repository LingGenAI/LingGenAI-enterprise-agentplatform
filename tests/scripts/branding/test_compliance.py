"""Brand reserved-word scanning uses exact, auditable exemptions."""

import json

from branding.compliance import Finding, scan


def write_config(tmp_path, *, allowlist=None):
    config = {
        "scan_paths": ["ui"],
        "scan_excludes": ["**/*.test.ts"],
        "reserved_terms": ["Hermes Agent", "Nous Portal"],
        "allowlist": allowlist or [],
    }
    path = tmp_path / "brand.json"
    path.write_text(json.dumps(config), encoding="utf-8")
    return path


def test_scan_reports_product_terms_and_skips_tests(tmp_path):
    ui = tmp_path / "ui"
    ui.mkdir()
    (ui / "login.ts").write_text("const title = 'Hermes Agent + Nous Portal'", encoding="utf-8")
    (ui / "login.test.ts").write_text("const title = 'Hermes Agent'", encoding="utf-8")

    findings = scan(tmp_path, write_config(tmp_path))

    assert [(finding.path, finding.line, finding.term) for finding in findings] == [
        ("ui/login.ts", 1, "Hermes Agent"),
        ("ui/login.ts", 1, "Nous Portal"),
    ]
    assert all(isinstance(finding, Finding) for finding in findings)


def test_allowlist_requires_both_path_and_term(tmp_path):
    ui = tmp_path / "ui"
    ui.mkdir()
    (ui / "notice.ts").write_text("export const upstream = 'Hermes Agent / Nous Portal'", encoding="utf-8")
    config = write_config(
        tmp_path,
        allowlist=[{"path": "ui/notice.ts", "term": "Hermes Agent", "reason": "license attribution"}],
    )

    findings = scan(tmp_path, config)

    assert [(finding.term, finding.excerpt) for finding in findings] == [
        ("Nous Portal", "export const upstream = 'Hermes Agent / Nous Portal'")
    ]
