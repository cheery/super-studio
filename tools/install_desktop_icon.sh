#!/usr/bin/env bash
# Install Super Studio launcher onto Ubuntu Desktop and Applications menu.
set -euo pipefail

STUDIO_DIR="/home/henri/super-studio"
DESKTOP_SRC="${STUDIO_DIR}/assets/super-studio.desktop"
APP_DIR="${HOME}/.local/share/applications"
ICON_BASE="${HOME}/.local/share/icons/hicolor"

mkdir -p "${APP_DIR}" "${HOME}/Desktop"
for sz in 48 64 128 256 512; do
    mkdir -p "${ICON_BASE}/${sz}x${sz}/apps"
    cp "${STUDIO_DIR}/assets/icons/super-studio-${sz}.png" "${ICON_BASE}/${sz}x${sz}/apps/super-studio.png"
done

cp "${DESKTOP_SRC}" "${APP_DIR}/super-studio.desktop"
chmod +x "${APP_DIR}/super-studio.desktop"

cp "${DESKTOP_SRC}" "${HOME}/Desktop/super-studio.desktop"
chmod +x "${HOME}/Desktop/super-studio.desktop"

if command -v gio >/dev/null 2>&1; then
    gio set "${HOME}/Desktop/super-studio.desktop" metadata::trusted true 2>/dev/null || true
fi
if command -v update-desktop-database >/dev/null 2>&1; then
    update-desktop-database "${APP_DIR}" 2>/dev/null || true
fi
if command -v gtk-update-icon-cache >/dev/null 2>&1; then
    gtk-update-icon-cache -f -t "${ICON_BASE}" 2>/dev/null || true
fi
echo "Installed Super Studio desktop icon -> ${HOME}/Desktop/super-studio.desktop and ${APP_DIR}/super-studio.desktop"
