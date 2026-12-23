"""Tests for ThemePusher (src/shopify/theme_pusher.py) and scripts/push_theme.py."""

import base64
import sys
from unittest.mock import MagicMock

import pytest

from scripts import push_theme
from src.shopify.theme_pusher import ThemePusher, ThemePushRefused, resolve_target_theme


def _pusher(tmp_path, client=None) -> ThemePusher:
    """Create a ThemePusher with tmp_path as theme_dir and optional mock client."""
    return ThemePusher(
        client=client or MagicMock(),
        theme_id="195131081041",
        theme_dir=tmp_path,
    )


# ── theme_key ────────────────────────────────────────────────────────────────


class TestThemeKey:
    def test_converts_asset_path(self, tmp_path):
        pusher = _pusher(tmp_path)
        file_path = tmp_path / "assets" / "component-card.css"
        assert pusher.theme_key(file_path) == "assets/component-card.css"

    def test_converts_section_path(self, tmp_path):
        pusher = _pusher(tmp_path)
        file_path = tmp_path / "sections" / "header.liquid"
        assert pusher.theme_key(file_path) == "sections/header.liquid"

    def test_converts_nested_path(self, tmp_path):
        pusher = _pusher(tmp_path)
        file_path = tmp_path / "templates" / "customers" / "login.json"
        assert pusher.theme_key(file_path) == "templates/customers/login.json"


# ── build_asset_payload ──────────────────────────────────────────────────────


class TestBuildAssetPayload:
    def test_text_file_uses_value(self, tmp_path):
        css_file = tmp_path / "test.css"
        css_file.write_text("body { color: red; }", encoding="utf-8")
        pusher = _pusher(tmp_path)

        payload = pusher.build_asset_payload(css_file)

        assert payload["key"] == "test.css"
        assert payload["value"] == "body { color: red; }"
        assert "attachment" not in payload

    def test_binary_file_uses_attachment(self, tmp_path):
        png_file = tmp_path / "logo.png"
        png_content = b"\x89PNG\r\n\x1a\n"
        png_file.write_bytes(png_content)
        pusher = _pusher(tmp_path)

        payload = pusher.build_asset_payload(png_file)

        assert payload["key"] == "logo.png"
        assert payload["attachment"] == base64.b64encode(png_content).decode("utf-8")
        assert "value" not in payload

    def test_svg_treated_as_binary(self, tmp_path):
        svg_file = tmp_path / "icon.svg"
        svg_file.write_bytes(b"<svg></svg>")
        pusher = _pusher(tmp_path)

        payload = pusher.build_asset_payload(svg_file)

        assert "attachment" in payload

    def test_liquid_treated_as_text(self, tmp_path):
        liquid_file = tmp_path / "header.liquid"
        liquid_file.write_text("{{ shop.name }}", encoding="utf-8")
        pusher = _pusher(tmp_path)

        payload = pusher.build_asset_payload(liquid_file)

        assert "value" in payload


# ── push_file ────────────────────────────────────────────────────────────────


class TestPushFile:
    def test_missing_file_returns_false(self, tmp_path):
        pusher = _pusher(tmp_path)
        missing = tmp_path / "nonexistent.css"

        assert pusher.push_file(missing) is False

    def test_dry_run_skips_api_call(self, tmp_path):
        mock_client = MagicMock()
        pusher = _pusher(tmp_path, client=mock_client)
        css_file = tmp_path / "test.css"
        css_file.write_text("body {}", encoding="utf-8")

        result = pusher.push_file(css_file, dry_run=True)

        assert result is True
        mock_client.rest_request.assert_not_called()

    def test_success_returns_true(self, tmp_path):
        mock_client = MagicMock()
        mock_client.rest_request.return_value = {"asset": {"updated_at": "2026-01-01"}}
        pusher = _pusher(tmp_path, client=mock_client)
        css_file = tmp_path / "test.css"
        css_file.write_text("body {}", encoding="utf-8")

        result = pusher.push_file(css_file)

        assert result is True
        mock_client.rest_request.assert_called_once()

    def test_api_error_returns_false(self, tmp_path):
        mock_client = MagicMock()
        mock_client.rest_request.return_value = None
        pusher = _pusher(tmp_path, client=mock_client)
        css_file = tmp_path / "test.css"
        css_file.write_text("body {}", encoding="utf-8")

        result = pusher.push_file(css_file)

        assert result is False


# ── collect_theme_files ──────────────────────────────────────────────────────


class TestCollectThemeFiles:
    def test_excludes_git_and_node_modules(self, tmp_path):
        (tmp_path / "assets").mkdir()
        (tmp_path / "assets" / "style.css").write_text("body {}")
        (tmp_path / ".git").mkdir()
        (tmp_path / ".git" / "config").write_text("gitconfig")
        (tmp_path / "node_modules").mkdir()
        (tmp_path / "node_modules" / "pkg.js").write_text("module")
        pusher = _pusher(tmp_path)

        files = pusher.collect_theme_files()

        names = [f.name for f in files]
        assert "style.css" in names
        assert "config" not in names
        assert "pkg.js" not in names

    def test_includes_theme_files(self, tmp_path):
        (tmp_path / "assets").mkdir()
        (tmp_path / "sections").mkdir()
        (tmp_path / "assets" / "base.css").write_text("*{}")
        (tmp_path / "sections" / "header.liquid").write_text("<header/>")
        pusher = _pusher(tmp_path)

        files = pusher.collect_theme_files()

        names = [f.name for f in files]
        assert "base.css" in names
        assert "header.liquid" in names

    def test_excludes_ds_store(self, tmp_path):
        (tmp_path / "assets").mkdir()
        (tmp_path / "assets" / "style.css").write_text("body {}")
        (tmp_path / ".DS_Store").write_text("")
        pusher = _pusher(tmp_path)

        files = pusher.collect_theme_files()

        names = [f.name for f in files]
        assert ".DS_Store" not in names

    def test_returns_path_objects(self, tmp_path):
        (tmp_path / "assets").mkdir()
        (tmp_path / "assets" / "style.css").write_text("*{}")
        pusher = _pusher(tmp_path)

        files = pusher.collect_theme_files()

        assert all(isinstance(f, __import__("pathlib").Path) for f in files)


# ── line endings ─────────────────────────────────────────────────────────────


def test_text_file_keeps_windows_line_endings(tmp_path):
    original = b"<div>\r\n  {{ shop.name }}\r\n</div>\r\n"
    liquid_file = tmp_path / "header.liquid"
    liquid_file.write_bytes(original)

    asset = _pusher(tmp_path).build_asset_payload(liquid_file)

    assert asset["value"].encode("utf-8") == original


# ── config/settings_data.json ────────────────────────────────────────────────


@pytest.mark.parametrize("allow_settings_data, pushed", [(False, False), (True, True)])
def test_settings_data_is_pushed_only_when_allowed(tmp_path, allow_settings_data, pushed):
    client = MagicMock()
    client.rest_request.return_value = {"asset": {}}
    pusher = ThemePusher(client, "111", tmp_path, allow_settings_data=allow_settings_data)
    settings_file = tmp_path / "config" / "settings_data.json"
    settings_file.parent.mkdir()
    settings_file.write_text("{}", encoding="utf-8")

    assert pusher.push_file(settings_file) is pushed
    assert client.rest_request.called is pushed


# ── target theme ─────────────────────────────────────────────────────────────

THEMES = [
    {"id": 111, "name": "Storefront", "role": "main"},
    {"id": 222, "name": "Staging copy", "role": "unpublished"},
]


def _store(themes=THEMES) -> MagicMock:
    """Fake API client: GET returns the theme list, PUT accepts the asset."""
    client = MagicMock(shop="test-store")
    client.rest_request.side_effect = lambda method, endpoint, data=None: (
        {"themes": themes} if method == "GET" else {"asset": {"updated_at": "now"}}
    )
    return client


class TestResolveTargetTheme:
    @pytest.mark.parametrize("theme_id, allow_live, role", [("111", True, "main"), ("222", False, "unpublished")])
    def test_returns_the_theme_with_its_role(self, theme_id, allow_live, role):
        theme = resolve_target_theme(_store(), theme_id, allow_live=allow_live)

        assert str(theme["id"]) == theme_id
        assert theme["role"] == role

    @pytest.mark.parametrize(
        "themes, theme_id, allow_live, message",
        [
            (THEMES, "111", False, r'111 "Storefront".*LIVE theme.*--live'),
            (THEMES, "333", False, r"333 does not exist.*111"),
            (THEMES, "333", True, r"333 does not exist"),
            (THEMES, "222", True, r'222 "Staging copy".*not the live theme.*111 "Storefront"'),
            (None, "111", True, r"Could not fetch"),
        ],
    )
    def test_refuses(self, themes, theme_id, allow_live, message):
        client = _store(themes)
        if themes is None:
            client.rest_request.side_effect = None
            client.rest_request.return_value = None

        with pytest.raises(ThemePushRefused, match=message):
            resolve_target_theme(client, theme_id, allow_live=allow_live)


# ── scripts/push_theme.py command line ───────────────────────────────────────


@pytest.mark.parametrize(
    "arguments, exit_code, pushed_keys",
    [
        (["assets/a.css", "--live"], 0, ["assets/a.css"]),
        (["assets/a.css"], 1, []),  # default theme is live: --live is required
        (["--theme", "222", "assets/a.css"], 0, ["assets/a.css"]),
        (["--theme", "333", "assets/a.css"], 1, []),  # unknown theme id
        (["--live", "assets/a.css", "config/settings_data.json"], 1, []),
        (["--live", "--with-settings-data", "config/settings_data.json"], 0, ["config/settings_data.json"]),
        (["--live", "--all"], 0, ["assets/a.css"]),  # --all leaves settings_data.json out
    ],
)
def test_command_line(monkeypatch, tmp_path, arguments, exit_code, pushed_keys):
    (tmp_path / "assets").mkdir()
    (tmp_path / "assets" / "a.css").write_text("a {}", encoding="utf-8")
    (tmp_path / "config").mkdir()
    (tmp_path / "config" / "settings_data.json").write_text("{}", encoding="utf-8")
    client = _store()
    monkeypatch.setattr(push_theme, "load_shopify_credentials", lambda: ("test-store", "x"))
    monkeypatch.setattr(push_theme, "ShopifyAPIClient", lambda shop, access_token: client)
    monkeypatch.setattr(push_theme, "THEME_DIR", tmp_path)
    monkeypatch.setattr(push_theme, "DEFAULT_THEME_ID", "111")
    monkeypatch.setattr(sys, "argv", ["push_theme.py", *arguments])
    target_theme = arguments[1] if arguments[0] == "--theme" else "111"

    try:
        push_theme.main()
        actual_exit_code = 0
    except SystemExit as stop:
        actual_exit_code = stop.code

    puts = [call for call in client.rest_request.call_args_list if call.args[0] == "PUT"]
    assert actual_exit_code == exit_code
    assert [call.kwargs["data"]["asset"]["key"] for call in puts] == pushed_keys
    assert all(call.args[1] == f"themes/{target_theme}/assets.json" for call in puts)
