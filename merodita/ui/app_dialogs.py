"""无边框应用对话框和统一的消息框。"""

from __future__ import annotations

import ctypes
import sys
from ctypes import wintypes

from PySide6.QtCore import QEvent, Qt
from PySide6.QtGui import QCursor
from PySide6.QtWidgets import (
    QAbstractButton,
    QApplication,
    QDialog,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox as QtMessageBox,
    QPushButton,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

WM_NCHITTEST = 0x0084
HTCLIENT = 1
HTCAPTION = 2
HTLEFT = 10
HTRIGHT = 11
HTTOP = 12
HTTOPLEFT = 13
HTTOPRIGHT = 14
HTBOTTOM = 15
HTBOTTOMLEFT = 16
HTBOTTOMRIGHT = 17


class WindowBar(QWidget):
    def __init__(
        self,
        dialog: QDialog,
        title: str,
        subtitle: str = "",
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent or dialog)
        self.dialog = dialog
        self.setObjectName("DialogWindowBar")
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(8)

        text_box = QVBoxLayout()
        text_box.setContentsMargins(0, 0, 0, 0)
        text_box.setSpacing(2)
        self.title_label = QLabel(title)
        self.title_label.setObjectName("DialogTitle")
        text_box.addWidget(self.title_label)
        if subtitle:
            subtitle_label = QLabel(subtitle)
            subtitle_label.setObjectName("DialogMuted")
            text_box.addWidget(subtitle_label)
        layout.addLayout(text_box)
        layout.addStretch(1)

        self.min_button = QPushButton("—")
        self.min_button.setObjectName("WindowMinButton")
        self.min_button.setToolTip("最小化")
        self.min_button.setCursor(Qt.PointingHandCursor)
        self.min_button.setFocusPolicy(Qt.NoFocus)
        self.min_button.clicked.connect(dialog.showMinimized)
        layout.addWidget(self.min_button)

        self.max_button = QPushButton("□")
        self.max_button.setObjectName("WindowMaxButton")
        self.max_button.setToolTip("最大化")
        self.max_button.setCursor(Qt.PointingHandCursor)
        self.max_button.setFocusPolicy(Qt.NoFocus)
        self.max_button.clicked.connect(self._toggle_maximize)
        layout.addWidget(self.max_button)

        self.close_button = QPushButton("✕")
        self.close_button.setObjectName("WindowCloseButton")
        self.close_button.setToolTip("关闭")
        self.close_button.setCursor(Qt.PointingHandCursor)
        self.close_button.setFocusPolicy(Qt.NoFocus)
        self.close_button.clicked.connect(dialog.reject)
        layout.addWidget(self.close_button)

    def _toggle_maximize(self) -> None:
        if self.dialog.isMaximized():
            self.dialog.showNormal()
        else:
            self.dialog.showMaximized()
        self.update_max_button()

    def update_max_button(self) -> None:
        if self.dialog.isMaximized():
            self.max_button.setText("❐")
            self.max_button.setToolTip("还原")
        else:
            self.max_button.setText("□")
            self.max_button.setToolTip("最大化")

    def embed_as_page(self, back_text: str = "返回主界面") -> None:
        """Turn a dialog window bar into an in-window page header."""

        self.min_button.hide()
        self.max_button.hide()
        self.close_button.setText(back_text)
        self.close_button.setToolTip("返回主界面")
        self.close_button.setAccessibleName(back_text)
        self.close_button.setObjectName("GhostButton")
        self.close_button.setMinimumWidth(0)
        self.close_button.setMaximumWidth(16777215)
        self.close_button.setAutoDefault(False)
        style = self.close_button.style()
        if style is not None:
            style.unpolish(self.close_button)
            style.polish(self.close_button)
        self.close_button.update()


class FramelessDialog(QDialog):
    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowFlag(Qt.FramelessWindowHint, True)
        self._window_bar: WindowBar | None = None

    def attach_window_bar(self, bar: WindowBar) -> None:
        self._window_bar = bar

    def embed_as_page(self, back_text: str = "返回主界面") -> None:
        """Prepare this dialog to live inside the main content stack."""

        self.setModal(False)
        self.setMinimumSize(0, 0)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        if self._window_bar is not None:
            self._window_bar.embed_as_page(back_text)

    def changeEvent(self, event) -> None:
        if event.type() == QEvent.WindowStateChange and self._window_bar is not None:
            self._window_bar.update_max_button()
        super().changeEvent(event)

    def nativeEvent(self, eventType, message):
        if sys.platform == "win32":
            try:
                msg = wintypes.MSG.from_address(int(message))
            except Exception:
                return super().nativeEvent(eventType, message)
            if msg.message == WM_NCHITTEST:
                return True, self._window_hit_test()
        return super().nativeEvent(eventType, message)

    def _window_hit_test(self) -> int:
        global_pos = QCursor.pos()
        local = self.mapFromGlobal(global_pos)
        if not self.isMaximized():
            margin = 6
            left = local.x() < margin
            right = local.x() >= self.width() - margin
            top = local.y() < margin
            bottom = local.y() >= self.height() - margin
            if left or right or top or bottom:
                if left and top:
                    return HTTOPLEFT
                if right and top:
                    return HTTOPRIGHT
                if left and bottom:
                    return HTBOTTOMLEFT
                if right and bottom:
                    return HTBOTTOMRIGHT
                if left:
                    return HTLEFT
                if right:
                    return HTRIGHT
                if top:
                    return HTTOP
                return HTBOTTOM
        widget = QApplication.widgetAt(global_pos)
        if self._window_bar is not None and widget is not None:
            if widget is self._window_bar or self._window_bar.isAncestorOf(widget):
                if isinstance(widget, QAbstractButton):
                    return HTCLIENT
                return HTCAPTION
        return HTCLIENT


class MessageDialog(FramelessDialog):
    def __init__(
        self,
        parent: QWidget | None,
        title: str,
        text: str,
        kind: str,
        buttons,
        default_button,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle(title)
        self.setModal(True)
        self.setMinimumWidth(460)
        self.result_button = default_button

        root = QVBoxLayout(self)
        root.setContentsMargins(24, 18, 24, 20)
        root.setSpacing(14)
        self.window_bar = WindowBar(self, title)
        self.attach_window_bar(self.window_bar)
        root.addWidget(self.window_bar)

        body = QHBoxLayout()
        body.setSpacing(14)
        icon_text = {"warning": "!", "question": "?", "information": "i"}.get(kind, "i")
        icon = QLabel(icon_text)
        icon.setObjectName("MessageIcon")
        icon.setAlignment(Qt.AlignTop | Qt.AlignHCenter)
        icon.setFixedWidth(32)
        body.addWidget(icon)
        label = QLabel(text)
        label.setObjectName("DialogMessage")
        label.setWordWrap(True)
        label.setTextInteractionFlags(Qt.TextSelectableByMouse)
        body.addWidget(label, 1)
        root.addLayout(body)

        button_row = QHBoxLayout()
        button_row.addStretch(1)
        button_defs = [
            (QtMessageBox.Yes, "是"),
            (QtMessageBox.No, "否"),
            (QtMessageBox.Ok, "确定"),
            (QtMessageBox.Cancel, "取消"),
        ]
        mask = int(buttons)
        for code, text_label in button_defs:
            if not (mask & int(code)):
                continue
            button = QPushButton(text_label)
            button.setObjectName(
                "AccentButton" if int(code) == int(default_button) else "GhostButton"
            )
            button.setCursor(Qt.PointingHandCursor)
            button.clicked.connect(
                lambda _checked=False, result=code: self._finish(result)
            )
            button_row.addWidget(button)
        root.addLayout(button_row)

    def _finish(self, result) -> None:
        self.result_button = result
        self.accept()


class AppMessageBox:
    Yes = QtMessageBox.Yes
    No = QtMessageBox.No
    Ok = QtMessageBox.Ok
    Cancel = QtMessageBox.Cancel

    @staticmethod
    def warning(parent, title: str, text: str, *args, **kwargs):
        dialog = MessageDialog(
            parent, title, text, "warning", QtMessageBox.Ok, QtMessageBox.Ok
        )
        dialog.exec()
        return QtMessageBox.Ok

    @staticmethod
    def information(parent, title: str, text: str, *args, **kwargs):
        dialog = MessageDialog(
            parent, title, text, "information", QtMessageBox.Ok, QtMessageBox.Ok
        )
        dialog.exec()
        return QtMessageBox.Ok

    @staticmethod
    def question(
        parent,
        title: str,
        text: str,
        buttons=QtMessageBox.Yes | QtMessageBox.No,
        defaultButton=QtMessageBox.No,
    ):
        dialog = MessageDialog(parent, title, text, "question", buttons, defaultButton)
        dialog.exec()
        return dialog.result_button


class TextInputDialog(FramelessDialog):
    def __init__(
        self,
        parent: QWidget | None,
        title: str,
        label: str,
        initial: str = "",
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle(title)
        self.setModal(True)
        self.setMinimumWidth(430)

        root = QVBoxLayout(self)
        root.setContentsMargins(24, 18, 24, 20)
        root.setSpacing(14)
        self.window_bar = WindowBar(self, title)
        self.attach_window_bar(self.window_bar)
        root.addWidget(self.window_bar)

        prompt = QLabel(label)
        prompt.setObjectName("DialogMessage")
        root.addWidget(prompt)
        self.edit = QLineEdit(initial)
        self.edit.selectAll()
        root.addWidget(self.edit)

        buttons = QHBoxLayout()
        buttons.addStretch(1)
        cancel = QPushButton("取消")
        cancel.setObjectName("GhostButton")
        cancel.clicked.connect(self.reject)
        confirm = QPushButton("确定")
        confirm.setObjectName("AccentButton")
        confirm.clicked.connect(self.accept)
        buttons.addWidget(cancel)
        buttons.addWidget(confirm)
        root.addLayout(buttons)

    def value(self) -> str:
        return self.edit.text().strip()


def ask_text(
    parent,
    title: str,
    label: str,
    initial: str = "",
) -> tuple[str, bool]:
    dialog = TextInputDialog(parent, title, label, initial)
    accepted = dialog.exec() == QDialog.Accepted
    return dialog.value(), accepted
