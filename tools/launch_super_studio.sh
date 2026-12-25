#!/usr/bin/env bash
# Launch Super Studio Native Vulkan Gesso Desktop Studio from Ubuntu Desktop / App Menu.
set -euo pipefail

STUDIO_DIR="/home/henri/super-studio"
DEFAULT_PROJECT="${HOME}/super-studio-projects/default"
LOG_DIR="${HOME}/.cache/super-studio"
mkdir -p "${LOG_DIR}" "${DEFAULT_PROJECT}"

cd "${STUDIO_DIR}"

# Ensure user-local binaries (gesso_watch, node, ffmpeg) are always on PATH from GNOME Desktop
export PATH="${HOME}/gesso/target/release:${HOME}/.local/bin:${HOME}/.cargo/bin:/usr/local/bin:/usr/bin:/bin:${PATH:-}"
# Match `super-studio.desktop` (`StartupWMClass=super-studio`) so Ubuntu Wayland/X11 dock groups under our icon
export GESSO_APP_ID="${GESSO_APP_ID:-super-studio}"

# Pick the first Python that can actually import numpy + ui.gesso_app (avoids stale/empty .venv symlinks!)
PYTHON_BIN=""
for cand in "/usr/bin/python3" "$(command -v python3 || true)" "${STUDIO_DIR}/.venv/bin/python3"; do
    if [[ -n "${cand}" && -x "${cand}" ]]; then
        if "${cand}" -c "import numpy, ui.gesso_app" >/dev/null 2>&1; then
            PYTHON_BIN="${cand}"
            break
        fi
    fi
done

if [[ -z "${PYTHON_BIN}" ]]; then
    echo "[$(date -Is)] ERROR: No Python with numpy + ui.gesso_app found!" >> "${LOG_DIR}/desktop.log"
    exit 1
fi

echo "[$(date -Is)] Launching Super Studio with ${PYTHON_BIN}" >> "${LOG_DIR}/desktop.log"
exec "${PYTHON_BIN}" -m ui --project "${DEFAULT_PROJECT}" --gesso "$@" >> "${LOG_DIR}/desktop.log" 2>&1
