#!/usr/bin/env python3
"""
Push theme files to Shopify via the Admin API.

Before anything is sent the target theme is looked up on the store and its
role is printed. A push to the live theme (role "main") needs --live; without
it the script stops. An unknown theme id stops the script too.

config/settings_data.json holds the theme editor state and is never pushed
unless --with-settings-data is given. Text files are uploaded with the line
endings they have on disk.

Usage:
    # Push one or more specific files to the live theme
    python scripts/push_theme.py assets/component-card.css --live
    python scripts/push_theme.py sections/multicolumn.liquid templates/index.json --live

    # Push all files in the theme repo (settings_data.json is left out)
    python scripts/push_theme.py --all --live

    # Preview what would be pushed without sending (does not contact the store)
    python scripts/push_theme.py --dry-run assets/component-card.css
    python scripts/push_theme.py --dry-run --all

    # List available themes on the store
    python scripts/push_theme.py --list-themes

    # Push to a specific (non-live) staging theme: no --live
    python scripts/push_theme.py --theme 200012345678 sections/featured-collection.liquid
    python scripts/push_theme.py --theme 200012345678 --all
"""

import argparse
import os
import sys
from pathlib import Path

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from src.common.credentials import load_shopify_credentials
from src.shopify.api_client import ShopifyAPIClient
from src.shopify.theme_pusher import (
    SETTINGS_DATA_KEY,
    ThemePusher,
    ThemePushRefused,
    describe_theme,
    resolve_target_theme,
)

DEFAULT_THEME_ID = os.getenv("SHOPIFY_THEME_ID", "195131081041")
THEME_DIR = Path(__file__).parent.parent.parent / "viapharma.us-theme"


def list_themes(client: ShopifyAPIClient, theme_id: str) -> None:
    """Print all themes on the store."""
    result = client.rest_request("GET", "themes.json")
    if result is None:
        print("[error] Failed to fetch themes (see log for details)")
        sys.exit(1)
    themes = result.get("themes", [])
    print(f"{'ID':<20} {'ROLE':<12} NAME")
    print("-" * 60)
    for t in themes:
        role = t.get("role", "")
        marker = " ← current" if str(t["id"]) == str(theme_id) else ""
        print(f"{t['id']:<20} {role:<12} {t['name']}{marker}")


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Push Shopify theme files via Admin API.",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=__doc__,
    )
    parser.add_argument("files", nargs="*", help="File paths relative to theme root")
    parser.add_argument("--all", action="store_true", help="Push all files in the theme repo")
    parser.add_argument("--dry-run", action="store_true", help="Show what would be pushed without sending")
    parser.add_argument("--list-themes", action="store_true", help="List all themes on the store and exit")
    parser.add_argument(
        "--theme",
        metavar="THEME_ID",
        help=f"Target theme ID (default: SHOPIFY_THEME_ID, else {DEFAULT_THEME_ID}). Use for staging themes during upgrades.",
    )
    parser.add_argument(
        "--live",
        action="store_true",
        help="Required to push to the live theme (role 'main'). Without it a push to the live theme stops.",
    )
    parser.add_argument(
        "--with-settings-data",
        action="store_true",
        help=f"Allow pushing {SETTINGS_DATA_KEY}. It replaces everything set in the theme editor.",
    )
    args = parser.parse_args()

    client = None
    if not args.dry_run or args.list_themes:
        shop, token = load_shopify_credentials()
        client = ShopifyAPIClient(shop, token)

    if args.list_themes:
        list_themes(client, DEFAULT_THEME_ID)
        return

    if not args.files and not args.all:
        parser.print_help()
        sys.exit(1)

    theme_id = args.theme or DEFAULT_THEME_ID
    pusher = ThemePusher(
        client=client,
        theme_id=theme_id,
        theme_dir=THEME_DIR,
        allow_settings_data=args.with_settings_data,
    )

    files = pusher.collect_theme_files() if args.all else [THEME_DIR / f for f in args.files]

    refused = [f for f in files if pusher.refuses(f)]
    if refused and not args.all:
        print(f"[error] {SETTINGS_DATA_KEY} holds the theme editor state; a stale copy wipes the settings made there.")
        print("        Nothing was pushed. Pass --with-settings-data to push it on purpose.")
        sys.exit(1)
    if refused:
        print(f"[skip] {SETTINGS_DATA_KEY} is left out of --all (pass --with-settings-data to include it)")
        files = [f for f in files if f not in refused]

    if client:
        # Look the theme up before anything is sent: the id may be stale or live.
        try:
            theme = resolve_target_theme(client, theme_id, allow_live=args.live)
        except ThemePushRefused as refusal:
            print(f"[error] {refusal}")
            print("        Nothing was pushed.")
            sys.exit(1)
        target_label = f"theme {describe_theme(theme)}"
    else:
        target_label = f"theme {theme_id} (role not checked: dry run does not contact the store)"

    shop_display = f"{client.shop}.myshopify.com" if client else "(dry-run)"
    mode = "DRY RUN — " if args.dry_run else ""
    print(f"\n{mode}Pushing to {target_label} on {shop_display}")
    print(f"Theme dir: {THEME_DIR}")
    print(f"Files: {len(files)}\n")

    ok = failed = skipped = 0
    for f in files:
        result = pusher.push_file(f, dry_run=args.dry_run)
        if result:
            ok += 1
        elif f.exists():
            failed += 1
        else:
            skipped += 1

    print(f"\nDone. {ok} pushed, {failed} failed, {skipped} skipped.")
    if failed:
        sys.exit(1)


if __name__ == "__main__":
    main()
