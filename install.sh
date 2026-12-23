#!/usr/bin/env bash
# Установка «Niri + Noctalia Themes» в пользовательское окружение.
# Устанавливает: лаунчер в ~/.local/bin, desktop-файл и иконку.
set -euo pipefail

PROJECT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
APP_PY="$PROJECT_DIR/niri_noctalia_themes.py"

BIN_DIR="$HOME/.local/bin"
APPS_DIR="$HOME/.local/share/applications"
ICON_DIR="$HOME/.local/share/icons/hicolor/scalable/apps"

mkdir -p "$BIN_DIR" "$APPS_DIR" "$ICON_DIR"

# Лаунчер (обёртка, чтобы не зависеть от расположения проекта)
cat > "$BIN_DIR/niri-noctalia-themes" <<EOF
#!/usr/bin/env bash
exec python3 "$APP_PY" "\$@"
EOF
chmod +x "$BIN_DIR/niri-noctalia-themes"

cp "$PROJECT_DIR/niri-noctalia-themes.desktop" "$APPS_DIR/"
cp "$PROJECT_DIR/niri-noctalia-themes.svg" "$ICON_DIR/niri-noctalia-themes.svg"

update-desktop-database "$APPS_DIR" 2>/dev/null || true
gtk-update-icon-cache "$HOME/.local/share/icons/hicolor" 2>/dev/null || true

echo "Готово!"
echo "  Лаунчер : $BIN_DIR/niri-noctalia-themes"
echo "  Desktop : $APPS_DIR/niri-noctalia-themes.desktop"
echo "  Иконка  : $ICON_DIR/niri-noctalia-themes.svg"
echo
echo "Теперь запускайте командой: niri-noctalia-themes"
echo "или найдите «Niri + Noctalia Themes» в лаунчере."
