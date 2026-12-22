#!/usr/bin/env bash
# Fetch the WhiteSur themes at the revisions pinned in config/orchard.conf and
# lay them out under DEST/usr/share/{themes,icons} for the orchard-themes package.
# Usage: stage-themes.sh DEST [SRC_CACHE]
set -euo pipefail
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT="$(dirname "$HERE")"
# shellcheck source=../config/orchard.conf
source "$ROOT/config/orchard.conf"
DEST="$1"
SRC="${2:-$DEST.src}"
mkdir -p "$SRC"

fetch_repo() {
    local name="$1" url="$2" rev="$3"
    if [[ ! -d "$SRC/$name/.git" ]]; then
        git clone -q --filter=blob:none "$url" "$SRC/$name"
    fi
    git -C "$SRC/$name" fetch -q --depth 1 origin "$rev" || true
    git -C "$SRC/$name" checkout -q "$rev"
}

fetch_repo WhiteSur-gtk-theme  https://github.com/vinceliuice/WhiteSur-gtk-theme.git  "$WHITESUR_GTK_REV"
fetch_repo WhiteSur-icon-theme https://github.com/vinceliuice/WhiteSur-icon-theme.git "$WHITESUR_ICON_REV"
fetch_repo WhiteSur-cursors    https://github.com/vinceliuice/WhiteSur-cursors.git    "$WHITESUR_CURSOR_REV"

themes="$DEST/usr/share/themes" icons="$DEST/usr/share/icons"
mkdir -p "$themes" "$icons"
for v in WhiteSur-Light WhiteSur-Dark WhiteSur-Light-solid WhiteSur-Dark-solid; do
    rm -rf "${themes:?}/$v"
    tar -xJf "$SRC/WhiteSur-gtk-theme/release/$v.tar.xz" -C "$themes"
done
rm -rf "$icons/WhiteSur-cursors"
cp -a "$SRC/WhiteSur-cursors/dist" "$icons/WhiteSur-cursors"
"$ROOT/scripts/install-whitesur-icons.sh" "$SRC/WhiteSur-icon-theme" "$icons"
echo "Themes staged in $DEST"
