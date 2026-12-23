#!/usr/bin/env python3
"""Niri + Noctalia Themes — менеджер тем для niri и Noctalia.

Сохраняет текущий набор настроек (конфиг niri, конфиг Noctalia и обои)
в именованную «тему» и позволяет переключаться между темами, экспортировать
и импортировать их.

Зависимости: Python 3.11+, PyGObject (gi), GTK4, libadwaita.
"""

import json
import os
import re
import shutil
import subprocess
import sys
import tarfile
import tomllib
from datetime import datetime
from pathlib import Path

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
gi.require_version("Pango", "1.0")
from gi.repository import Adw, Gdk, Gio, GLib, Gtk, Pango  # noqa: E402

APP_ID = "io.github.bat0n.niri-noctalia-themes"
APP_NAME = "Niri + Noctalia Themes"
APP_VERSION = "1.0.0"

# Каталоги данных приложения (соблюдаем XDG).
DATA_DIR = Path(os.environ.get("XDG_DATA_HOME", Path.home() / ".local" / "share"))
DATA_DIR = DATA_DIR / "niri-noctalia-themes"
THEMES_DIR = DATA_DIR / "themes"
BACKUPS_DIR = DATA_DIR / "backups"
SETTINGS_PATH = DATA_DIR / "settings.json"

IMAGE_EXTS = {".jpg", ".jpeg", ".png", ".webp", ".gif", ".bmp", ".avif"}

DEFAULT_SETTINGS = {
    "niri_dir": "~/.config/niri",
    "noctalia_dir": "~/.config/noctalia",
    "exclude": ["plugins"],
    "auto_wallpaper": True,
    "wallpaper_dirs": [],
    "extra_configs": [],
}

# Популярные приложения: подпись → путь к конфигу.
# Точечные файлы в домашней папке (.zshrc и т.п.) тоже разрешены —
# они крошечные и не раздувают тему.
PRESET_CONFIGS = [
    ("Alacritty", "~/.config/alacritty"),
    ("Kitty", "~/.config/kitty"),
    ("WezTerm", "~/.config/wezterm"),
    ("Foot", "~/.config/foot"),
    ("Ghostty", "~/.config/ghostty"),
    ("Fish", "~/.config/fish"),
    ("Zsh", "~/.zshrc"),
    ("Bash", "~/.bashrc"),
    ("Git", "~/.gitconfig"),
    ("Starship", "~/.config/starship.toml"),
    ("Fastfetch", "~/.config/fastfetch"),
    ("Btop", "~/.config/btop"),
    ("Cava", "~/.config/cava"),
    ("Neofetch", "~/.config/neofetch"),
    ("Lazygit", "~/.config/lazygit"),
    ("Micro", "~/.config/micro"),
    ("MPV", "~/.config/mpv"),
    ("Helix", "~/.config/helix"),
    ("Neovim", "~/.config/nvim"),
    ("Tmux", "~/.config/tmux"),
    ("Zellij", "~/.config/zellij"),
    ("Waybar", "~/.config/waybar"),
    ("Rofi", "~/.config/rofi"),
    ("Mako", "~/.config/mako"),
    ("Dunst", "~/.config/dunst"),
    ("Swaync", "~/.config/swaync"),
    ("Yazi", "~/.config/yazi"),
    ("lf", "~/.config/lf"),
]

# Пути, которые считаются «точечными файлами в домашней папке» и разрешены
# как пресеты вне ~/.config.
HOME_DOTFILE_PRESETS = {"~/.zshrc", "~/.bashrc", "~/.gitconfig", "~/.tmux.conf"}


def is_within_config(path: str) -> bool:
    """True, если путь лежит внутри ~/.config (для ограничения веса тем)."""
    p = Path(expand(path)).resolve()
    cfg = Path(expand("~/.config")).resolve()
    try:
        p.relative_to(cfg)
        return True
    except ValueError:
        return False


# ─────────────────────────────────────────────────────────────────────────────
# Автообнаружение визуальных конфигов в ~/.config
# ─────────────────────────────────────────────────────────────────────────────

# Расширения файлов, которые обычно содержат настройку внешнего вида.
VISUAL_EXTENSIONS = {
    ".toml", ".conf", ".yml", ".yaml", ".json", ".cfg", ".ini", ".kdl",
    ".css", ".scss", ".rasi", ".theme", ".colors", ".Xresources",
}

# Ключевые слова, по которым считаем, что в файле настраивается визуал.
# Ищем в любом регистре, но по точным подстрокам (не целым словам).
VISUAL_KEYWORDS = [
    "color", "colour", "palette", "theme", "background", "foreground",
    "font", "opacity", "transparency", "blur", "border", "radius",
    "gradient", "shadow", "alpha", "accent", "scheme", "wallpaper",
    "syntax", "highlight", "cursor", "monospace", "spacing", "margin",
    "padding", "tint", "rgb", "hex", "style", "opacity", "transparent",
    "icon", "glyph", "bar", "dim", "bright", "term", "ansi",
]

# Более строгие признаки: если в файле есть хотя бы один из них, считаем его
# «точно визуальным». Применяется к одиночным JSON/прочим файлам, чтобы
# отсечь сохранённое состояние приложений (config.json с ключом "theme" и т.п.).
STRICT_VISUAL_HINTS = [
    "#",            # hex-цвет вида #rrggbb
    "0x",           # hex-цвет вида 0xRRGGBB
    "rgb(",         # rgb() / rgba()
    "hsl(",
    "opacity",
    "transparency",
    "font_family",
    "font-family",
    "fontfamily",
    "monospace",
    "palette",
    "color_scheme",
    "color-scheme",
    "colorscheme",
    "foreground",
    "background",
    "accent",
    "wallpaper",
]

# Каталоги, которые не считаем визуальными (служебные/кэш/состояние).
SKIP_DIRS = {
    "niri", "noctalia", "gtk-3.0", "gtk-4.0", "dconf", "menus",
    "autostart", "environment.d", "user-tmpfiles.d", "systemd",
    "pulse", "pipewire", "wireplumber", "Code", "cursor", "Cursor",
    "figma-linux", "go", "mozilla", "git",
    "opencode", "Soundux", "yamusic-rs", "zen", "vesktop",
    "Happ", "incy", "AIMP", "rofi.old",
}


def _read_text_preview(path: Path, limit: int = 64 * 1024) -> str:
    """Читает до `limit` байт из текстового файла (с фолбэком на латиницу)."""
    try:
        data = path.read_bytes()[:limit]
    except OSError:
        return ""
    for enc in ("utf-8", "utf-16", "latin-1"):
        try:
            return data.decode(enc, errors="strict")
        except (UnicodeDecodeError, UnicodeError):
            continue
    try:
        return data.decode("utf-8", errors="ignore")
    except Exception:
        return ""


def _file_looks_visual(path: Path) -> bool:
    """Эвристика: считает файл «визуальным», если он содержит цвет/тему/шрифт."""
    if path.suffix.lower() not in VISUAL_EXTENSIONS and path.name != ".Xresources":
        return False
    text = _read_text_preview(path)
    if not text:
        return False
    low = text.lower()
    if not any(kw in low for kw in VISUAL_KEYWORDS):
        return False
    # Для «универсальных» форматов (json/ini/cfg) требуем строгий признак,
    # чтобы не ловить сохранённое состояние приложений (config.json и т.п.).
    if path.suffix.lower() in {".json", ".ini", ".cfg"}:
        return any(h in low for h in STRICT_VISUAL_HINTS)
    return True


def _dir_looks_visual(d: Path) -> bool:
    """Каталог визуальный, если в нём есть хотя бы один визуальный файл."""
    try:
        entries = list(d.iterdir())
    except OSError:
        return False
    # Ограничим глубину: смотрим только файлы в корне и на 1 уровень вглубь.
    checked = 0
    for item in entries:
        if item.is_file():
            if _file_looks_visual(item):
                return True
            checked += 1
        elif item.is_dir():
            for sub in item.iterdir():
                if sub.is_file():
                    if _file_looks_visual(sub):
                        return True
                    checked += 1
                    if checked > 40:
                        break
        if checked > 40:
            break
    return False


def discover_visual_configs(config_dir: str | None = None) -> list:
    """Сканирует ~/.config и возвращает список найденных визуальных конфигов.

    Каждый элемент — кортеж (label, path), где label — имя каталога/файла,
    path — в формате ~/.config/...
    """
    cfg = Path(expand(config_dir or "~/.config"))
    if not cfg.is_dir():
        return []
    results = []
    for item in sorted(cfg.iterdir(), key=lambda p: p.name.lower()):
        if item.name.startswith("."):
            continue
        if item.name in SKIP_DIRS:
            continue
        try:
            if item.is_dir():
                if _dir_looks_visual(item):
                    results.append((item.name, f"~/.config/{item.name}"))
            elif item.is_file():
                if _file_looks_visual(item):
                    results.append((item.name, f"~/.config/{item.name}"))
        except OSError:
            continue
    return results


# ─────────────────────────────────────────────────────────────────────────────
# Утилиты для работы с путями и файлами
# ─────────────────────────────────────────────────────────────────────────────

def expand(path: str) -> str:
    """Раскрывает ~ и переменные окружения в пути."""
    return os.path.expandvars(os.path.expanduser(str(path)))


def sanitize_name(name: str) -> str:
    """Приводит имя темы к безопасному имени каталога."""
    name = name.strip()
    for ch in "/\\\x00":
        name = name.replace(ch, "_")
    return name or "theme"


def copy_tree(src: Path, dst: Path, ignore_names=None):
    """Рекурсивно копирует дерево, пропуская указанные имена и символические ссылки."""
    ignore_names = set(ignore_names or [])
    src = Path(src)
    dst = Path(dst)
    dst.mkdir(parents=True, exist_ok=True)
    for item in src.rglob("*"):
        rel = item.relative_to(src)
        if any(part in ignore_names for part in rel.parts):
            continue
        if item.is_symlink():
            continue
        target = dst / rel
        if item.is_dir():
            target.mkdir(parents=True, exist_ok=True)
        else:
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(item, target)


def count_files(d: Path) -> int:
    if not d.is_dir():
        return 0
    return sum(1 for f in d.rglob("*") if f.is_file())


def detect_wallpapers(noctalia_dir: Path) -> list:
    """Ищет каталоги/файлы обоев в настройках Noctalia ([wallpaper])."""
    noctalia_dir = Path(noctalia_dir)
    results = []
    if noctalia_dir.is_dir():
        for f in sorted(noctalia_dir.glob("*.toml")):
            try:
                with open(f, "rb") as fh:
                    data = tomllib.load(fh)
            except Exception:
                continue
            wp = data.get("wallpaper", {})
            if isinstance(wp, dict):
                for key in ("directory", "directory_light", "directory_dark"):
                    v = wp.get(key)
                    if isinstance(v, str) and v:
                        results.append(expand(v))
                default = wp.get("default", {})
                if isinstance(default, dict):
                    p = default.get("path")
                    if isinstance(p, str) and p:
                        results.append(expand(p))
    # Оставляем только существующие и уникальные пути.
    seen, out = set(), []
    for r in results:
        if r and r not in seen:
            seen.add(r)
            if Path(r).exists():
                out.append(r)
    return out


# ─────────────────────────────────────────────────────────────────────────────
# Работа с настройками и темами
# ─────────────────────────────────────────────────────────────────────────────

def load_settings() -> dict:
    settings = dict(DEFAULT_SETTINGS)
    if SETTINGS_PATH.exists():
        try:
            with open(SETTINGS_PATH, "r", encoding="utf-8") as f:
                settings.update(json.load(f))
        except Exception:
            pass
    # При первом запуске подхватываем существующие папки обоев.
    if not settings.get("wallpaper_dirs") and not SETTINGS_PATH.exists():
        for candidate in ("~/Pictures/Wallpapers", "~/Pictures/wallpapers",
                          "~/Pictures/Wallpaper", "~/Pictures"):
            p = expand(candidate)
            if Path(p).is_dir() and any(Path(p).glob("*")):
                settings["wallpaper_dirs"].append(candidate)
    return settings


def save_settings(settings: dict):
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    with open(SETTINGS_PATH, "w", encoding="utf-8") as f:
        json.dump(settings, f, ensure_ascii=False, indent=2)


def resolve_wallpaper_sources(settings: dict) -> list:
    sources = [expand(p) for p in settings.get("wallpaper_dirs", [])]
    if settings.get("auto_wallpaper", True):
        noctalia_dir = expand(settings.get("noctalia_dir", "~/.config/noctalia"))
        sources += detect_wallpapers(noctalia_dir)
    seen, out = set(), []
    for s in sources:
        if s and s not in seen:
            seen.add(s)
            out.append(s)
    return out


def capture_wallpapers(sources: list, dest_dir: Path) -> list:
    """Копирует обои в каталог темы и возвращает список соответствий source→stored."""
    dest_dir = Path(dest_dir)
    dest_dir.mkdir(parents=True, exist_ok=True)
    files, idx = [], 0
    for src in sources:
        p = Path(src)
        if p.is_dir():
            for f in sorted(p.rglob("*")):
                if f.is_file() and not f.is_symlink():
                    idx += 1
                    stored = f"{idx:04d}-{f.name}"
                    shutil.copy2(f, dest_dir / stored)
                    files.append({"source": str(f), "stored": stored})
        elif p.is_file():
            idx += 1
            stored = f"{idx:04d}-{p.name}"
            shutil.copy2(p, dest_dir / stored)
            files.append({"source": str(p), "stored": stored})
    return files


def capture_extra_configs(paths: list, dest_dir: Path) -> list:
    """Сохраняет произвольные файлы/каталоги (alacritty, zsh, fish и т.д.).

    Возвращает список соответствий, каждое со значением `kind`:
    "file" или "dir", плюс source/stored — исходный путь и имя внутри темы.
    """
    dest_dir = Path(dest_dir)
    dest_dir.mkdir(parents=True, exist_ok=True)
    items, idx = [], 0
    seen_sources = set()
    for raw in paths:
        if not raw:
            continue
        p = Path(expand(raw))
        # Пропускаем несуществующие и уже добавленные пути.
        if not p.exists():
            continue
        key = str(p)
        if key in seen_sources:
            continue
        seen_sources.add(key)

        idx += 1
        stored = f"{idx:04d}-{p.name}"
        if p.is_dir():
            # Копируем дерево каталога под именем stored.
            copy_tree(p, dest_dir / stored)
            items.append({"source": str(p), "stored": stored, "kind": "dir"})
        elif p.is_file():
            shutil.copy2(p, dest_dir / stored)
            items.append({"source": str(p), "stored": stored, "kind": "file"})
    return items


def capture_theme(name: str, description: str, settings: dict) -> tuple:
    """Сохраняет текущее окружение как новую тему. Возвращает (ok, сообщение)."""
    name = sanitize_name(name)
    theme_dir = THEMES_DIR / name
    if theme_dir.exists():
        return False, f"Тема «{name}» уже существует."

    niri_dir = Path(expand(settings.get("niri_dir", "~/.config/niri")))
    noctalia_dir = Path(expand(settings.get("noctalia_dir", "~/.config/noctalia")))

    if not niri_dir.is_dir() and not noctalia_dir.is_dir():
        return False, "Не найдены исходные каталоги конфигурации (niri/noctalia)."

    try:
        theme_dir.mkdir(parents=True, exist_ok=True)
        meta = {
            "name": name,
            "description": description.strip(),
            "created_at": datetime.now().isoformat(timespec="seconds"),
            "components": {},
        }

        if niri_dir.is_dir():
            copy_tree(niri_dir, theme_dir / "niri")
            meta["components"]["niri"] = {"source": str(niri_dir)}

        if noctalia_dir.is_dir():
            copy_tree(noctalia_dir, theme_dir / "noctalia",
                      ignore_names=settings.get("exclude", ["plugins"]))
            meta["components"]["noctalia"] = {"source": str(noctalia_dir)}

        wallpaper_files = capture_wallpapers(
            resolve_wallpaper_sources(settings), theme_dir / "wallpapers")
        meta["components"]["wallpapers"] = {"files": wallpaper_files}

        extra = capture_extra_configs(
            settings.get("extra_configs", []), theme_dir / "extra")
        meta["components"]["extra"] = {"items": extra}

        with open(theme_dir / "theme.json", "w", encoding="utf-8") as f:
            json.dump(meta, f, ensure_ascii=False, indent=2)
        return True, f"Тема «{name}» сохранена."
    except Exception as e:  # noqa: BLE001
        shutil.rmtree(theme_dir, ignore_errors=True)
        return False, f"Ошибка при сохранении: {e}"


def load_theme_meta(name: str) -> dict | None:
    p = THEMES_DIR / name / "theme.json"
    if not p.exists():
        return None
    try:
        with open(p, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return None


def list_themes() -> list:
    """Возвращает список (name, meta), отсортированный от новых к старым."""
    if not THEMES_DIR.is_dir():
        return []
    items = []
    for d in THEMES_DIR.iterdir():
        if d.is_dir():
            meta = load_theme_meta(d.name)
            if meta is not None:
                items.append((d.name, meta))
    items.sort(key=lambda t: t[1].get("created_at", ""), reverse=True)
    return items


def make_backup(theme_dir: Path) -> Path:
    """Создаёт резервную копию текущих настроек перед применением темы."""
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    backup = BACKUPS_DIR / stamp
    backup.mkdir(parents=True, exist_ok=True)
    meta = load_theme_meta(theme_dir.name)
    if not meta:
        return backup
    comps = meta.get("components", {})
    niri_src = comps.get("niri", {}).get("source")
    noct_src = comps.get("noctalia", {}).get("source")
    if niri_src and Path(niri_src).is_dir():
        copy_tree(Path(niri_src), backup / "niri")
    if noct_src and Path(noct_src).is_dir():
        copy_tree(Path(noct_src), backup / "noctalia")
    for f in comps.get("wallpapers", {}).get("files", []):
        sp = Path(f.get("source", ""))
        if sp.is_file():
            (backup / "wallpapers").mkdir(parents=True, exist_ok=True)
            shutil.copy2(sp, backup / "wallpapers" / sp.name)
    for it in comps.get("extra", {}).get("items", []):
        sp = Path(it.get("source", ""))
        kind = it.get("kind", "file")
        if kind == "dir" and sp.is_dir():
            copy_tree(sp, backup / "extra" / sp.name)
        elif sp.is_file():
            (backup / "extra").mkdir(parents=True, exist_ok=True)
            shutil.copy2(sp, backup / "extra" / sp.name)
    return backup


def apply_theme(name: str, settings: dict) -> tuple:
    """Применяет сохранённую тему. Возвращает (ok, сообщение)."""
    theme_dir = THEMES_DIR / name
    meta = load_theme_meta(name)
    if meta is None:
        return False, f"Тема «{name}» не найдена."
    comps = meta.get("components", {})

    try:
        make_backup(theme_dir)

        niri_src = comps.get("niri", {}).get("source")
        if niri_src:
            target = Path(niri_src)
            target.parent.mkdir(parents=True, exist_ok=True)
            if target.exists():
                shutil.rmtree(target)
            shutil.copytree(theme_dir / "niri", target, dirs_exist_ok=True)

        noct_src = comps.get("noctalia", {}).get("source")
        if noct_src:
            target = Path(noct_src)
            target.parent.mkdir(parents=True, exist_ok=True)
            if target.exists():
                shutil.rmtree(target)
            shutil.copytree(theme_dir / "noctalia", target, dirs_exist_ok=True)

        for f in comps.get("wallpapers", {}).get("files", []):
            stored = theme_dir / "wallpapers" / f.get("stored", "")
            dst = Path(f.get("source", ""))
            if stored.is_file():
                dst.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(stored, dst)

        for it in comps.get("extra", {}).get("items", []):
            stored = theme_dir / "extra" / it.get("stored", "")
            dst = Path(it.get("source", ""))
            kind = it.get("kind", "file")
            if kind == "dir" and stored.is_dir():
                if dst.exists():
                    shutil.rmtree(dst)
                shutil.copytree(stored, dst, dirs_exist_ok=True)
            elif stored.is_file():
                dst.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(stored, dst)

        # Перезагрузка niri (best effort); Noctalia перечитывает каталог сама.
        try:
            subprocess.run(["niri", "msg", "action", "reload-config"],
                           check=False, capture_output=True, timeout=5)
        except Exception:
            pass

        return True, f"Тема «{name}» применена."
    except Exception as e:  # noqa: BLE001
        return False, f"Ошибка при применении: {e}"


def delete_theme(name: str) -> tuple:
    theme_dir = THEMES_DIR / name
    if not theme_dir.is_dir():
        return False, f"Тема «{name}» не найдена."
    shutil.rmtree(theme_dir)
    return True, f"Тема «{name}» удалена."


def rename_theme(old: str, new: str) -> tuple:
    new = sanitize_name(new)
    src, dst = THEMES_DIR / old, THEMES_DIR / new
    if not src.is_dir():
        return False, f"Тема «{old}» не найдена."
    if dst.exists():
        return False, f"Тема «{new}» уже существует."
    src.rename(dst)
    meta = load_theme_meta(new)
    if meta:
        meta["name"] = new
        with open(dst / "theme.json", "w", encoding="utf-8") as f:
            json.dump(meta, f, ensure_ascii=False, indent=2)
    return True, f"Тема переименована в «{new}»."


def duplicate_theme(name: str) -> tuple:
    src = THEMES_DIR / name
    if not src.is_dir():
        return False, f"Тема «{name}» не найдена."
    new = name
    while (THEMES_DIR / new).exists():
        new += "-copy"
    shutil.copytree(src, THEMES_DIR / new)
    meta = load_theme_meta(new)
    if meta:
        meta["name"] = new
        meta["created_at"] = datetime.now().isoformat(timespec="seconds")
        with open(THEMES_DIR / new / "theme.json", "w", encoding="utf-8") as f:
            json.dump(meta, f, ensure_ascii=False, indent=2)
    return True, f"Создана копия «{new}»."


def export_theme(name: str, dest_path: str) -> tuple:
    src = THEMES_DIR / name
    if not src.is_dir():
        return False, f"Тема «{name}» не найдена."
    try:
        with tarfile.open(dest_path, "w:gz") as tar:
            tar.add(src, arcname=name)
        return True, f"Тема экспортирована в {dest_path}."
    except Exception as e:  # noqa: BLE001
        return False, f"Ошибка экспорта: {e}"


def import_theme(archive_path: str) -> tuple:
    try:
        with tarfile.open(archive_path, "r:gz") as tar:
            names = tar.getnames()
            root = names[0].split("/")[0] if names else ""
            if not root:
                return False, "Архив пуст."
            target = THEMES_DIR / sanitize_name(root)
            if target.exists():
                return False, f"Тема «{root}» уже существует."
            THEMES_DIR.mkdir(parents=True, exist_ok=True)
            tar.extractall(THEMES_DIR)
        return True, f"Тема «{root}» импортирована."
    except Exception as e:  # noqa: BLE001
        return False, f"Ошибка импорта: {e}"


# ─────────────────────────────────────────────────────────────────────────────
# GUI
# ─────────────────────────────────────────────────────────────────────────────

APP_CSS = """
/* ── Общие ─────────────────────────────────────────────── */
window {
    background: transparent;
}

/* ── Боковая панель со списком тем ────────────────────── */
.theme-sidebar {
    background: alpha(@window_bg_color, 0.35);
}

/* Строка темы в списке */
.theme-row {
    padding: 4px 6px;
    border-radius: 12px;
    transition: background 120ms ease;
}
.theme-row:hover {
    background: alpha(@accent_bg_color, 0.08);
}

.theme-thumb {
    border-radius: 10px;
    background: alpha(@window_fg_color, 0.06);
}

/* ── Детальный вид ────────────────────────────────────── */
.hero-preview {
    border-radius: 20px;
    box-shadow: 0 6px 24px alpha(black, 0.35);
}

.hero-preview.placeholder {
    background:
        linear-gradient(135deg,
            alpha(@accent_bg_color, 0.55),
            alpha(@purple_3, 0.45) 55%,
            alpha(@teal_3, 0.45));
}

.chip {
    background: alpha(@window_fg_color, 0.07);
    border-radius: 9999px;
    padding: 4px 12px;
}

/* ── Диалоги ──────────────────────────────────────────── */
.dialog-card {
    background: alpha(@window_bg_color, 0.85);
    border-radius: 16px;
    border: 1px solid alpha(@window_fg_color, 0.08);
}
"""


def load_css():
    provider = Gtk.CssProvider()
    provider.load_from_data(APP_CSS.encode("utf-8"))
    Gtk.StyleContext.add_provider_for_display(
        Gdk.Display.get_default(), provider,
        Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)


class ThemeApp(Adw.Application):
    def __init__(self):
        super().__init__(application_id=APP_ID,
                         flags=Gio.ApplicationFlags.DEFAULT_FLAGS)
        self.settings = load_settings()
        self.window = None
        self._loading = False
        self.current = None  # имя выбранной темы

    def do_activate(self):
        if self.window is None:
            self.window = MainWindow(self)
        self.window.present()


class MainWindow(Adw.ApplicationWindow):
    def __init__(self, app: ThemeApp):
        super().__init__(application=app)
        self.app = app
        self.set_title(APP_NAME)
        self.set_default_size(1040, 720)

        self.toast_overlay = Adw.ToastOverlay()
        self.set_content(self.toast_overlay)

        root = Adw.ToolbarView()
        self.toast_overlay.set_child(root)

        # Заголовок
        header = Adw.HeaderBar()

        title_widget = Adw.WindowTitle(title=APP_NAME)
        title_widget.set_subtitle("Темы для niri и Noctalia")
        header.set_title_widget(title_widget)

        save_btn = Gtk.Button(label="Сохранить тему")
        save_btn.set_icon_name("document-save-symbolic")
        save_btn.add_css_class("suggested-action")
        save_btn.connect("clicked", lambda *_: self.show_save_dialog())
        header.pack_end(save_btn)

        menu = Gio.Menu()
        menu.append("Импорт темы…", "app.import")
        menu.append("Настройки", "app.settings")
        menu.append("О программе", "app.about")
        menu_btn = Gtk.MenuButton(icon_name="open-menu")
        menu_btn.set_tooltip_text("Меню")
        menu_btn.set_menu_model(menu)
        header.pack_end(menu_btn)

        root.add_top_bar(header)

        # Разделитель: список тем слева, детали справа
        split = Adw.NavigationSplitView()
        split.set_min_sidebar_width(280)
        split.set_max_sidebar_width(340)
        split.set_collapsed(False)
        root.set_content(split)

        # Боковая панель
        sidebar = Adw.ToolbarView()
        sidebar.add_css_class("theme-sidebar")
        split.set_sidebar(Adw.NavigationPage.new(sidebar, "Темы"))

        self.listbox = Gtk.ListBox()
        self.listbox.set_selection_mode(Gtk.SelectionMode.SINGLE)
        self.listbox.add_css_class("navigation-sidebar")
        self.listbox.connect("row-selected", self.on_row_selected)
        self.listbox.set_vexpand(True)

        scrolled = Gtk.ScrolledWindow()
        scrolled.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        scrolled.set_child(self.listbox)
        sidebar.set_content(scrolled)

        # Правая часть
        self.detail_scrolled = Gtk.ScrolledWindow()
        self.detail_scrolled.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        split.set_content(Adw.NavigationPage.new(self.detail_scrolled, "Просмотр"))

        self._install_actions()
        self.refresh()

    # ── Действия ────────────────────────────────────────────────────────────
    def _install_actions(self):
        for name, cb in (
            ("import", self.on_import),
            ("settings", self.on_settings),
            ("about", self.on_about),
        ):
            action = Gio.SimpleAction.new(name, None)
            action.connect("activate", cb)
            self.app.add_action(action)

    # ── Обновление списка ────────────────────────────────────────────────────
    def refresh(self, select_name: str | None = None):
        self._loading = True
        self.app.settings = load_settings()
        themes = list_themes()

        # Убираем старые строки
        while True:
            row = self.listbox.get_row_at_index(0)
            if row is None:
                break
            self.listbox.remove(row)

        if not themes:
            self.listbox.set_visible(False)
            self._show_detail(None)
        else:
            self.listbox.set_visible(True)
            for name, meta in themes:
                self.listbox.append(self._make_row(name, meta))

        self._loading = False

        if select_name:
            for row in self._rows():
                if getattr(row, "theme_name", None) == select_name:
                    self.listbox.select_row(row)
                    break
        elif themes:
            self.listbox.select_row(self.listbox.get_row_at_index(0))

    def _rows(self):
        rows, i = [], 0
        while True:
            r = self.listbox.get_row_at_index(i)
            if r is None:
                return rows
            rows.append(r)
            i += 1

    def _make_row(self, name: str, meta: dict) -> Gtk.ListBoxRow:
        row = Gtk.ListBoxRow()
        row.theme_name = name
        row.set_activatable(True)
        box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
        box.set_margin_top(6)
        box.set_margin_bottom(6)
        box.set_margin_start(8)
        box.set_margin_end(8)

        # Миниатюра первого изображения обоев
        thumb = Gtk.Picture()
        thumb.set_content_fit(Gtk.ContentFit.COVER)
        thumb.set_size_request(44, 44)
        thumb.add_css_class("theme-thumb")
        img = self._first_wallpaper_path(name)
        if img:
            thumb.set_filename(str(img))
        box.append(thumb)

        info = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
        info.set_valign(Gtk.Align.CENTER)

        title = Gtk.Label(label=name, xalign=0)
        title.add_css_class("heading")
        title.set_ellipsize(Pango.EllipsizeMode.END)
        info.append(title)

        created = meta.get("created_at", "")
        try:
            created = datetime.fromisoformat(created).strftime("%d.%m.%Y %H:%M")
        except Exception:
            pass
        sub = Gtk.Label(label=created, xalign=0)
        sub.add_css_class("caption")
        sub.add_css_class("dim-label")
        info.append(sub)

        info.set_hexpand(True)
        box.append(info)
        row.set_child(box)
        return row

    def _first_wallpaper_path(self, name: str) -> Path | None:
        wall_dir = THEMES_DIR / name / "wallpapers"
        if wall_dir.is_dir():
            for f in sorted(wall_dir.iterdir()):
                if f.is_file() and f.suffix.lower() in IMAGE_EXTS:
                    return f
        return None

    def on_row_selected(self, listbox, row):
        if self._loading:
            return
        if row is None:
            self.current = None
            return
        name = getattr(row, "theme_name", None)
        self.current = name
        self._show_detail(name)

    # ── Детальный вид ────────────────────────────────────────────────────────
    def _show_detail(self, name: str | None):
        self.detail_scrolled.set_child(None)

        if name is None:
            box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
            box.set_valign(Gtk.Align.CENTER)
            box.set_halign(Gtk.Align.CENTER)
            icon = Gtk.Image.new_from_icon_name("folder-download-symbolic")
            icon.set_pixel_size(64)
            icon.set_opacity(0.4)
            box.append(icon)
            lbl = Gtk.Label(label="Выберите тему или сохраните текущую")
            lbl.add_css_class("dim-label")
            box.append(lbl)
            self.detail_scrolled.set_child(box)
            return

        meta = load_theme_meta(name)
        if meta is None:
            self.detail_scrolled.set_child(Gtk.Label(label="Нет данных о теме"))
            return

        comps = meta.get("components", {})
        wall_files = comps.get("wallpapers", {}).get("files", [])

        # Превью (первое изображение обоев)
        preview = self._make_preview(name)

        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=16)
        box.set_margin_top(24)
        box.set_margin_bottom(24)
        box.set_margin_start(24)
        box.set_margin_end(24)
        box.set_halign(Gtk.Align.FILL)
        box.set_valign(Gtk.Align.START)

        if preview is not None:
            preview.set_size_request(-1, 200)
            box.append(preview)

        title = Gtk.Label(label=name, xalign=0)
        title.add_css_class("title-1")
        box.append(title)

        desc = meta.get("description", "")
        if desc:
            d = Gtk.Label(label=desc, xalign=0, wrap=True)
            d.add_css_class("dim-label")
            box.append(d)

        # Сводка по компонентам
        group = Adw.PreferencesGroup(title="Состав темы")
        box.append(group)
        if "niri" in comps:
            group.add(self._info_row("Niri", comps["niri"]["source"],
                                     count_files(THEMES_DIR / name / "niri")))
        if "noctalia" in comps:
            group.add(self._info_row("Noctalia", comps["noctalia"]["source"],
                                     count_files(THEMES_DIR / name / "noctalia")))
        if wall_files:
            group.add(self._info_row("Обои", f"{len(wall_files)} файл(ов)",
                                     len(wall_files)))

        extra_items = comps.get("extra", {}).get("items", [])
        for it in extra_items:
            label = "Каталог" if it.get("kind") == "dir" else "Файл"
            group.add(self._info_row(label, it.get("source", ""), 0))

        # Кнопки действий
        actions = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)

        apply_btn = Gtk.Button(label="Применить")
        apply_btn.add_css_class("suggested-action")
        apply_btn.connect("clicked", lambda *_: self.confirm_apply(name))
        actions.append(apply_btn)

        dup_btn = Gtk.Button(label="Копия")
        dup_btn.connect("clicked", lambda *_: self.do_duplicate(name))
        actions.append(dup_btn)

        ren_btn = Gtk.Button(label="Переименовать")
        ren_btn.connect("clicked", lambda *_: self.show_rename_dialog(name))
        actions.append(ren_btn)

        exp_btn = Gtk.Button(label="Экспорт")
        exp_btn.connect("clicked", lambda *_: self.on_export(name))
        actions.append(exp_btn)

        del_btn = Gtk.Button(label="Удалить")
        del_btn.add_css_class("destructive-action")
        del_btn.connect("clicked", lambda *_: self.confirm_delete(name))
        actions.append(del_btn)

        actions.set_halign(Gtk.Align.START)
        box.append(actions)

        self.detail_scrolled.set_child(box)

    def _info_row(self, title: str, subtitle: str, count: int) -> Adw.ActionRow:
        row = Adw.ActionRow(title=title)
        row.set_subtitle(f"{subtitle} · {count} файл(ов)" if count else subtitle)
        return row

    def _make_preview(self, name: str) -> Gtk.Picture | None:
        wall_dir = THEMES_DIR / name / "wallpapers"
        if wall_dir.is_dir():
            for f in sorted(wall_dir.iterdir()):
                if f.is_file() and f.suffix.lower() in IMAGE_EXTS:
                    pic = Gtk.Picture()
                    pic.set_filename(str(f))
                    pic.set_content_fit(Gtk.ContentFit.COVER)
                    pic.add_css_class("card")
                    return pic
        return None

    # ── Диалоги и действия ───────────────────────────────────────────────────
    def show_save_dialog(self):
        dialog = Adw.Dialog.new()
        dialog.set_title("Сохранить тему")

        toolbar = Adw.ToolbarView()
        dialog.set_child(toolbar)
        header = Adw.HeaderBar()
        toolbar.add_top_bar(header)

        body = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        body.set_margin_top(18)
        body.set_margin_bottom(18)
        body.set_margin_start(18)
        body.set_margin_end(18)
        toolbar.set_content(body)

        name_entry = Gtk.Entry()
        name_entry.set_placeholder_text("Название темы")
        name_entry.add_css_class("title-3")
        body.append(self._labeled("Название", name_entry))

        desc_entry = Gtk.Entry()
        desc_entry.set_placeholder_text("Краткое описание (необязательно)")
        body.append(self._labeled("Описание", desc_entry))

        btns = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        btns.set_halign(Gtk.Align.END)
        cancel = Gtk.Button(label="Отмена")
        cancel.connect("clicked", lambda *_: dialog.close())
        ok = Gtk.Button(label="Сохранить")
        ok.add_css_class("suggested-action")

        def on_ok(*_):
            name = name_entry.get_text().strip()
            if not name:
                self.toast("Введите название темы")
                return
            ok_, msg = capture_theme(name, desc_entry.get_text(), self.app.settings)
            self.toast(msg)
            dialog.close()
            if ok_:
                self.refresh(select_name=sanitize_name(name))

        ok.connect("clicked", on_ok)
        btns.append(cancel)
        btns.append(ok)
        body.append(btns)

        dialog.present(self)

    def show_rename_dialog(self, name: str):
        dialog = Adw.Dialog.new()
        dialog.set_title("Переименовать тему")

        toolbar = Adw.ToolbarView()
        dialog.set_child(toolbar)
        header = Adw.HeaderBar()
        toolbar.add_top_bar(header)

        body = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        body.set_margin_top(18)
        body.set_margin_bottom(18)
        body.set_margin_start(18)
        body.set_margin_end(18)
        toolbar.set_content(body)

        entry = Gtk.Entry()
        entry.set_text(name)
        body.append(self._labeled("Новое название", entry))

        btns = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        btns.set_halign(Gtk.Align.END)
        cancel = Gtk.Button(label="Отмена")
        cancel.connect("clicked", lambda *_: dialog.close())
        ok = Gtk.Button(label="Переименовать")
        ok.add_css_class("suggested-action")

        def on_ok(*_):
            new = entry.get_text().strip()
            if not new or new == name:
                dialog.close()
                return
            ok_, msg = rename_theme(name, new)
            self.toast(msg)
            dialog.close()
            if ok_:
                self.refresh(select_name=sanitize_name(new))

        ok.connect("clicked", on_ok)
        btns.append(cancel)
        btns.append(ok)
        body.append(btns)

        dialog.present(self)

    def _labeled(self, text: str, widget: Gtk.Widget) -> Gtk.Box:
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        lbl = Gtk.Label(label=text, xalign=0)
        lbl.add_css_class("heading")
        box.append(lbl)
        box.append(widget)
        return box

    def confirm_apply(self, name: str):
        d = Adw.AlertDialog.new(
            "Применить тему?",
            f"Текущие настройки niri и Noctalia будут заменены темой «{name}». "
            "Перед заменой создаётся резервная копия.")
        d.add_response("cancel", "Отмена")
        d.add_response("apply", "Применить")
        d.set_response_appearance("apply", Adw.ResponseAppearance.SUGGESTED)
        d.set_default_response("cancel")
        d.set_close_response("cancel")
        d.choose(self, None, lambda _d, res, n=name: self._apply_finish(_d, res, n))

    def _apply_finish(self, dialog, result, name):
        if dialog.choose_finish(result) != "apply":
            return
        ok, msg = apply_theme(name, self.app.settings)
        self.toast(msg)

    def confirm_delete(self, name: str):
        d = Adw.AlertDialog.new(
            "Удалить тему?",
            f"Тема «{name}» будет удалена безвозвратно.")
        d.add_response("cancel", "Отмена")
        d.add_response("delete", "Удалить")
        d.set_response_appearance("delete", Adw.ResponseAppearance.DESTRUCTIVE)
        d.set_default_response("cancel")
        d.set_close_response("cancel")
        d.choose(self, None, lambda _d, res, n=name: self._delete_finish(_d, res, n))

    def _delete_finish(self, dialog, result, name):
        if dialog.choose_finish(result) != "delete":
            return
        ok, msg = delete_theme(name)
        self.toast(msg)
        if ok:
            self.refresh()

    def do_duplicate(self, name: str):
        ok, msg = duplicate_theme(name)
        self.toast(msg)
        if ok:
            self.refresh()

    def on_export(self, name: str):
        fd = Gtk.FileDialog.new()
        fd.set_title("Экспорт темы")
        fd.set_initial_name(f"{name}.nnt.tar.gz")
        fd.save(self, None, lambda _d, res, n=name: self._export_finish(_d, res, n))

    def _export_finish(self, dialog, result, name):
        try:
            f = dialog.save_finish(result)
        except GLib.Error:
            return
        ok, msg = export_theme(name, f.get_path())
        self.toast(msg)

    def on_import(self, action, param):
        fd = Gtk.FileDialog.new()
        fd.set_title("Импорт темы")
        fd.open(self, None, self._import_finish)

    def _import_finish(self, dialog, result):
        try:
            f = dialog.open_finish(result)
        except GLib.Error:
            return
        ok, msg = import_theme(f.get_path())
        self.toast(msg)
        if ok:
            self.refresh()

    def on_settings(self, action, param):
        SettingsDialog(self).present(self)

    def on_about(self, action, param):
        about = Adw.AboutDialog.new()
        about.set_application_name(APP_NAME)
        about.set_version(APP_VERSION)
        about.set_comments("Сохраняйте и переключайте темы для niri и Noctalia.")
        about.set_developer_name("bat0n")
        about.set_license_type(Gtk.License.GPL_3_0)
        about.present(self)

    def toast(self, text: str):
        self.toast_overlay.add_toast(Adw.Toast.new(text))


class SettingsDialog(Adw.Dialog):
    def __init__(self, window: MainWindow):
        super().__init__()
        self.window = window
        self.app = window.app
        self.set_title("Настройки")
        self.set_content_width(720)
        self.set_content_height(760)

        toolbar = Adw.ToolbarView()
        self.set_child(toolbar)
        header = Adw.HeaderBar()
        toolbar.add_top_bar(header)

        scrolled = Gtk.ScrolledWindow()
        scrolled.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        toolbar.set_content(scrolled)

        body = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        body.set_margin_top(18)
        body.set_margin_bottom(18)
        body.set_margin_start(18)
        body.set_margin_end(18)
        scrolled.set_child(body)

        s = self.app.settings

        self.niri_entry = Gtk.Entry()
        self.niri_entry.set_text(s.get("niri_dir", ""))
        body.append(window._labeled("Каталог конфигурации niri", self.niri_entry))

        self.noct_entry = Gtk.Entry()
        self.noct_entry.set_text(s.get("noctalia_dir", ""))
        body.append(window._labeled("Каталог конфигурации Noctalia", self.noct_entry))

        self.auto_check = Gtk.CheckButton(label="Авто-поиск обоев из настроек Noctalia")
        self.auto_check.set_active(bool(s.get("auto_wallpaper", True)))
        body.append(self.auto_check)

        wl_label = Gtk.Label(
            label="Папки/файлы обоев (по одному пути на строку):", xalign=0)
        wl_label.add_css_class("heading")
        body.append(wl_label)

        self.wl_view = Gtk.TextView()
        self.wl_view.set_wrap_mode(Gtk.WrapMode.NONE)
        self.wl_view.set_monospace(True)
        wl_buf = self.wl_view.get_buffer()
        wl_buf.set_text("\n".join(s.get("wallpaper_dirs", [])))
        wl_scroll = Gtk.ScrolledWindow()
        wl_scroll.set_min_content_height(110)
        wl_scroll.set_child(self.wl_view)
        body.append(wl_scroll)

        # ── Дополнительные конфиги ─────────────────────────────────────────
        ex_label = Gtk.Label(
            label="Конфиги приложений, входящие в тему", xalign=0)
        ex_label.add_css_class("title-4")
        body.append(ex_label)

        hint = Gtk.Label(
            label="Отмечайте найденные конфиги или добавляйте свои пути. "
                  "Показываются только те, где настраивается внешний вид.",
            xalign=0, wrap=True)
        hint.add_css_class("dim-label")
        body.append(hint)

        self.checks = {}          # path -> Gtk.CheckButton
        self.custom_paths = []    # пользовательские пути
        extra = set(s.get("extra_configs", []))
        preset_paths = {pp for _, pp in PRESET_CONFIGS}

        # 1) Автообнаруженные визуальные конфиги (кроме тех, что уже в пресетах)
        discovered = discover_visual_configs()
        discovered = [(l, p) for (l, p) in discovered if p not in preset_paths]

        found_label = Gtk.Label(label="Найдено в ~/.config", xalign=0)
        found_label.add_css_class("heading")
        body.append(found_label)

        if discovered:
            found_list = self._make_listbox()
            for label, path in discovered:
                found_list.append(self._make_check_row(label, path, path in extra))
            body.append(found_list)
        else:
            none_lbl = Gtk.Label(label="Ничего визуального не найдено", xalign=0)
            none_lbl.add_css_class("dim-label")
            body.append(none_lbl)

        # 2) Известные приложения, которые реально установлены
        existing_presets = [(l, p) for (l, p) in PRESET_CONFIGS
                            if Path(expand(p)).exists()]
        if existing_presets:
            known_label = Gtk.Label(label="Известные приложения", xalign=0)
            known_label.add_css_class("heading")
            body.append(known_label)
            known_list = self._make_listbox()
            for label, path in existing_presets:
                known_list.append(self._make_check_row(label, path, path in extra))
            body.append(known_list)

        # 3) Свои пути
        custom_label = Gtk.Label(label="Свои пути", xalign=0)
        custom_label.add_css_class("heading")
        body.append(custom_label)

        self.custom_list = self._make_listbox()
        body.append(self.custom_list)

        add_btn = Gtk.Button(label="Добавить путь…")
        add_btn.add_css_class("flat")
        add_btn.connect("clicked", self.on_add_custom)
        add_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL)
        add_row.set_halign(Gtk.Align.START)
        add_row.set_margin_top(4)
        add_row.append(add_btn)
        body.append(add_row)

        for p in s.get("extra_configs", []):
            if p not in preset_paths and p not in {pp for _, pp in discovered}:
                self.custom_paths.append(p)
                self.custom_list.append(self._make_custom_row(p))

        btns = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        btns.set_halign(Gtk.Align.END)
        btns.set_margin_top(12)
        cancel = Gtk.Button(label="Отмена")
        cancel.connect("clicked", lambda *_: self.close())
        save = Gtk.Button(label="Сохранить")
        save.add_css_class("suggested-action")
        save.connect("clicked", self.on_save)
        btns.append(cancel)
        btns.append(save)
        body.append(btns)

    # ── Строки списка конфигов ─────────────────────────────────────────────
    def _make_listbox(self) -> Gtk.ListBox:
        lb = Gtk.ListBox()
        lb.set_selection_mode(Gtk.SelectionMode.NONE)
        lb.add_css_class("boxed-list")
        return lb

    def _make_check_row(self, label: str, path: str, checked: bool):
        row = Gtk.ListBoxRow()
        box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        box.set_margin_top(8)
        box.set_margin_bottom(8)
        box.set_margin_start(12)
        box.set_margin_end(12)

        check = Gtk.CheckButton()
        check.set_active(checked)
        self.checks[path] = check

        info = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0)
        name_lbl = Gtk.Label(label=label, xalign=0)
        name_lbl.add_css_class("heading")
        info.append(name_lbl)
        path_lbl = Gtk.Label(label=path, xalign=0)
        path_lbl.add_css_class("caption")
        path_lbl.add_css_class("dim-label")
        path_lbl.set_ellipsize(Pango.EllipsizeMode.END)
        info.append(path_lbl)

        info.set_hexpand(True)
        box.append(check)
        box.append(info)
        row.set_child(box)
        return row

    def _make_custom_row(self, path: str):
        row = Gtk.ListBoxRow()
        box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        box.set_margin_top(8)
        box.set_margin_bottom(8)
        box.set_margin_start(12)
        box.set_margin_end(12)

        check = Gtk.CheckButton()
        check.set_active(True)

        info = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0)
        name_lbl = Gtk.Label(label=Path(path).name or path, xalign=0)
        name_lbl.add_css_class("heading")
        info.append(name_lbl)
        path_lbl = Gtk.Label(label=path, xalign=0)
        path_lbl.add_css_class("caption")
        path_lbl.add_css_class("dim-label")
        path_lbl.set_ellipsize(Pango.EllipsizeMode.END)
        info.append(path_lbl)

        info.set_hexpand(True)

        remove_btn = Gtk.Button.new_from_icon_name("edit-delete-symbolic")
        remove_btn.set_tooltip_text("Удалить из списка")
        remove_btn.add_css_class("flat")
        remove_btn.connect("clicked", lambda *_: self._remove_custom_row(row, path))

        box.append(check)
        box.append(info)
        box.append(remove_btn)
        row.set_child(box)
        return row

    def _remove_custom_row(self, row, path):
        self.custom_list.remove(row)
        if path in self.custom_paths:
            self.custom_paths.remove(path)

    def on_add_custom(self, *_):
        dialog = Gtk.FileDialog.new()
        dialog.set_title("Выберите файл или папку конфигурации")
        dialog.open(self, None, self._on_custom_selected)

    def _on_custom_selected(self, dialog, result):
        try:
            f = dialog.open_finish(result)
        except GLib.Error:
            return
        path = f.get_path()
        if not path:
            return
        cfg = Path(expand("~/.config")).resolve()
        p = Path(path).resolve()
        # Позволяем только пути внутри ~/.config, чтобы темы не раздувались.
        try:
            p.relative_to(cfg)
        except ValueError:
            self.window.toast("Можно выбрать только внутри ~/.config")
            return
        rel = "~/.config/" + str(p.relative_to(cfg))
        if rel in self.custom_paths or rel in {pp for _, pp in PRESET_CONFIGS}:
            self.window.toast("Этот путь уже добавлен")
            return
        self.custom_paths.append(rel)
        self.custom_list.append(self._make_custom_row(rel))
        self.window.toast("Путь добавлен")

    def on_save(self, *_):
        buf = self.wl_view.get_buffer()
        text = buf.get_text(buf.get_start_iter(), buf.get_end_iter(), False)
        dirs = [ln.strip() for ln in text.splitlines() if ln.strip()]

        extras = []
        for path, check in self.checks.items():
            if check.get_active():
                extras.append(path)
        extras.extend(self.custom_paths)

        self.app.settings["niri_dir"] = self.niri_entry.get_text().strip()
        self.app.settings["noctalia_dir"] = self.noct_entry.get_text().strip()
        self.app.settings["auto_wallpaper"] = self.auto_check.get_active()
        self.app.settings["wallpaper_dirs"] = dirs
        self.app.settings["extra_configs"] = extras
        save_settings(self.app.settings)
        self.window.toast("Настройки сохранены")
        self.close()


def main():
    Adw.init()
    load_css()
    app = ThemeApp()
    return app.run(sys.argv)


if __name__ == "__main__":
    sys.exit(main())
