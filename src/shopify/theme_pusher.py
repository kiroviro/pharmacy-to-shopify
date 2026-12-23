"""
ThemePusher — push Shopify theme assets via the Admin API.

Encapsulates file reading, binary/text detection, asset key generation,
and API calls. Accepts all dependencies via constructor for testability.
"""

from __future__ import annotations

import base64
import logging
from pathlib import Path

from .api_client import ShopifyAPIClient

logger = logging.getLogger(__name__)

BINARY_EXTENSIONS = {
    ".png", ".jpg", ".jpeg", ".gif", ".webp", ".svg", ".ico",
    ".woff", ".woff2", ".ttf", ".eot",
}

LIVE_ROLE = "main"

# Holds the whole theme-editor state. Pushing a stale local copy wipes the
# settings the store owner made in the theme editor.
SETTINGS_DATA_KEY = "config/settings_data.json"


class ThemePushRefused(Exception):
    """The push must not go ahead; the message says why."""


def describe_theme(theme: dict) -> str:
    """One-line description of a theme: id, name and role."""
    return f'{theme["id"]} "{theme.get("name", "")}" (role: {theme.get("role", "unknown")})'


def resolve_target_theme(client: ShopifyAPIClient, theme_id: str, allow_live: bool) -> dict:
    """Look the target theme up on the store and return it.

    Raises ThemePushRefused when the themes cannot be fetched, the id does not
    exist, the theme is live and allow_live is False, or allow_live is True
    and the theme is not the live one.
    """
    result = client.rest_request("GET", "themes.json")
    if result is None:
        raise ThemePushRefused("Could not fetch the themes of the store (see log for details).")
    themes = result.get("themes", [])
    live = next((t for t in themes if t.get("role") == LIVE_ROLE), None)
    live_text = describe_theme(live) if live else "none found"
    target = next((t for t in themes if str(t["id"]) == str(theme_id)), None)

    if target is None:
        raise ThemePushRefused(
            f"Theme {theme_id} does not exist on this store. The live theme is {live_text}. "
            "Run --list-themes to see all themes."
        )
    if target.get("role") == LIVE_ROLE and not allow_live:
        raise ThemePushRefused(f"Theme {describe_theme(target)} is the LIVE theme. Pass --live to push to it.")
    if allow_live and target.get("role") != LIVE_ROLE:
        raise ThemePushRefused(
            f"--live was given, but theme {describe_theme(target)} is not the live theme. "
            f"The live theme is {live_text}."
        )
    return target


class ThemePusher:
    """Push theme files to Shopify via the Admin API."""

    def __init__(
        self,
        client: ShopifyAPIClient,
        theme_id: str,
        theme_dir: Path,
        allow_settings_data: bool = False,
    ) -> None:
        self.client = client
        self.theme_id = theme_id
        self.theme_dir = theme_dir
        self.allow_settings_data = allow_settings_data

    def refuses(self, file_path: Path) -> bool:
        """True for config/settings_data.json unless pushing it was explicitly allowed."""
        return self.theme_key(file_path) == SETTINGS_DATA_KEY and not self.allow_settings_data

    def theme_key(self, file_path: Path) -> str:
        """Convert absolute path to Shopify asset key, e.g. 'assets/component-card.css'."""
        return str(file_path.relative_to(self.theme_dir))

    def build_asset_payload(self, file_path: Path) -> dict:
        """Build the asset dict for the API PUT request."""
        key = self.theme_key(file_path)
        if file_path.suffix.lower() in BINARY_EXTENSIONS:
            encoded = base64.b64encode(file_path.read_bytes()).decode("utf-8")
            return {"key": key, "attachment": encoded}
        # Decode the bytes as they are: read_text() would turn CRLF into LF.
        return {"key": key, "value": file_path.read_bytes().decode("utf-8")}

    def push_file(self, file_path: Path, dry_run: bool = False) -> bool:
        """
        Push a single theme file to Shopify.

        Returns True on success (or dry run), False on error or missing file.
        """
        key = self.theme_key(file_path)

        if self.refuses(file_path):
            print(f"  [refused] {key}  (theme editor state; pass --with-settings-data to push it)")
            return False

        if not file_path.exists():
            print(f"  [skip]  {key}  (file not found)")
            return False

        if dry_run:
            size = file_path.stat().st_size
            print(f"  [dry]   {key}  ({size:,} bytes)")
            return True

        asset = self.build_asset_payload(file_path)
        result = self.client.rest_request(
            "PUT", f"themes/{self.theme_id}/assets.json", data={"asset": asset}
        )
        if result is not None:
            updated_at = result.get("asset", {}).get("updated_at", "")
            print(f"  [ok]    {key}  ({updated_at})")
            return True

        print(f"  [error] {key}  (see log for details)")
        return False

    def collect_theme_files(self) -> list[Path]:
        """Return all text/binary theme files, excluding non-theme artifacts."""
        exclude = {".git", "node_modules", ".DS_Store", "THEME_INFO.json", "README.md"}
        return [
            f
            for f in sorted(self.theme_dir.rglob("*"))
            if f.is_file() and not any(part in exclude for part in f.parts)
        ]
