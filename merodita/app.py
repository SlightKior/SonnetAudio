"""应用入口。"""

from __future__ import annotations

import ctypes
import logging
import shutil
import sqlite3
import sys
import threading
from datetime import date
from typing import TYPE_CHECKING

from PySide6.QtGui import QIcon
from PySide6.QtWidgets import QApplication, QMessageBox

from . import APP_NAME, APP_USER_MODEL_ID
from .single_instance import LaunchGate
from .paths import AppPaths, migrate_legacy_data, package_asset

if TYPE_CHECKING:
    from .db import Repository


def _set_windows_app_user_model_id() -> None:
    """让任务栏按应用自身图标显示，而不是并入 pythonw 的图标。"""
    if sys.platform != "win32":
        return
    try:
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(
            APP_USER_MODEL_ID
        )
    except Exception:
        pass


def _setup_logging(paths: AppPaths) -> None:
    log_file = paths.log_dir / "merodita.log"
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
        handlers=[
            logging.FileHandler(log_file, encoding="utf-8"),
            logging.StreamHandler(sys.stderr),
        ],
    )


def _backup_database(paths: AppPaths, repository: Repository) -> None:
    """每天保留一份一致的数据库备份，更新或误删时可以恢复。"""
    stamp = date.today().isoformat()
    backup_path = paths.backups_dir / f"merodita-{stamp}.db"
    if backup_path.exists():
        return
    target = sqlite3.connect(str(backup_path))
    try:
        repository.connection.backup(target)
    finally:
        target.close()
    if paths.settings_path.exists():
        shutil.copy2(paths.settings_path, paths.backups_dir / f"settings-{stamp}.ini")
    backups = sorted(paths.backups_dir.glob("merodita-*.db"), reverse=True)
    for old in backups[14:]:
        old.unlink(missing_ok=True)


def main(argv: list[str] | None = None) -> int:
    gate = LaunchGate()
    try:
        if not gate.primary:
            return 0
        return _run(argv, gate)
    finally:
        gate.close()


def _run(argv, gate: LaunchGate) -> int:
    from .db import Repository
    from .library import LibraryService
    from .rendering import RenderEngine
    from .ui.input_guard import install_wheel_guard, load_wheel_setting
    from .ui.main_window import MainWindow
    from .ui.theme import apply_ui_theme, load_ui_font, load_ui_style, load_ui_theme

    argv = list(sys.argv if argv is None else argv)
    _set_windows_app_user_model_id()
    app = QApplication(argv)
    app.setOrganizationName("Merodita")
    app.setApplicationName("Merodita")
    app.setApplicationDisplayName(APP_NAME)
    app.setStyle("Fusion")

    try:
        paths = AppPaths()
        paths.ensure()
    except Exception as exc:
        QMessageBox.critical(
            None,
            APP_NAME,
            "无法创建本地数据目录。\n\n"
            "请检查数据目录的写入权限，或者设置环境变量 MERODITA_HOME 指向一个可写目录。\n\n"
            f"{exc}",
        )
        return 1

    _setup_logging(paths)
    legacy_root = migrate_legacy_data(paths)
    if legacy_root is not None:
        logging.info("已迁移旧数据目录：%s -> %s", legacy_root, paths.root)

    font_family, font_size = load_ui_font(paths.settings_path)
    theme = load_ui_theme(paths.settings_path)
    # Persist a fresh install's selection before other UI preferences are saved.
    if not paths.settings_path.exists() and not paths.db_path.exists():
        from PySide6.QtCore import QSettings

        settings = QSettings(str(paths.settings_path), QSettings.IniFormat)
        settings.setValue("ui/theme", theme)
        settings.sync()
    apply_ui_theme(app, font_family, font_size, theme, load_ui_style(paths.settings_path))
    guard = install_wheel_guard(app)
    guard.set_enabled(load_wheel_setting(paths.settings_path))

    icon_path = package_asset("icon.ico")
    if not icon_path.exists():
        icon_path = package_asset("icon.png")
    if icon_path.exists():
        app.setWindowIcon(QIcon(str(icon_path)))

    # scipy.signal 在第一次使用时导入约需一秒。提前在线程里加载，
    # 让第一次切歌不再额外承担这段冷启动成本。
    threading.Thread(
        target=RenderEngine.warm_up_dependencies,
        name="merodita-dsp-warmup",
        daemon=True,
    ).start()

    repository: Repository | None = None
    try:
        repository = Repository(paths.db_path)
        _backup_database(paths, repository)
        library = LibraryService(repository, paths)
        window = MainWindow(paths, repository, library)
        window.setWindowIcon(app.windowIcon())
        window.show()
        gate.listen(window._restore_from_tray)
        logging.info("Merodita 已启动，数据目录：%s", paths.root)
        return app.exec()
    except Exception as exc:
        logging.exception("应用启动失败")
        QMessageBox.critical(
            None,
            APP_NAME,
            f"应用启动失败。\n\n{exc}\n\n日志文件位于：{paths.log_dir / 'merodita.log'}",
        )
        return 1
    finally:
        if repository is not None:
            repository.close()


if __name__ == "__main__":
    raise SystemExit(main())
