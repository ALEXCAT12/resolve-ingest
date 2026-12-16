#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-only
# -*- coding: utf-8 -*-
"""
resolve-ingest-gui — interfaz gráfica opcional para resolve-ingest.

Requiere PyQt6 (en Arch/CachyOS: `sudo pacman -S python-pyqt6`).
Comparte configuración, estado, servicio systemd y log con el CLI
`resolve-ingest.py`, así que puedes usar ambos indistintamente.
"""

from __future__ import annotations

import argparse
import dataclasses
import importlib.machinery
import importlib.util
import json
import os
import re
import shutil
import sys
import time
from datetime import datetime
from pathlib import Path
from typing import Any

from PyQt6.QtCore import QProcess, Qt, QTimer, QUrl, pyqtSignal
from PyQt6.QtGui import (
    QAction,
    QCloseEvent,
    QDesktopServices,
    QDragEnterEvent,
    QDropEvent,
    QFontDatabase,
    QIcon,
    QKeySequence,
    QTextCursor,
)
from PyQt6.QtWidgets import (
    QApplication,
    QButtonGroup,
    QCheckBox,
    QComboBox,
    QDialog,
    QFileDialog,
    QFormLayout,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMainWindow,
    QMessageBox,
    QPlainTextEdit,
    QProgressBar,
    QPushButton,
    QSizePolicy,
    QSpinBox,
    QStyle,
    QVBoxLayout,
    QWidget,
)

APP_TITLE = "Resolve Ingest"

PROFILE_CHOICES = [
    ("auto", "Automático", "Recomendado · elige según la resolución"),
    ("prores_proxy", "ProRes 422 Proxy", "Muy ligero · ideal para borradores"),
    ("dnxhr_lb", "DNxHR LB", "Muy ligero · para no llenar el disco"),
    ("prores_lt", "ProRes 422 LT", "Ligero · buena calidad"),
    ("prores_422", "ProRes 422", "Equilibrado · estándar Apple"),
    ("dnxhr_sq", "DNxHR SQ", "Equilibrado · estándar DNxHR"),
    ("prores_422_hq", "ProRes 422 HQ", "Alta calidad · pesa más"),
    ("dnxhr_hq", "DNxHR HQ", "Alta calidad · pesa bastante"),
    ("dnxhr_hqx", "DNxHR HQX", "10 bits 4:2:2 · HDR / Log"),
    ("dnxhr_444", "DNxHR 444", "10 bits 4:4:4 · máxima calidad"),
]

AUTO_IMPORT_CHOICES = [
    ("auto", "Automático (solo con Resolve Studio)"),
    ("true", "Siempre (forzar)"),
    ("false", "Nunca"),
]

EDITION_CHOICES = [
    ("auto", "Automático (detectar)"),
    ("free", "Free"),
    ("studio", "Studio"),
]

STYLE = """
QFrame#card {
    background: rgba(128, 128, 128, 9%);
    border: 1px solid rgba(128, 128, 128, 28%);
    border-radius: 10px;
}
QFrame#banner {
    background: rgba(191, 135, 0, 18%);
    border: 1px solid rgba(191, 135, 0, 55%);
    border-radius: 10px;
}
QFrame#drop {
    background: rgba(128, 128, 128, 6%);
    border: 2px dashed rgba(128, 128, 128, 45%);
    border-radius: 12px;
}
QFrame#drop[drag="true"] {
    background: rgba(46, 160, 67, 14%);
    border-color: #2da44e;
}
QLabel#title { font-size: 22px; font-weight: 700; }
QLabel#subtitle { color: rgba(128, 128, 128, 95%); }
QLabel#num { font-size: 22px; font-weight: 700; }
QLabel#section { font-weight: 700; }
QLabel#caption { color: rgba(128, 128, 128, 95%); }
QLabel#path { color: rgba(128, 128, 128, 95%); }
QLabel#hint { color: rgba(128, 128, 128, 95%); }
QLabel#pillOn {
    background: #2da44e; color: white; border-radius: 10px;
    padding: 4px 12px; font-weight: 600;
}
QLabel#pillOff {
    background: rgba(128, 128, 128, 40%); border-radius: 10px;
    padding: 4px 12px; font-weight: 600;
}
QLabel#pillWarn {
    background: #bf8700; color: white; border-radius: 10px;
    padding: 4px 12px; font-weight: 600;
}
QPushButton#primary { font-weight: 700; padding: 7px 16px; }
QPushButton#formatBtn {
    text-align: left;
    padding: 7px 12px;
    border: 2px solid rgba(128, 128, 128, 35%);
    border-radius: 9px;
    background: rgba(128, 128, 128, 7%);
}
QPushButton#formatBtn:hover {
    border-color: rgba(128, 128, 128, 80%);
}
QPushButton#formatBtn:checked {
    border-color: #2da44e;
    background: rgba(46, 160, 67, 22%);
    font-weight: 700;
}
"""


# ---------------------------------------------------------------------------
# Carga del núcleo (resolve-ingest.py o resolve-ingest instalado)
# ---------------------------------------------------------------------------


def locate_core() -> Path:
    here = Path(__file__).resolve().parent
    candidates: list[Path] = []
    env = os.environ.get("RESOLVE_INGEST_CORE")
    if env:
        candidates.append(Path(env).expanduser())
    candidates += [
        here / "resolve-ingest.py",
        here / "resolve-ingest",
        Path.home() / ".local" / "bin" / "resolve-ingest",
    ]
    for cand in candidates:
        if cand.is_file():
            return cand
    raise SystemExit(
        "No encuentro el núcleo de resolve-ingest (resolve-ingest.py).\n"
        "Deja resolve-ingest-gui.py junto a resolve-ingest.py o instálalo con\n"
        "  resolve-ingest.py install --resolve-script"
    )


def load_core(core_path: Path) -> Any:
    name = "resolve_ingest_core"
    loader = importlib.machinery.SourceFileLoader(name, str(core_path))
    spec = importlib.util.spec_from_loader(name, loader)
    if spec is None or spec.loader is None:
        raise SystemExit(f"No puedo cargar {core_path}")
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


def short_path(path: Path) -> str:
    try:
        return "~/" + str(path.relative_to(Path.home()))
    except ValueError:
        return str(path)


# ---------------------------------------------------------------------------
# Diálogo que ejecuta un comando y muestra la salida
# ---------------------------------------------------------------------------


class ToolDialog(QDialog):
    def __init__(
        self,
        parent: QWidget | None,
        title: str,
        program: str,
        args: list[str],
        on_done: Any = None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle(title)
        self.resize(780, 480)
        self.on_done = on_done
        self._done_called = False

        layout = QVBoxLayout(self)
        self.output = QPlainTextEdit(self)
        self.output.setReadOnly(True)
        self.output.setFont(
            QFontDatabase.systemFont(QFontDatabase.SystemFont.FixedFont)
        )
        layout.addWidget(self.output, 1)

        row = QHBoxLayout()
        self.status = QLabel("Ejecutando…", self)
        self.status.setObjectName("hint")
        row.addWidget(self.status, 1)
        self.copy_btn = QPushButton("Copiar salida", self)
        self.copy_btn.clicked.connect(self._copy)
        self.close_btn = QPushButton("Cerrar", self)
        self.close_btn.clicked.connect(self._close_clicked)
        row.addWidget(self.copy_btn)
        row.addWidget(self.close_btn)
        layout.addLayout(row)

        self.proc = QProcess(self)
        self.proc.setProcessChannelMode(QProcess.ProcessChannelMode.MergedChannels)
        self.proc.readyReadStandardOutput.connect(self._read)
        self.proc.finished.connect(self._finished)
        self.proc.errorOccurred.connect(self._error)
        self.proc.start(program, args)

    def _is_running(self) -> bool:
        return self.proc.state() != QProcess.ProcessState.NotRunning

    def _read(self) -> None:
        data = bytes(self.proc.readAllStandardOutput()).decode("utf-8", "replace")
        self._append(data)

    def _append(self, text: str) -> None:
        bar = self.output.verticalScrollBar()
        at_bottom = bar.value() >= bar.maximum() - 4
        cursor = self.output.textCursor()
        cursor.movePosition(QTextCursor.MoveOperation.End)
        cursor.insertText(text)
        self.output.setTextCursor(cursor)
        if at_bottom:
            bar.setValue(bar.maximum())

    def _copy(self) -> None:
        QApplication.clipboard().setText(self.output.toPlainText())
        self.status.setText("Salida copiada al portapapeles.")

    def _finished(self, code: int, _status: Any) -> None:
        self._append(f"\n[Proceso terminado con código {code}]\n")
        self.status.setText("Terminado." if code == 0 else f"Terminado con errores (código {code}).")
        self.close_btn.setText("Cerrar")
        if not self._done_called:
            self._done_called = True
            if self.on_done is not None:
                self.on_done(code)

    def _error(self, err: Any) -> None:
        if err == QProcess.ProcessError.FailedToStart:
            self._append("\n[No se pudo iniciar el proceso]\n")
            self.status.setText("No se pudo iniciar el proceso.")
            if not self._done_called:
                self._done_called = True
                if self.on_done is not None:
                    self.on_done(127)

    def _close_clicked(self) -> None:
        if self._is_running():
            answer = QMessageBox.question(
                self,
                "¿Cancelar?",
                "El proceso sigue en marcha. ¿Cancelarlo y cerrar?",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No,
            )
            if answer != QMessageBox.StandardButton.Yes:
                return
            self.proc.kill()
            self.proc.waitForFinished(1000)
        self.accept()

    def closeEvent(self, event: QCloseEvent) -> None:
        if self._is_running():
            self._close_clicked()
            if self._is_running():
                event.ignore()
                return
        event.accept()


# ---------------------------------------------------------------------------
# Zona de arrastrar y soltar
# ---------------------------------------------------------------------------


class DropZone(QFrame):
    filesDropped = pyqtSignal(list)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("drop")
        self.setAcceptDrops(True)
        self.setMinimumHeight(104)
        layout = QVBoxLayout(self)
        layout.setAlignment(Qt.AlignmentFlag.AlignCenter)
        title = QLabel("Arrastra aquí vídeos o audio", self)
        title.setStyleSheet("font-size: 15px; font-weight: 600;")
        hint = QLabel(
            "Se convierten automáticamente a un formato que Resolve entiende", self
        )
        hint.setObjectName("hint")
        layout.addWidget(title, 0, Qt.AlignmentFlag.AlignCenter)
        layout.addWidget(hint, 0, Qt.AlignmentFlag.AlignCenter)

    def _accept(self, event: QDragEnterEvent | QDropEvent) -> bool:
        mime = event.mimeData()
        return bool(mime is not None and mime.hasUrls() and any(
            urls.isLocalFile() for urls in mime.urls()
        ))

    def _set_drag(self, active: bool) -> None:
        self.setProperty("drag", active)
        self.style().unpolish(self)
        self.style().polish(self)

    def dragEnterEvent(self, event: QDragEnterEvent) -> None:
        if self._accept(event):
            self._set_drag(True)
            event.acceptProposedAction()
        else:
            event.ignore()

    def dragLeaveEvent(self, event: Any) -> None:
        self._set_drag(False)
        super().dragLeaveEvent(event)

    def dropEvent(self, event: QDropEvent) -> None:
        self._set_drag(False)
        mime = event.mimeData()
        if mime is None or not mime.hasUrls():
            event.ignore()
            return
        paths = [u.toLocalFile() for u in mime.urls() if u.isLocalFile()]
        if not paths:
            event.ignore()
            return
        event.acceptProposedAction()
        self.filesDropped.emit(paths)


# ---------------------------------------------------------------------------
# Diálogo de ajustes
# ---------------------------------------------------------------------------


class SettingsDialog(QDialog):
    def __init__(self, parent: QWidget, core: Any, cfg: Any) -> None:
        super().__init__(parent)
        self.core = core
        self.cfg = cfg
        self.setWindowTitle("Ajustes de Resolve Ingest")
        self.setMinimumWidth(720)

        layout = QVBoxLayout(self)
        layout.setSpacing(10)

        formats_title = QLabel("Formato de salida", self)
        formats_title.setObjectName("section")
        layout.addWidget(formats_title)

        formats_hint = QLabel(
            "Todos son formatos nativos que DaVinci Resolve abre sin problemas. "
            "Si los archivos te pesan demasiado, elige uno más ligero: ocupa mucho "
            "menos disco y convierte antes. El cambio se aplica a las próximas "
            "conversiones.",
            self,
        )
        formats_hint.setObjectName("hint")
        formats_hint.setWordWrap(True)
        layout.addWidget(formats_hint)

        self.profile_group = QButtonGroup(self)
        self.profile_group.setExclusive(True)
        self.format_buttons: dict[str, QPushButton] = {}
        formats_grid = QGridLayout()
        formats_grid.setHorizontalSpacing(8)
        formats_grid.setVerticalSpacing(6)
        for index, (value, name, description) in enumerate(PROFILE_CHOICES):
            button = QPushButton(f"{name}\n{description}", self)
            button.setObjectName("formatBtn")
            button.setCheckable(True)
            button.setMinimumHeight(50)
            button.setSizePolicy(
                QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred
            )
            button.setToolTip(f"{name}: {description}")
            button.setProperty("profile", value)
            self.profile_group.addButton(button)
            self.format_buttons[value] = button
            formats_grid.addWidget(button, index // 2, index % 2)
            if value == cfg.video_profile:
                button.setChecked(True)
        if self.profile_group.checkedButton() is None:
            self.format_buttons["auto"].setChecked(True)
        layout.addLayout(formats_grid)

        options_title = QLabel("Opciones", self)
        options_title.setObjectName("section")
        layout.addWidget(options_title)

        form = QFormLayout()
        form.setLabelAlignment(Qt.AlignmentFlag.AlignRight)
        form.setVerticalSpacing(6)

        self.accept_prores = QCheckBox(
            "Aceptar ProRes sin convertir (si tu Resolve lo abre bien)", self
        )
        self.accept_prores.setChecked(cfg.accept_prores)
        form.addRow("", self.accept_prores)

        self.auto_import = QComboBox(self)
        for value, label in AUTO_IMPORT_CHOICES:
            self.auto_import.addItem(label, value)
        auto_value = "auto" if cfg.auto_import_auto else ("true" if cfg.auto_import else "false")
        self.auto_import.setCurrentIndex(max(0, self.auto_import.findData(auto_value)))
        form.addRow("Importar en Resolve:", self.auto_import)

        self.edition = QComboBox(self)
        for value, label in EDITION_CHOICES:
            self.edition.addItem(label, value)
        self.edition.setCurrentIndex(max(0, self.edition.findData(cfg.edition)))
        form.addRow("Edición de Resolve:", self.edition)

        self.stability = QSpinBox(self)
        self.stability.setRange(0, 120)
        self.stability.setSuffix(" s")
        self.stability.setValue(int(round(cfg.stability)))
        form.addRow("Espera antes de convertir:", self.stability)

        self.move_original = QCheckBox(
            "Mover el original a _originales tras convertir", self
        )
        self.move_original.setChecked(cfg.move_original)
        form.addRow("", self.move_original)

        self.notify = QCheckBox("Mostrar notificaciones de escritorio", self)
        self.notify.setChecked(cfg.notify_enabled)
        form.addRow("", self.notify)

        self.retry_failed = QCheckBox("Reintentar archivos fallidos", self)
        self.retry_failed.setChecked(cfg.retry_failed)
        form.addRow("", self.retry_failed)

        self.inbox = QLineEdit(short_path(cfg.inbox), self)
        inbox_row = QHBoxLayout()
        inbox_row.addWidget(self.inbox, 1)
        pick_inbox = QPushButton("Elegir…", self)
        pick_inbox.clicked.connect(lambda: self._choose_dir(self.inbox))
        inbox_row.addWidget(pick_inbox)
        form.addRow("Carpeta de ingesta:", inbox_row)

        self.output = QLineEdit(short_path(cfg.output), self)
        output_row = QHBoxLayout()
        output_row.addWidget(self.output, 1)
        pick_output = QPushButton("Elegir…", self)
        pick_output.clicked.connect(lambda: self._choose_dir(self.output))
        output_row.addWidget(pick_output)
        form.addRow("Carpeta de salida:", output_row)

        layout.addLayout(form)

        hint = QLabel(
            "Los cambios se guardan en config.toml y se aplican al reiniciar el servicio "
            "(la app lo hace por ti si está activo).",
            self,
        )
        hint.setObjectName("hint")
        hint.setWordWrap(True)
        layout.addWidget(hint)

        buttons = QHBoxLayout()
        buttons.addStretch(1)
        cancel = QPushButton("Cancelar", self)
        cancel.clicked.connect(self.reject)
        save = QPushButton("Guardar", self)
        save.setObjectName("primary")
        save.setDefault(True)
        save.clicked.connect(self._on_save)
        buttons.addWidget(cancel)
        buttons.addWidget(save)
        layout.addLayout(buttons)

    def _choose_dir(self, edit: QLineEdit) -> None:
        start = os.path.expanduser(edit.text().strip() or str(Path.home()))
        chosen = QFileDialog.getExistingDirectory(self, "Elegir carpeta", start)
        if chosen:
            edit.setText(short_path(Path(chosen)))

    def _on_save(self) -> None:
        if not self.inbox.text().strip() or not self.output.text().strip():
            QMessageBox.warning(
                self, "Falta una carpeta", "Las carpetas de ingesta y salida no pueden estar vacías."
            )
            return
        self.accept()

    def selected_profile(self) -> str:
        button = self.profile_group.checkedButton()
        if button is None:
            return "auto"
        return str(button.property("profile"))

    def values(self) -> dict[str, Any]:
        return {
            "video_profile": self.selected_profile(),
            "accept_prores": self.accept_prores.isChecked(),
            "auto_import": self.auto_import.currentData(),
            "edition": self.edition.currentData(),
            "stability": float(self.stability.value()),
            "move_original": self.move_original.isChecked(),
            "notify_enabled": self.notify.isChecked(),
            "retry_failed": self.retry_failed.isChecked(),
            "inbox": self.inbox.text().strip(),
            "output": self.output.text().strip(),
        }


# ---------------------------------------------------------------------------
# Ventana principal
# ---------------------------------------------------------------------------


class MainWindow(QMainWindow):
    def __init__(self, core: Any, core_path: Path, config_path: Path) -> None:
        super().__init__()
        self.core = core
        self.core_path = core_path
        self._active = "unknown"
        self._installed = False
        self._cfg_mtime = 0
        self._log_ino: int | None = None
        self._log_pos = 0
        self._active_file = ""
        self._pct = 0
        self._progress_token = 0
        self._quiet_procs: set[QProcess] = set()
        self._scan_proc: QProcess | None = None
        self._tools: list[ToolDialog] = []

        try:
            self.cfg = core.load_config(config_path)
        except SystemExit as exc:
            raise RuntimeError(str(exc)) from exc

        self.resize(920, 720)
        self.setMinimumSize(780, 600)
        self.setWindowTitle(APP_TITLE)
        self.setStyleSheet(STYLE)
        self.setAcceptDrops(True)

        self._build_ui()
        self._build_menu()

        self._svc_proc = QProcess(self)
        self._svc_proc.finished.connect(self._on_service_state)
        self._svc_proc.errorOccurred.connect(lambda *_: self._refresh_service_ui())

        self._apply_cfg(self.cfg)
        self._refresh_stats()

        self.timer_log = QTimer(self)
        self.timer_log.timeout.connect(self._refresh_log)
        self.timer_log.start(1200)

        self.timer_stats = QTimer(self)
        self.timer_stats.timeout.connect(self._refresh_stats)
        self.timer_stats.start(2500)

        self.timer_svc = QTimer(self)
        self.timer_svc.timeout.connect(self.poll_service)
        self.timer_svc.start(3000)

        QTimer.singleShot(50, self.poll_service)

    # -- construcción de UI -------------------------------------------------

    def _build_ui(self) -> None:
        central = QWidget(self)
        self.setCentralWidget(central)
        main = QVBoxLayout(central)
        main.setContentsMargins(18, 16, 18, 14)
        main.setSpacing(12)

        header = QHBoxLayout()
        title_col = QVBoxLayout()
        title_col.setSpacing(1)
        title = QLabel("Resolve Ingest", self)
        title.setObjectName("title")
        subtitle = QLabel("Convierte vídeo y audio para DaVinci Resolve sin pelear con códecs", self)
        subtitle.setObjectName("subtitle")
        title_col.addWidget(title)
        title_col.addWidget(subtitle)
        header.addLayout(title_col)
        header.addStretch(1)
        self.pill = QLabel("Comprobando…", self)
        self.pill.setObjectName("pillOff")
        header.addWidget(self.pill, 0, Qt.AlignmentFlag.AlignVCenter)
        main.addLayout(header)

        # Aviso si el servicio no está instalado
        self.banner = QFrame(self)
        self.banner.setObjectName("banner")
        banner_lay = QHBoxLayout(self.banner)
        banner_lay.setContentsMargins(12, 9, 12, 9)
        banner_text = QLabel(
            "El servicio no está instalado. Puedes convertir a mano, pero para que "
            "convierta solo al añadir archivos conviene instalarlo.",
            self.banner,
        )
        banner_text.setWordWrap(True)
        banner_lay.addWidget(banner_text, 1)
        banner_btn = QPushButton("Instalar servicio…", self.banner)
        banner_btn.clicked.connect(self.install_service)
        banner_lay.addWidget(banner_btn)
        self.banner.setVisible(False)
        main.addWidget(self.banner)

        # Rutas
        paths_card = QFrame(self)
        paths_card.setObjectName("card")
        grid = QGridLayout(paths_card)
        grid.setContentsMargins(14, 10, 14, 10)
        grid.setHorizontalSpacing(10)
        grid.setVerticalSpacing(6)

        inbox_label = QLabel("Carpeta de ingesta", paths_card)
        inbox_label.setObjectName("section")
        self.inbox_path = QLabel(short_path(self.cfg.inbox), paths_card)
        self.inbox_path.setObjectName("path")
        self.inbox_path.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.inbox_path.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        inbox_btn = QPushButton("Abrir", paths_card)
        inbox_btn.setIcon(self.style().standardIcon(QStyle.StandardPixmap.SP_DirOpenIcon))
        inbox_btn.clicked.connect(lambda: self._open_path(self.cfg.inbox))
        grid.addWidget(inbox_label, 0, 0)
        grid.addWidget(self.inbox_path, 0, 1)
        grid.addWidget(inbox_btn, 0, 2)

        output_label = QLabel("Convertidos", paths_card)
        output_label.setObjectName("section")
        self.output_path = QLabel(short_path(self.cfg.output), paths_card)
        self.output_path.setObjectName("path")
        self.output_path.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.output_path.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        output_btn = QPushButton("Abrir", paths_card)
        output_btn.setIcon(self.style().standardIcon(QStyle.StandardPixmap.SP_DirOpenIcon))
        output_btn.clicked.connect(lambda: self._open_path(self.cfg.output))
        grid.addWidget(output_label, 1, 0)
        grid.addWidget(self.output_path, 1, 1)
        grid.addWidget(output_btn, 1, 2)
        main.addWidget(paths_card)

        # Estadísticas
        stats_row = QHBoxLayout()
        stats_row.setSpacing(12)
        self.num_done, done_card = self._stat_card("Convertidos")
        self.num_failed, failed_card = self._stat_card("Fallidos")
        self.num_pending, pending_card = self._stat_card("Pendientes de importar")
        stats_row.addWidget(done_card, 1)
        stats_row.addWidget(failed_card, 1)
        stats_row.addWidget(pending_card, 1)
        main.addLayout(stats_row)

        # Zona de arrastre
        self.drop = DropZone(self)
        self.drop.filesDropped.connect(self.queue_files)
        main.addWidget(self.drop)

        # Progreso
        progress_row = QHBoxLayout()
        self.progress = QProgressBar(self)
        self.progress.setRange(0, 100)
        self.progress.setValue(0)
        self.progress.setTextVisible(False)
        self.progress.setFixedHeight(10)
        self.progress_label = QLabel("Sin conversiones en curso", self)
        self.progress_label.setObjectName("hint")
        progress_row.addWidget(self.progress, 1)
        progress_row.addWidget(self.progress_label, 0)
        main.addLayout(progress_row)

        # Botones de acción
        actions = QHBoxLayout()
        actions.setSpacing(8)
        self.btn_add = QPushButton("Añadir archivos…", self)
        self.btn_add.setObjectName("primary")
        self.btn_add.setIcon(self.style().standardIcon(QStyle.StandardPixmap.SP_DialogOpenButton))
        self.btn_add.clicked.connect(self.add_files)
        actions.addWidget(self.btn_add)

        self.btn_convert = QPushButton("Convertir ahora", self)
        self.btn_convert.setIcon(self.style().standardIcon(QStyle.StandardPixmap.SP_MediaPlay))
        self.btn_convert.clicked.connect(self.convert_now)
        actions.addWidget(self.btn_convert)

        actions.addStretch(1)

        self.btn_service = QPushButton("Iniciar servicio", self)
        self.btn_service.setEnabled(False)
        self.btn_service.clicked.connect(self.toggle_service)
        actions.addWidget(self.btn_service)

        self.btn_doctor = QPushButton("Diagnóstico", self)
        self.btn_doctor.clicked.connect(self.run_doctor)
        actions.addWidget(self.btn_doctor)

        self.btn_settings = QPushButton("Ajustes…", self)
        self.btn_settings.clicked.connect(self.open_settings)
        actions.addWidget(self.btn_settings)
        main.addLayout(actions)

        # Actividad
        activity_header = QHBoxLayout()
        activity_title = QLabel("Actividad", self)
        activity_title.setObjectName("section")
        activity_header.addWidget(activity_title)
        activity_header.addStretch(1)
        open_log_btn = QPushButton("Ver registro completo", self)
        open_log_btn.clicked.connect(lambda: self._open_path(self.cfg.log_file))
        activity_header.addWidget(open_log_btn)
        main.addLayout(activity_header)

        self.log = QPlainTextEdit(self)
        self.log.setReadOnly(True)
        self.log.setMaximumBlockCount(600)
        self.log.setFont(QFontDatabase.systemFont(QFontDatabase.SystemFont.FixedFont))
        self.log.setPlaceholderText("Aquí verás lo que va haciendo el programa.")
        self.log.setMinimumHeight(160)
        main.addWidget(self.log, 1)

    def _stat_card(self, caption: str) -> tuple[QLabel, QFrame]:
        card = QFrame(self)
        card.setObjectName("card")
        lay = QVBoxLayout(card)
        lay.setContentsMargins(14, 9, 14, 9)
        lay.setSpacing(1)
        num = QLabel("0", card)
        num.setObjectName("num")
        cap = QLabel(caption, card)
        cap.setObjectName("caption")
        lay.addWidget(num)
        lay.addWidget(cap)
        return num, card

    def _build_menu(self) -> None:
        bar = self.menuBar()

        m_file = bar.addMenu("&Archivo")
        self.act_add = QAction("Añadir archivos…", self)
        self.act_add.setShortcut(QKeySequence.StandardKey.Open)
        self.act_add.triggered.connect(self.add_files)
        m_file.addAction(self.act_add)
        act_inbox = QAction("Abrir carpeta de ingesta", self)
        act_inbox.triggered.connect(lambda: self._open_path(self.cfg.inbox))
        m_file.addAction(act_inbox)
        act_output = QAction("Abrir carpeta de convertidos", self)
        act_output.triggered.connect(lambda: self._open_path(self.cfg.output))
        m_file.addAction(act_output)
        m_file.addSeparator()
        act_quit = QAction("Salir", self)
        act_quit.setShortcut(QKeySequence.StandardKey.Quit)
        act_quit.triggered.connect(self.close)
        m_file.addAction(act_quit)

        m_svc = bar.addMenu("&Servicio")
        self.act_start = QAction("Iniciar servicio", self)
        self.act_start.triggered.connect(lambda: self.service_action("start"))
        m_svc.addAction(self.act_start)
        self.act_stop = QAction("Detener servicio", self)
        self.act_stop.triggered.connect(lambda: self.service_action("stop"))
        m_svc.addAction(self.act_stop)
        self.act_restart = QAction("Reiniciar servicio", self)
        self.act_restart.triggered.connect(lambda: self.service_action("restart"))
        m_svc.addAction(self.act_restart)
        for action in (self.act_start, self.act_stop, self.act_restart):
            action.setEnabled(False)
        m_svc.addSeparator()
        act_install = QAction("Instalar / actualizar servicio…", self)
        act_install.triggered.connect(self.install_service)
        m_svc.addAction(act_install)

        m_tools = bar.addMenu("&Herramientas")
        act_doctor = QAction("Diagnóstico…", self)
        act_doctor.triggered.connect(self.run_doctor)
        m_tools.addAction(act_doctor)
        act_settings = QAction("Ajustes…", self)
        act_settings.setShortcut(QKeySequence("Ctrl+,"))
        act_settings.triggered.connect(self.open_settings)
        m_tools.addAction(act_settings)
        m_tools.addSeparator()
        act_config = QAction("Abrir config.toml", self)
        act_config.triggered.connect(lambda: self._open_path(self.cfg.path))
        m_tools.addAction(act_config)
        act_log = QAction("Abrir registro (log)", self)
        act_log.triggered.connect(lambda: self._open_path(self.cfg.log_file))
        m_tools.addAction(act_log)

        m_help = bar.addMenu("A&yuda")
        act_about = QAction("Acerca de Resolve Ingest", self)
        act_about.triggered.connect(self.show_about)
        m_help.addAction(act_about)

    # -- configuración y estado ---------------------------------------------

    def _apply_cfg(self, cfg: Any) -> None:
        self.cfg = cfg
        try:
            self._cfg_mtime = cfg.path.stat().st_mtime_ns
        except OSError:
            self._cfg_mtime = 0
        self.inbox_path.setText(short_path(cfg.inbox))
        self.inbox_path.setToolTip(str(cfg.inbox))
        self.output_path.setText(short_path(cfg.output))
        self.output_path.setToolTip(str(cfg.output))
        try:
            self.core.setup_logging(cfg, verbose=False, console=False)
        except Exception:
            pass
        self.log.clear()
        self._log_ino = None
        self._log_pos = 0
        self._refresh_log()

    def _maybe_reload_cfg(self) -> None:
        try:
            mtime = self.cfg.path.stat().st_mtime_ns
        except OSError:
            return
        if mtime == self._cfg_mtime:
            return
        try:
            new_cfg = self.core.load_config(self.cfg.path)
        except SystemExit:
            return
        self._apply_cfg(new_cfg)

    def _refresh_stats(self) -> None:
        self._maybe_reload_cfg()
        done = failed = pending = 0
        try:
            raw = json.loads(self.cfg.state_path.read_text(encoding="utf-8"))
        except Exception:
            raw = {}
        processed = raw.get("processed", {}) if isinstance(raw, dict) else {}
        if isinstance(processed, dict):
            for record in processed.values():
                if not isinstance(record, dict):
                    continue
                status = record.get("status")
                if status in ("done", "native"):
                    done += 1
                elif status == "failed":
                    failed += 1
        pending_list = raw.get("pending_import", []) if isinstance(raw, dict) else []
        if isinstance(pending_list, list):
            pending = sum(1 for item in pending_list if isinstance(item, str) and Path(item).exists())
        self.num_done.setText(str(done))
        self.num_failed.setText(str(failed))
        self.num_pending.setText(str(pending))

    def poll_service(self) -> None:
        unit = Path.home() / ".config" / "systemd" / "user" / self.core.SERVICE_NAME
        binary = Path.home() / ".local" / "bin" / "resolve-ingest"
        self._installed = unit.is_file() and binary.is_file() and shutil.which("systemctl") is not None
        if not self._installed:
            self._active = ""
            self._refresh_service_ui()
            return
        if self._svc_proc.state() != QProcess.ProcessState.NotRunning:
            return
        self._svc_proc.start("systemctl", ["--user", "is-active", self.core.SERVICE_NAME])

    def _on_service_state(self, _code: int = 0, _status: Any = None) -> None:
        out = bytes(self._svc_proc.readAllStandardOutput()).decode("utf-8", "replace").strip()
        self._active = out or "unknown"
        self._refresh_service_ui()

    def _refresh_service_ui(self) -> None:
        active = self._active == "active"
        if not self._installed:
            pill_name, pill_text = "pillWarn", "Servicio sin instalar"
        elif active:
            pill_name, pill_text = "pillOn", "Servicio activo"
        else:
            pill_name, pill_text = "pillOff", "Servicio detenido"
        self.pill.setText(pill_text)
        if self.pill.objectName() != pill_name:
            self.pill.setObjectName(pill_name)
            self.pill.style().unpolish(self.pill)
            self.pill.style().polish(self.pill)
        self.banner.setVisible(not self._installed)

        self.btn_service.setText("Detener servicio" if active else "Iniciar servicio")
        self.btn_service.setIcon(
            self.style().standardIcon(
                QStyle.StandardPixmap.SP_MediaStop if active else QStyle.StandardPixmap.SP_MediaPlay
            )
        )
        self.btn_service.setEnabled(self._installed)

        self.btn_convert.setEnabled(not active)
        if active:
            self.btn_convert.setToolTip("El servicio ya está convirtiendo lo que añadas.")
        elif self._installed:
            self.btn_convert.setToolTip("Inicia el servicio para procesar la carpeta ahora.")
        else:
            self.btn_convert.setToolTip("Convierte lo que haya en la carpeta una sola vez.")

        self.act_start.setEnabled(self._installed and not active)
        self.act_stop.setEnabled(self._installed and active)
        self.act_restart.setEnabled(self._installed)

    def _refresh_log(self) -> None:
        p = self.cfg.log_file
        try:
            st = p.stat()
        except OSError:
            return
        initial = False
        if self._log_ino is None or self._log_ino != st.st_ino:
            self._log_ino = st.st_ino
            self._log_pos = max(0, st.st_size - 65536)
            self.log.clear()
            initial = True
        elif st.st_size < self._log_pos:
            self._log_pos = 0
            self.log.clear()
            initial = True
        if st.st_size <= self._log_pos:
            return
        try:
            with p.open("rb") as fh:
                fh.seek(self._log_pos)
                data = fh.read(262144)
                self._log_pos = fh.tell()
        except OSError:
            return
        if not data:
            return
        text = data.decode("utf-8", "replace")
        bar = self.log.verticalScrollBar()
        at_bottom = bar.value() >= bar.maximum() - 4
        cursor = self.log.textCursor()
        cursor.movePosition(QTextCursor.MoveOperation.End)
        cursor.insertText(text)
        self.log.setTextCursor(cursor)
        if at_bottom:
            bar.setValue(bar.maximum())
        self._update_progress(text, allow_flash=not initial)

    def _update_progress(self, text: str, allow_flash: bool = True) -> None:
        cutoff = time.time() - 600
        for line in text.splitlines():
            if not allow_flash:
                match_ts = re.match(r"(\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}) ", line)
                if match_ts:
                    try:
                        stamp = datetime.strptime(
                            match_ts.group(1), "%Y-%m-%d %H:%M:%S"
                        ).timestamp()
                    except ValueError:
                        stamp = None
                    if stamp is not None and stamp < cutoff:
                        continue
            if "Convirtiendo " in line:
                match = re.search(r"Convirtiendo (.+?) \[", line)
                if match:
                    self._active_file = match.group(1)
                    self._show_progress(self._active_file, 0)
            elif re.search(r":\s+\d{1,3}%\s*$", line):
                match = re.search(r":\s+(\d{1,3})%\s*$", line)
                if match:
                    pct = int(match.group(1))
                    self._show_progress(self._active_file or "Convirtiendo", pct)
            elif not allow_flash:
                continue
            elif "Listo:" in line:
                detail = line.split("Listo:", 1)[1].strip()
                self._flash_progress(f"Listo: {detail}", 100)
            elif "Compatible, no se toca" in line:
                self._flash_progress("Compatible: no hace falta convertir", 100)
            elif "ERROR" in line:
                self._flash_progress("Error: revisa la actividad", max(self._pct, 0))

    def _show_progress(self, label: str, pct: int) -> None:
        self._progress_token += 1
        self._pct = pct
        self.progress.setValue(pct)
        self.progress_label.setText(f"{label} — {pct}%" if pct else f"Convirtiendo {label}…")

    def _flash_progress(self, label: str, pct: int) -> None:
        self._progress_token += 1
        token = self._progress_token
        self._active_file = ""
        self._pct = 0
        self.progress.setValue(pct)
        self.progress_label.setText(label)
        QTimer.singleShot(5000, lambda: self._reset_progress(token))

    def _reset_progress(self, token: int) -> None:
        if token != self._progress_token:
            return
        self.progress.setValue(0)
        self.progress_label.setText("Sin conversiones en curso")
        self._pct = 0

    # -- acciones -----------------------------------------------------------

    def _open_path(self, path: Path) -> None:
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
        except OSError:
            pass
        if not path.exists():
            QMessageBox.information(self, "No existe", f"Todavía no existe:\n{path}")
            return
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(path)))

    def show_about(self) -> None:
        QMessageBox.about(
            self,
            "Acerca de Resolve Ingest",
            f"<b>Resolve Ingest {self.core.VERSION}</b><br><br>"
            "Convierte automáticamente vídeo y audio a formatos compatibles con "
            "DaVinci Resolve en Linux usando ffmpeg.<br><br>"
            "Licencia GPL-3.0-only. Código y novedades en "
            "<a href='https://github.com/ALEXCAT12/resolve-ingest'>"
            "github.com/ALEXCAT12/resolve-ingest</a>",
        )

    def add_files(self) -> None:
        patterns = " ".join(f"*{ext}" for ext in sorted(self.core.ALL_MEDIA_EXTS))
        start = str(self.cfg.inbox if self.cfg.inbox.exists() else Path.home() / "Videos")
        files, _ = QFileDialog.getOpenFileNames(
            self,
            "Elegir vídeos o audio",
            start,
            f"Vídeo y audio ({patterns});;Todos los archivos (*)",
        )
        if files:
            self.queue_files(files)

    def queue_files(self, raw_paths: list[str]) -> None:
        media: list[Path] = []
        for raw in raw_paths:
            path = Path(raw)
            try:
                if path.is_dir():
                    media.extend(
                        child
                        for child in path.rglob("*")
                        if child.is_file() and child.suffix.lower() in self.core.ALL_MEDIA_EXTS
                    )
                elif path.is_file() and path.suffix.lower() in self.core.ALL_MEDIA_EXTS:
                    media.append(path)
            except OSError:
                continue
        if not media:
            QMessageBox.information(
                self,
                "Nada que convertir",
                "No has añadido vídeos ni audio compatibles.\n\n"
                "Extensiones admitidas: "
                + ", ".join(sorted(self.core.ALL_MEDIA_EXTS)[:12])
                + "…",
            )
            return
        try:
            queued = self.core.queue_for_watcher(media, self.cfg)
        except Exception as exc:
            QMessageBox.critical(self, "Error", f"No pude añadir los archivos:\n{exc}")
            return
        if queued == 0:
            QMessageBox.information(
                self, "Nada que convertir", "No se pudo copiar ningún archivo a la carpeta de ingesta."
            )
            return
        self._refresh_stats()
        if self._installed:
            if self._active != "active":
                self.service_action("start")
        else:
            self._scan_now()

    def convert_now(self) -> None:
        if self._installed:
            if self._active == "active":
                QMessageBox.information(
                    self, "Ya está en marcha", "El servicio está activo y convertirá lo que añadas."
                )
            else:
                self.service_action("start")
        else:
            self._scan_now()

    def toggle_service(self) -> None:
        if self._active == "active":
            self.service_action("stop")
        else:
            self.service_action("start")

    def service_action(self, action: str) -> None:
        if not shutil.which("systemctl"):
            QMessageBox.warning(self, "Sin systemd", "No encuentro systemctl en este sistema.")
            return

        def done() -> None:
            QTimer.singleShot(300, self.poll_service)
            QTimer.singleShot(500, self._refresh_stats)

        self._run_quiet("systemctl", ["--user", action, self.core.SERVICE_NAME], done)

    def _run_quiet(self, program: str, args: list[str], on_done: Any = None) -> None:
        proc = QProcess(self)
        self._quiet_procs.add(proc)
        called = {"done": False}

        def finish(*_args: Any) -> None:
            if called["done"]:
                return
            called["done"] = True
            self._quiet_procs.discard(proc)
            proc.deleteLater()
            if on_done is not None:
                on_done()

        proc.finished.connect(finish)
        proc.errorOccurred.connect(lambda *_: finish())
        proc.start(program, args)

    def _scan_now(self) -> None:
        if self._scan_proc is not None and self._scan_proc.state() != QProcess.ProcessState.NotRunning:
            return
        proc = QProcess(self)
        self._scan_proc = proc
        proc.finished.connect(lambda *_: self._scan_finished())
        proc.errorOccurred.connect(lambda *_: self._scan_finished())
        proc.start(
            sys.executable,
            [str(self.core_path), "--config", str(self.cfg.path), "scan"],
        )

    def _scan_finished(self) -> None:
        proc = self._scan_proc
        self._scan_proc = None
        if proc is not None:
            proc.deleteLater()
        self._refresh_stats()
        self._refresh_log()

    def install_service(self) -> None:
        dialog = ToolDialog(
            self,
            "Instalar servicio",
            sys.executable,
            [str(self.core_path), "--config", str(self.cfg.path), "install", "--resolve-script"],
            on_done=lambda _code: (self.poll_service(), self._refresh_stats()),
        )
        dialog.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        self._tools.append(dialog)
        dialog.show()

    def run_doctor(self) -> None:
        dialog = ToolDialog(
            self,
            "Diagnóstico",
            sys.executable,
            [str(self.core_path), "--config", str(self.cfg.path), "doctor"],
        )
        dialog.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        self._tools.append(dialog)
        dialog.show()

    def open_settings(self) -> None:
        dlg = SettingsDialog(self, self.core, self.cfg)
        if dlg.exec() != QDialog.DialogCode.Accepted:
            return
        values = dlg.values()
        old = self.cfg
        try:
            new_inbox = self.core.expand_path(values["inbox"])
            new_output = self.core.expand_path(values["output"])
        except Exception as exc:
            QMessageBox.critical(self, "Ruta inválida", str(exc))
            return
        new_failed = old.failed
        if new_inbox != old.inbox:
            if old.output == old.inbox / "Convertidos" and new_output == old.output:
                new_output = new_inbox / "Convertidos"
            if old.failed == old.inbox / "_fallidos":
                new_failed = new_inbox / "_fallidos"
        auto_raw = values["auto_import"]
        auto_auto = auto_raw == "auto"
        new_cfg = dataclasses.replace(
            old,
            inbox=new_inbox,
            output=new_output,
            failed=new_failed,
            video_profile=values["video_profile"],
            accept_prores=values["accept_prores"],
            auto_import=True if auto_auto else auto_raw == "true",
            auto_import_auto=auto_auto,
            edition=values["edition"],
            stability=values["stability"],
            move_original=values["move_original"],
            notify_enabled=values["notify_enabled"],
            retry_failed=values["retry_failed"],
        )
        # Campos derivados que no se guardan en el TOML
        new_cfg.auto_import = True if auto_auto else auto_raw == "true"
        new_cfg.auto_import_auto = auto_auto
        try:
            self.core.save_config(new_cfg)
        except OSError as exc:
            QMessageBox.critical(self, "No puedo guardar", f"No pude escribir {new_cfg.path}:\n{exc}")
            return
        for directory in (new_cfg.inbox, new_cfg.output, new_cfg.failed, new_cfg.state_dir):
            try:
                directory.mkdir(parents=True, exist_ok=True)
            except OSError:
                pass
        self._apply_cfg(self.core.load_config(self.cfg.path))
        self._refresh_stats()
        if self._installed and self._active == "active":
            self.service_action("restart")
            QMessageBox.information(
                self, "Ajustes guardados", "Cambios guardados. Servicio reiniciado para aplicarlos."
            )
        else:
            QMessageBox.information(
                self, "Ajustes guardados", "Cambios guardados. Se aplicarán al iniciar el servicio."
            )

    # -- eventos ------------------------------------------------------------

    def dragEnterEvent(self, event: QDragEnterEvent) -> None:
        mime = event.mimeData()
        if mime is not None and mime.hasUrls() and any(u.isLocalFile() for u in mime.urls()):
            event.acceptProposedAction()
        else:
            event.ignore()

    def dropEvent(self, event: QDropEvent) -> None:
        mime = event.mimeData()
        if mime is None or not mime.hasUrls():
            event.ignore()
            return
        paths = [u.toLocalFile() for u in mime.urls() if u.isLocalFile()]
        if not paths:
            event.ignore()
            return
        event.acceptProposedAction()
        self.queue_files(paths)

    def closeEvent(self, event: QCloseEvent) -> None:
        for proc in list(self._quiet_procs):
            if proc.state() != QProcess.ProcessState.NotRunning:
                proc.kill()
                proc.waitForFinished(500)
        for proc in (self._svc_proc, self._scan_proc):
            if proc is not None and proc.state() != QProcess.ProcessState.NotRunning:
                proc.kill()
                proc.waitForFinished(500)
        event.accept()


# ---------------------------------------------------------------------------
# Entrada
# ---------------------------------------------------------------------------


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="resolve-ingest-gui",
        description="Interfaz gráfica para resolve-ingest.",
    )
    parser.add_argument(
        "--config",
        default=os.environ.get(
            "RESOLVE_INGEST_CONFIG", str(Path.home() / ".config" / "resolve-ingest" / "config.toml")
        ),
        help="ruta del config.toml",
    )
    parser.add_argument("--self-test", action="store_true", help=argparse.SUPPRESS)
    args = parser.parse_args(argv)

    core_path = locate_core()
    core = load_core(core_path)

    app = QApplication(sys.argv[:1])
    app.setApplicationName("resolve-ingest")
    app.setApplicationDisplayName(APP_TITLE)
    app.setDesktopFileName("resolve-ingest-gui")
    icon = QIcon.fromTheme("applications-multimedia")
    if not icon.isNull():
        app.setWindowIcon(icon)

    try:
        window = MainWindow(core, core_path, Path(args.config))
    except RuntimeError as exc:
        QMessageBox.critical(None, APP_TITLE, str(exc))
        return 1
    if not icon.isNull():
        window.setWindowIcon(icon)

    if args.self_test:
        window.show()
        QTimer.singleShot(900, app.quit)
        app.exec()
        print("GUI_SELFTEST_OK")
        return 0

    window.show()
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
