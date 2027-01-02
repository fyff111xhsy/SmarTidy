"""SmarTidy 桌面应用唯一入口。

文件作用：
- 读取环境变量与运行配置（`AppConfig.from_env()`）。
- 初始化本地 SQLite 历史数据库（`HistoryDB`）。
- 启用 Qt 6 High-DPI 缩放并启动 PySide6 主窗口事件循环。
"""

from __future__ import annotations

import sys

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication

from core.config import AppConfig
from core.db import HistoryDB
from ui.components.widgets import ui_font
from ui.main_window import MainWindow


def main() -> None:
    QApplication.setHighDpiScaleFactorRoundingPolicy(
        Qt.HighDpiScaleFactorRoundingPolicy.PassThrough
    )
    qt_app = QApplication(sys.argv)
    qt_app.setStyle("Fusion")
    qt_app.setApplicationName("SmarTidy")
    qt_app.setFont(ui_font(9.5))

    config = AppConfig.from_env()
    db = HistoryDB(config.db_path)
    window = MainWindow(config=config, db=db)
    window.show()
    sys.exit(qt_app.exec())


if __name__ == "__main__":
    main()
