"""Path-glob contracts shared by brand text and compliance rules."""

from branding.globs import glob_match


def test_double_star_matches_zero_or_more_directories():
    assert glob_match("ui/login.ts", "ui/**/*.ts")
    assert glob_match("ui/nested/login.ts", "ui/**/*.ts")
    assert not glob_match("internal.ts", "ui/**/*.ts")
    assert not glob_match("ui/login.tsx", "ui/**/*.ts")


def test_single_star_stays_within_one_segment():
    assert glob_match("apps/desktop/src/i18n/en.ts", "apps/desktop/src/i18n/*.ts")
    assert not glob_match("apps/desktop/src/i18n/de/boot.ts", "apps/desktop/src/i18n/*.ts")


def test_exclude_patterns_catch_nested_test_files():
    assert glob_match("apps/desktop/src/lib/api.test.ts", "**/*.test.*")
    assert glob_match("apps/desktop/src/fixtures/x.json", "**/fixtures/**")
    assert not glob_match("apps/desktop/src/lib/api.ts", "**/*.test.*")
