import html
import json
import sys
from pathlib import Path
from PySide6.QtCore import QObject, Qt, QThread, QTimer, Signal
from PySide6.QtGui import QColor, QTextBlockFormat, QTextCharFormat, QTextCursor
from PySide6.QtWidgets import (
    QApplication, QCheckBox, QComboBox, QFileDialog, QFrame, QHBoxLayout,
    QInputDialog, QLabel, QLineEdit, QListWidget, QListWidgetItem, QMainWindow,
    QMessageBox, QProgressBar, QPushButton, QScrollArea, QSizePolicy,
    QSplitter, QTextEdit, QVBoxLayout, QWidget
)
from engines.suite import run_all_engines
from exporter import save_new_copy
from format_profiler import build_format_profile, match_format_profile
from models import DocumentSession
from parsers import SUPPORTED_EXTS, parse_file
from profile_checker import apply_safe_fixes_and_audit, inspect_against_profile


ENGINE_LABELS = [
    ("formatting", "Formatting"),
    ("hierarchy", "Hierarchy"),
    ("toc_table", "TOC & Tables"),
    ("grammar_vocab", "Grammar & Vocab"),
    ("unit_param", "Units & Params"),
    ("template", "Template"),
    ("ambiguity", "Ambiguity"),
    ("consistency", "Consistency"),
    ("standards", "Standards"),
    ("duplicate_content", "Duplicate Content"),
]

APP_STYLESHEET = """
QMainWindow, QWidget#rootCanvas {
    background-color: #FFFBF7;
    color: #1F2937;
    font-family: "Segoe UI", Arial, sans-serif;
    font-size: 13px;
}

QFrame#headerCard, QFrame#paneCard, QFrame#inspectorCard {
    background-color: #FFFFFF;
    border: 1px solid #F1E5D8;
    border-radius: 12px;
}

QCheckBox {
    color: #1F2937;
    font-weight: 600;
    font-size: 12px;
    spacing: 5px;
    padding: 4px 8px;
    background-color: #FFF7ED;
    border: 1px solid #FED7AA;
    border-radius: 6px;
}

QCheckBox:checked {
    background-color: #FFEDD5;
    color: #9A3412;
    border-color: #FB923C;
}

QLabel#appTitle {
    font-size: 18px;
    font-weight: 700;
    color: #111827;
}

QLabel#appSubtitle {
    font-size: 12px;
    color: #6B7280;
}

QLabel#sectionTitle {
    font-size: 13px;
    font-weight: 700;
    color: #9A3412;
    padding-bottom: 4px;
}

QLabel#statBadge {
    background-color: #FFF7ED;
    color: #C2410C;
    border: 1px solid #FED7AA;
    border-radius: 10px;
    padding: 4px 10px;
    font-weight: 600;
    font-size: 12px;
}

QLabel#actionBanner {
    background-color: #FFEDD5;
    color: #9A3412;
    border-radius: 6px;
    padding: 6px 10px;
    font-weight: 600;
    font-size: 12px;
}

QLabel#detailBox {
    background-color: #FFF9F2;
    border: 1px solid #FDE68A;
    border-radius: 8px;
    padding: 10px;
    color: #1F2937;
}

QPushButton {
    border-radius: 8px;
    padding: 8px 12px;
    font-weight: 600;
    border: 1px solid #D1D5DB;
    background-color: #FFFFFF;
    color: #1F2937;
}

QPushButton:hover {
    background-color: #FFF7ED;
    border-color: #F97316;
}

QPushButton:disabled {
    background-color: #F3F4F6;
    color: #9CA3AF;
    border-color: #E5E7EB;
}

QPushButton#primaryBtn {
    background-color: #EA580C;
    color: #FFFFFF;
    border: none;
}

QPushButton#primaryBtn:hover {
    background-color: #C2410C;
}

QPushButton#confirmBtn {
    background-color: #16A34A;
    color: #FFFFFF;
    border: none;
}

QPushButton#confirmBtn:hover {
    background-color: #15803D;
}

QPushButton#saveBtn {
    background-color: #1F2937;
    color: #FFFFFF;
    border: none;
}

QPushButton#saveBtn:hover {
    background-color: #111827;
}

QTextEdit {
    background-color: #FFFFFF;
    border: 1px solid #F1E5D8;
    border-radius: 8px;
    padding: 16px 20px;
    font-family: "Georgia", "Segoe UI", serif;
    font-size: 14px;
    color: #1F2937;
}

QListWidget {
    background-color: #FFFEFC;
    border: 1px solid #F3E8DD;
    border-radius: 8px;
    padding: 4px;
    outline: none;
}

QListWidget::item {
    padding: 9px 10px;
    margin: 3px 0px;
    border-radius: 6px;
    color: #1F2937;
}

QListWidget::item:selected {
    background-color: #FFEDD5;
    color: #9A3412;
    font-weight: 700;
}

QLineEdit, QComboBox {
    background-color: #FFFFFF;
    border: 1px solid #FDBA74;
    border-radius: 8px;
    padding: 7px 10px;
    color: #111827;
}

QLineEdit:focus, QComboBox:focus {
    border: 2px solid #EA580C;
}

QComboBox QAbstractItemView {
    background-color: #FFFFFF;
    color: #111827;
    border: 1px solid #FDBA74;
    selection-background-color: #FFEDD5;
    selection-color: #9A3412;
    outline: none;
}

QComboBox QAbstractItemView::item {
    padding: 6px 10px;
    color: #111827;
    background-color: #FFFFFF;
}

QComboBox QAbstractItemView::item:hover,
QComboBox QAbstractItemView::item:selected {
    background-color: #FFEDD5;
    color: #9A3412;
}

QProgressBar {
    border: 1px solid #FED7AA;
    border-radius: 6px;
    background-color: #FFF7ED;
    text-align: center;
    height: 16px;
    font-size: 11px;
    font-weight: 600;
    color: #9A3412;
}

QProgressBar::chunk {
    background-color: #EA580C;
    border-radius: 5px;
}
"""


class ProfileIssueAdapter:
    """Adapts profile_checker issues into the existing session error interface."""

    def __init__(self, error_id: str, issue: dict, block_text: str):
        self.error_id = error_id
        self.err_type = f"Profile:{issue.get('code', 'check')}"
        self.confidence = "High" if issue.get("auto_fixable") else "Medium"
        self.location = "Document Profile"
        self.block_idx = 0
        self.original = issue.get("target_from") or issue.get("message", "")
        self.probable = issue.get("target_to") if issue.get("auto_fixable") else None
        self.reason = f"{issue.get('message', '')} | Suggested: {issue.get('suggested_fix', '')}"
        self.decision = "pending"
        self.final_text: str | None = None
        self._block_text = block_text


class TaskWorker(QObject):
    """Runs heavy file parsing, engine checks, and format profiling off the UI thread."""

    finished = Signal(str, object)
    failed = Signal(str, str)

    def __init__(self, task_name: str, fn, *args, **kwargs):
        super().__init__()
        self.task_name = task_name
        self.fn = fn
        self.args = args
        self.kwargs = kwargs

    def run(self):
        try:
            result = self.fn(*self.args, **self.kwargs)
            self.finished.emit(self.task_name, result)
        except Exception as exc:
            self.failed.emit(self.task_name, str(exc))


class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("DocVerify Offline — Paper & Document Integrity Reviewer")
        self.setMinimumSize(1024, 680)
        self.resize(1420, 900)
        self.session: DocumentSession | None = None
        self.engine_checks: dict[str, QCheckBox] = {}
        self.profiles_dir = Path(__file__).resolve().parent / "rules" / "profiles"
        self.loaded_profiles: list[dict] = []
        self.active_profile: dict | None = None
        self.last_match_info: dict | None = None
        self._active_thread: QThread | None = None
        self._active_worker: TaskWorker | None = None
        self._pending_after_match_check = False
        self._visible_errors: list = []

        root = QWidget()
        root.setObjectName("rootCanvas")
        root.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        self.setCentralWidget(root)

        main_layout = QVBoxLayout(root)
        main_layout.setContentsMargins(14, 14, 14, 14)
        main_layout.setSpacing(10)

        # 1. Header Card
        header = QFrame()
        header.setObjectName("headerCard")
        h_lay = QHBoxLayout(header)
        h_lay.setContentsMargins(16, 10, 16, 10)
        h_lay.setSpacing(8)

        title_col = QVBoxLayout()
        title_col.setSpacing(2)
        lbl_title = QLabel("DocVerify Offline Paper Inspector")
        lbl_title.setObjectName("appTitle")
        self.lbl_info = QLabel("100% Offline • Multi-Sample Format Profiles • Non-Destructive Copy Export")
        self.lbl_info.setObjectName("appSubtitle")
        self.lbl_info.setWordWrap(True)
        title_col.addWidget(lbl_title)
        title_col.addWidget(self.lbl_info)
        h_lay.addLayout(title_col, 1)

        self.badge_blocks = QLabel("Sections: 0")
        self.badge_blocks.setObjectName("statBadge")
        self.badge_pending = QLabel("Pending: 0")
        self.badge_pending.setObjectName("statBadge")
        self.badge_resolved = QLabel("Resolved: 0")
        self.badge_resolved.setObjectName("statBadge")

        h_lay.addWidget(self.badge_blocks)
        h_lay.addWidget(self.badge_pending)
        h_lay.addWidget(self.badge_resolved)
        h_lay.addSpacing(6)

        self.chk_safe_fixes = QCheckBox("Safe Auto-Fixes on Save")
        self.chk_safe_fixes.setChecked(False)
        self.chk_safe_fixes.setToolTip(
            "When enabled, also apply profile-safe formatting fixes during audit log generation on Save New Copy."
        )

        self.btn_advanced = QPushButton("⚙ Advanced Settings")
        self.btn_advanced.setCheckable(True)
        self.btn_advanced.setToolTip("Show or hide engine and document-format profile controls.")

        self.btn_open = QPushButton("Open Document")
        self.btn_open.setObjectName("primaryBtn")
        self.btn_save = QPushButton("Save New Copy")
        self.btn_save.setObjectName("saveBtn")
        self.btn_save.setEnabled(False)

        h_lay.addWidget(self.btn_advanced)
        h_lay.addWidget(self.chk_safe_fixes)
        h_lay.addWidget(self.btn_open)
        h_lay.addWidget(self.btn_save)
        main_layout.addWidget(header)

        # 1b. Scrollable Engine Toggle Strip
        engine_scroll = QScrollArea()
        engine_scroll.setWidgetResizable(True)
        engine_scroll.setFrameShape(QFrame.NoFrame)
        engine_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        engine_scroll.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        engine_scroll.setMaximumHeight(54)

        engine_bar = QFrame()
        engine_bar.setObjectName("headerCard")
        e_lay = QHBoxLayout(engine_bar)
        e_lay.setContentsMargins(12, 6, 12, 6)
        e_lay.setSpacing(6)
        lbl_eng = QLabel("Engines:")
        lbl_eng.setStyleSheet("font-weight: 700; color: #374151;")
        e_lay.addWidget(lbl_eng)
        for key, label in ENGINE_LABELS:
            cb = QCheckBox(label)
            cb.setChecked(True)
            cb.stateChanged.connect(self.re_run_engines)
            self.engine_checks[key] = cb
            e_lay.addWidget(cb)
        e_lay.addStretch(1)
        engine_scroll.setWidget(engine_bar)
        main_layout.addWidget(engine_scroll)

        # 1c. Sample Format Profile Strip + Live Preview Summary
        profile_card = QFrame()
        profile_card.setObjectName("headerCard")
        p_outer = QVBoxLayout(profile_card)
        p_outer.setContentsMargins(12, 8, 12, 8)
        p_outer.setSpacing(6)

        p_lay = QHBoxLayout()
        p_lay.setSpacing(8)

        lbl_prof = QLabel("Sample Format Profile:")
        lbl_prof.setStyleSheet("font-weight: 700; color: #374151;")
        self.cmb_profiles = QComboBox()
        self.cmb_profiles.setMinimumWidth(210)
        self.cmb_profiles.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Fixed)

        self.btn_learn_samples = QPushButton("Learn From Samples...")
        self.btn_auto_match = QPushButton("Auto-Match Format")
        self.btn_check_profile = QPushButton("Check Against Profile")

        self.lbl_match_status = QLabel("No profile active")
        self.lbl_match_status.setObjectName("appSubtitle")
        self.lbl_match_status.setWordWrap(True)

        p_lay.addWidget(lbl_prof)
        p_lay.addWidget(self.cmb_profiles)
        p_lay.addWidget(self.btn_learn_samples)
        p_lay.addWidget(self.btn_auto_match)
        p_lay.addWidget(self.btn_check_profile)
        p_lay.addWidget(self.lbl_match_status, 1)

        self.lbl_profile_preview = QLabel("Profile Preview: Select or learn a format profile to inspect required structure and word bounds.")
        self.lbl_profile_preview.setObjectName("appSubtitle")
        self.lbl_profile_preview.setWordWrap(True)

        p_outer.addLayout(p_lay)
        p_outer.addWidget(self.lbl_profile_preview)
        main_layout.addWidget(profile_card)

        # Keep specialist controls out of the way until explicitly requested.
        self.chk_safe_fixes.setVisible(False)
        engine_scroll.setVisible(False)
        profile_card.setVisible(False)
        def toggle_advanced_settings(visible: bool):
            engine_scroll.setVisible(visible)
            profile_card.setVisible(visible)
            self.chk_safe_fixes.setVisible(visible)
            self.btn_advanced.setText("⚙ Hide Advanced Settings" if visible else "⚙ Advanced Settings")
        self.btn_advanced.toggled.connect(toggle_advanced_settings)

        # Progress bar for background tasks
        self.progress_bar = QProgressBar()
        self.progress_bar.setRange(0, 100)
        self.progress_bar.setValue(0)
        self.progress_bar.setFormat("Idle")
        self.progress_bar.setVisible(False)
        main_layout.addWidget(self.progress_bar)

        # 2. Side-by-Side Paper Splitter
        splitter = QSplitter(Qt.Horizontal)
        splitter.setHandleWidth(8)
        splitter.setChildrenCollapsible(False)
        splitter.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)

        left_card = QFrame()
        left_card.setObjectName("paneCard")
        left_card.setMinimumWidth(340)
        l_lay = QVBoxLayout(left_card)
        l_lay.setContentsMargins(12, 12, 12, 12)
        lbl_left = QLabel("ORIGINAL PAPER (READ-ONLY — UNTOUCHED)")
        lbl_left.setObjectName("sectionTitle")
        self.txt_orig = QTextEdit()
        self.txt_orig.setReadOnly(True)
        self.txt_orig.setLineWrapMode(QTextEdit.WidgetWidth)
        self.txt_orig.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        l_lay.addWidget(lbl_left)
        l_lay.addWidget(self.txt_orig)

        right_card = QFrame()
        right_card.setObjectName("paneCard")
        right_card.setMinimumWidth(340)
        r_lay = QVBoxLayout(right_card)
        r_lay.setContentsMargins(12, 12, 12, 12)
        lbl_right = QLabel("REVIEWED COPY (LIVE SIDE-BY-SIDE)")
        lbl_right.setObjectName("sectionTitle")
        self.txt_new = QTextEdit()
        self.txt_new.setReadOnly(True)
        self.txt_new.setLineWrapMode(QTextEdit.WidgetWidth)
        self.txt_new.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        r_lay.addWidget(lbl_right)
        self.txt_new.setObjectName("reviewedPreview")
        r_lay.addWidget(self.txt_new)

        # Keep both document previews aligned while the reviewer scrolls either pane.
        self._syncing_preview_scroll = False
        self.txt_orig.verticalScrollBar().valueChanged.connect(
            lambda value: self._sync_preview_scroll(self.txt_orig, self.txt_new, value)
        )
        self.txt_new.verticalScrollBar().valueChanged.connect(
            lambda value: self._sync_preview_scroll(self.txt_new, self.txt_orig, value)
        )

        splitter.addWidget(left_card)
        splitter.addWidget(right_card)
        splitter.setStretchFactor(0, 1)
        splitter.setStretchFactor(1, 1)
        main_layout.addWidget(splitter, 3)

        # 3. Bottom Review & Action Card
        inspector = QFrame()
        inspector.setObjectName("inspectorCard")
        inspector.setMinimumHeight(225)
        bottom = QHBoxLayout(inspector)
        bottom.setContentsMargins(12, 12, 12, 12)
        bottom.setSpacing(14)

        list_col = QVBoxLayout()
        list_header_row = QHBoxLayout()
        lbl_list = QLabel("DETECTED ISSUES (CLICK TO JUMP DIRECTLY)")
        lbl_list.setObjectName("sectionTitle")
        self.cmb_filter = QComboBox()
        self.cmb_filter.addItem("All Issues", "all")
        self.cmb_filter.addItem("Pending Only", "pending")
        self.cmb_filter.addItem("Resolved Only", "resolved")
        self.cmb_filter.addItem("Profile Checks Only", "profile")
        self.btn_prev_issue = QPushButton("Prev")
        self.btn_next_issue = QPushButton("Next")
        list_header_row.addWidget(lbl_list, 1)
        list_header_row.addWidget(self.cmb_filter)
        list_header_row.addWidget(self.btn_prev_issue)
        list_header_row.addWidget(self.btn_next_issue)

        self.error_list = QListWidget()
        self.error_list.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        list_col.addLayout(list_header_row)
        list_col.addWidget(self.error_list)
        bottom.addLayout(list_col, 3)

        ctrl_col = QVBoxLayout()
        ctrl_col.setSpacing(8)
        lbl_ctrl = QLabel("REVIEW & VERIFICATION")
        lbl_ctrl.setObjectName("sectionTitle")

        self.lbl_action_status = QLabel("Ready — click 'Open Document' to begin.")
        self.lbl_action_status.setObjectName("actionBanner")
        self.lbl_action_status.setWordWrap(True)

        self.lbl_err_detail = QLabel("Click any detected issue to jump directly to the error spot in the paper.")
        self.lbl_err_detail.setObjectName("detailBox")
        self.lbl_err_detail.setWordWrap(True)
        self.lbl_err_detail.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)

        confirm_row = QHBoxLayout()
        self.btn_confirm_prob = QPushButton("Confirm Probable Value")
        self.btn_confirm_prob.setObjectName("confirmBtn")
        self.btn_confirm_prob.setEnabled(False)
        self.btn_confirm_high = QPushButton("Confirm All High-Confidence")
        confirm_row.addWidget(self.btn_confirm_prob, 1)
        confirm_row.addWidget(self.btn_confirm_high, 1)

        manual_row = QHBoxLayout()
        self.edit_manual = QLineEdit()
        self.edit_manual.setPlaceholderText("Type manual correction...")
        self.edit_manual.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.btn_apply_manual = QPushButton("Apply Manual Value")
        self.btn_ignore = QPushButton("Keep Original")
        manual_row.addWidget(self.edit_manual, 2)
        manual_row.addWidget(self.btn_apply_manual)
        manual_row.addWidget(self.btn_ignore)

        ctrl_col.addWidget(lbl_ctrl)
        ctrl_col.addWidget(self.lbl_action_status)
        ctrl_col.addWidget(self.lbl_err_detail, 1)
        ctrl_col.addLayout(confirm_row)
        ctrl_col.addLayout(manual_row)
        bottom.addLayout(ctrl_col, 3)

        main_layout.addWidget(inspector, 2)

        # Signals
        self.btn_open.clicked.connect(self.open_file)
        self.btn_save.clicked.connect(self.save_copy)
        self.btn_learn_samples.clicked.connect(self.learn_from_samples)
        self.btn_auto_match.clicked.connect(self.auto_match_profile)
        self.btn_check_profile.clicked.connect(self.run_profile_check)
        self.cmb_profiles.currentIndexChanged.connect(self.on_profile_selected)
        self.cmb_filter.currentIndexChanged.connect(self.refresh_views)
        self.btn_prev_issue.clicked.connect(self.select_prev_issue)
        self.btn_next_issue.clicked.connect(self.select_next_issue)
        self.error_list.currentRowChanged.connect(self.on_select_error)
        self.error_list.itemClicked.connect(self.on_item_clicked)
        self.btn_confirm_prob.clicked.connect(self.on_confirm_probable)
        self.btn_confirm_high.clicked.connect(self.on_confirm_all_high)
        self.btn_apply_manual.clicked.connect(self.on_apply_manual)
        self.btn_ignore.clicked.connect(self.on_ignore)

        self.reload_profiles()

    def _format_profile_preview(self, prof: dict | None) -> str:
        if not prof:
            return "Profile Preview: Select or learn a format profile to inspect required structure and word bounds."
        exts = ", ".join(prof.get("allowed_extensions", [])) or "any"
        struct = prof.get("structure", {})
        req_h = struct.get("required_headings", [])
        req_c = struct.get("required_columns", [])
        req_k = struct.get("required_json_keys", [])
        metrics = prof.get("metrics", {})
        min_w = metrics.get("min_words", 0)
        max_w = metrics.get("max_words", 0)

        parts = [f"Exts: [{exts}]", f"Words: {min_w}–{max_w}"]
        if req_h:
            parts.append(f"Req Headings ({len(req_h)}): {', '.join(req_h[:4])}")
        if req_c:
            parts.append(f"Req Columns ({len(req_c)}): {', '.join(req_c[:5])}")
        if req_k:
            parts.append(f"Req Keys ({len(req_k)}): {', '.join(req_k[:5])}")
        return "Profile Preview • " + "  |  ".join(parts)

    def _set_busy(self, busy: bool, status_text: str = "Working..."):
        controls = [
            self.btn_open,
            self.chk_safe_fixes,
            self.btn_learn_samples,
            self.btn_auto_match,
            self.btn_check_profile,
            self.cmb_profiles,
            self.cmb_filter,
            self.btn_prev_issue,
            self.btn_next_issue,
            self.btn_confirm_high,
            self.btn_apply_manual,
            self.btn_ignore,
        ]
        for ctl in controls:
            ctl.setEnabled(not busy)
        self.btn_save.setEnabled((not busy) and (self.session is not None))
        cur_err = self._current_error()
        self.btn_confirm_prob.setEnabled((not busy) and (cur_err is not None) and (cur_err.probable is not None))
        self.progress_bar.setVisible(busy)
        if busy:
            self.progress_bar.setRange(0, 0)
            self.progress_bar.setFormat(status_text)
            self.lbl_action_status.setText(status_text)
            QApplication.processEvents()
        else:
            self.progress_bar.setRange(0, 100)
            self.progress_bar.setValue(0)
            self.progress_bar.setFormat("Idle")

    def _clear_thread_refs(self):
        self._active_thread = None
        self._active_worker = None

    def _start_background_task(self, task_name: str, status_text: str, fn, *args, **kwargs):
        if self._active_thread is not None:
            try:
                if self._active_thread.isRunning():
                    self._active_thread.quit()
                    self._active_thread.wait(3000)
            except RuntimeError:
                pass
            self._clear_thread_refs()

        self._set_busy(True, status_text)
        thread = QThread(self)
        worker = TaskWorker(task_name, fn, *args, **kwargs)
        worker.moveToThread(thread)

        thread.started.connect(worker.run)
        worker.finished.connect(self._on_task_finished)
        worker.failed.connect(self._on_task_failed)
        worker.finished.connect(thread.quit)
        worker.failed.connect(thread.quit)
        worker.finished.connect(worker.deleteLater)
        worker.failed.connect(worker.deleteLater)
        thread.finished.connect(self._clear_thread_refs)
        thread.finished.connect(thread.deleteLater)

        self._active_thread = thread
        self._active_worker = worker
        thread.start()

    def _on_task_failed(self, task_name: str, error_msg: str):
        self._pending_after_match_check = False
        self._set_busy(False)
        self.lbl_action_status.setText(f"{task_name} failed: {error_msg}")
        QMessageBox.critical(self, "Error", error_msg)

    def _on_task_finished(self, task_name: str, payload: object):
        self._set_busy(False)

        if task_name == "open_file":
            path, blocks, errors = payload
            sess = DocumentSession(path, blocks)
            sess.errors = errors
            self.session = sess
            self.btn_save.setEnabled(True)
            self.lbl_info.setText(f"Paper: {path.name}  •  Original file remains untouched")
            self.refresh_views()
            if self.loaded_profiles:
                self._pending_after_match_check = True
                QTimer.singleShot(50, self.auto_match_profile)
            else:
                self.lbl_action_status.setText(f"Loaded '{path.name}' — {len(sess.errors)} issues found.")

        elif task_name == "re_run_engines":
            errors = payload
            if self.session:
                self.session.errors = errors
                self.refresh_views()
                if self.active_profile:
                    QTimer.singleShot(50, self.run_profile_check)
                else:
                    self.lbl_action_status.setText(f"Re-scanned with active engines — {len(self.session.errors)} issues.")

        elif task_name == "learn_samples":
            fmt_name, count, saved_path = payload
            self.reload_profiles(select_name=fmt_name)
            self.lbl_action_status.setText(f"Built profile '{fmt_name}' from {count} sample(s): {saved_path.name}")
            if self.session and self.active_profile:
                QTimer.singleShot(50, self.run_profile_check)

        elif task_name == "auto_match":
            res = payload
            self.last_match_info = res
            matched = res.get("matched_profile")
            conf = res.get("confidence", 0.0)
            warn = res.get("warning")
            should_run_check = self._pending_after_match_check
            self._pending_after_match_check = False

            if matched:
                self.reload_profiles(select_name=matched.get("format_name"))
                self.lbl_match_status.setText(f"Matched: {matched.get('format_name')} ({conf:.0%})")
            if warn:
                self.lbl_action_status.setText(f"Match Warning: {warn}")
                self.refresh_views()
                QMessageBox.warning(self, "Format Match Warning", warn)
            else:
                self.lbl_action_status.setText(f"Auto-matched '{matched.get('format_name')}' with {conf:.0%} confidence.")
                if should_run_check or self.session:
                    QTimer.singleShot(50, self.run_profile_check)
                else:
                    self.refresh_views()

        elif task_name == "profile_check":
            report = payload
            if self.session and self.active_profile:
                base_text = self.session.blocks[0].text if self.session.blocks else ""
                existing_non_profile = [
                    e for e in self.session.errors if not str(getattr(e, "err_type", "")).startswith("Profile:")
                ]
                adapted = [
                    ProfileIssueAdapter(f"PRF-{idx+1:03d}", issue, base_text)
                    for idx, issue in enumerate(report.get("issues", []))
                ]
                self.session.errors = existing_non_profile + adapted
                self.lbl_action_status.setText(
                    f"Checked against '{self.active_profile.get('format_name')}' — total {len(self.session.errors)} issues."
                )
                self.refresh_views()

    def reload_profiles(self, select_name: str | None = None):
        self.loaded_profiles = []
        self.cmb_profiles.blockSignals(True)
        self.cmb_profiles.clear()
        self.cmb_profiles.addItem("-- None (Engines Only) --", None)

        if self.profiles_dir.exists():
            for p in sorted(self.profiles_dir.glob("*_profile.json")):
                try:
                    data = json.loads(p.read_text(encoding="utf-8-sig"))
                    self.loaded_profiles.append(data)
                    self.cmb_profiles.addItem(f"{data.get('format_name', p.stem)} (v{data.get('version', '1.0')})", data)
                except Exception:
                    continue

        if select_name:
            for idx in range(1, self.cmb_profiles.count()):
                prof = self.cmb_profiles.itemData(idx)
                if prof and prof.get("format_name") == select_name:
                    self.cmb_profiles.setCurrentIndex(idx)
                    break
        self.cmb_profiles.blockSignals(False)
        self.on_profile_selected()

    def on_profile_selected(self):
        self.active_profile = self.cmb_profiles.currentData()
        preview_text = self._format_profile_preview(self.active_profile)
        self.lbl_profile_preview.setText(preview_text)
        self.cmb_profiles.setToolTip(preview_text)
        if self.active_profile:
            req_h = len(self.active_profile.get("structure", {}).get("required_headings", []))
            req_c = len(self.active_profile.get("structure", {}).get("required_columns", []))
            self.lbl_match_status.setText(
                f"Active: {self.active_profile.get('format_name')} ({req_h} req headings, {req_c} req cols)"
            )
        else:
            self.lbl_match_status.setText("No profile active")

    def learn_from_samples(self):
        if self._active_thread is not None and self._active_thread.isRunning():
            self.lbl_action_status.setText("Another background task is already running. Please wait...")
            return
        exts = " ".join(f"*{e}" for e in sorted(SUPPORTED_EXTS))
        start_dir = str(Path(__file__).resolve().parent / "samples")
        files, _ = QFileDialog.getOpenFileNames(
            self, "Select Sample Format Document(s)", start_dir, f"Supported Files ({exts});;All Files (*.*)"
        )
        if not files:
            return
        fmt_name, ok = QInputDialog.getText(self, "Format Profile Name", "Enter format name (e.g., DRDO_Spec_V1):")
        if not ok or not fmt_name.strip():
            return

        clean_name = fmt_name.strip()
        sample_paths = [Path(f) for f in files]

        def _build():
            saved = build_format_profile(clean_name, sample_paths, self.profiles_dir)
            return (clean_name, len(sample_paths), saved)

        self._start_background_task(
            "learn_samples",
            f"Building format profile '{clean_name}' from {len(sample_paths)} sample(s)...",
            _build,
        )

    def auto_match_profile(self):
        if not self.session:
            self.lbl_action_status.setText("Please load a file using 'Open Document' first.")
            return
        if not self.loaded_profiles:
            self.lbl_action_status.setText("No saved format profile found. Use 'Learn From Samples...' first.")
            return
        self._start_background_task(
            "auto_match",
            f"Matching '{self.session.source_path.name}' against {len(self.loaded_profiles)} profile(s)...",
            match_format_profile,
            self.session.source_path,
            self.loaded_profiles,
        )

    def run_profile_check(self):
        if not self.session:
            self.lbl_action_status.setText("Please load a file using 'Open Document' first.")
            return
        if not self.active_profile:
            self.lbl_action_status.setText("Select a format profile or run 'Auto-Match Format'.")
            return
        self._start_background_task(
            "profile_check",
            f"Checking '{self.session.source_path.name}' against '{self.active_profile.get('format_name')}'...",
            inspect_against_profile,
            self.session.source_path,
            self.active_profile,
        )

    def _sync_preview_scroll(self, source: QTextEdit, target: QTextEdit, value: int) -> None:
        """Synchronize original and reviewed preview scroll positions."""
        if self._syncing_preview_scroll:
            return
        self._syncing_preview_scroll = True
        try:
            source_bar = source.verticalScrollBar()
            target_bar = target.verticalScrollBar()
            source_max = max(1, source_bar.maximum())
            target_max = target_bar.maximum()
            # Normalize the scroll position so panes remain aligned even if
            # reviewed text becomes slightly shorter/longer after corrections.
            ratio = max(0.0, min(1.0, value / source_max))
            target_bar.setValue(round(ratio * target_max))
        finally:
            self._syncing_preview_scroll = False

    def _apply_paper_spacing(self, editor: QTextEdit) -> None:
        doc = editor.document()
        cursor = QTextCursor(doc)
        cursor.select(QTextCursor.Document)
        b_fmt = QTextBlockFormat()
        b_fmt.setLineHeight(140.0, 1)
        b_fmt.setTopMargin(4.0)
        b_fmt.setBottomMargin(10.0)
        cursor.mergeBlockFormat(b_fmt)

    def _active_engine_set(self) -> set[str]:
        return {k for k, cb in self.engine_checks.items() if cb.isChecked()}

    def re_run_engines(self):
        if not self.session:
            return
        blocks = self.session.blocks
        active_set = self._active_engine_set()
        self._start_background_task(
            "re_run_engines",
            "Re-running verification engines...",
            run_all_engines,
            blocks,
            active_set,
        )

    def _require_selection(self):
        if not self.session:
            self.lbl_action_status.setText("Please load a file using 'Open Document' first.")
            return None
        err = self._current_error()
        if not err:
            self.lbl_action_status.setText("No issue is selected.")
            return None
        return err

    def open_file(self):
        if self._active_thread is not None and self._active_thread.isRunning():
            self.lbl_action_status.setText("Another background task is already running. Please wait...")
            return
        exts = " ".join(f"*{e}" for e in sorted(SUPPORTED_EXTS))
        start_dir = str(Path(__file__).resolve().parent / "samples")
        path_str, _ = QFileDialog.getOpenFileName(
            self, "Select Document", start_dir, f"Supported Files ({exts});;All Files (*.*)"
        )
        if not path_str:
            return
        path = Path(path_str)
        active_set = self._active_engine_set()

        def _load_and_scan():
            blocks = parse_file(path)
            errors = run_all_engines(blocks, active_set)
            return (path, blocks, errors)

        self._start_background_task(
            "open_file",
            f"Parsing and scanning '{path.name}'...",
            _load_and_scan,
        )

    def _compose_clean_paper(self, texts: list[str]) -> tuple[str, list[tuple[int, int]]]:
        parts: list[str] = []
        spans: list[tuple[int, int]] = []
        cursor = 0
        sep = "\n\n"
        for idx, body in enumerate(texts):
            start = cursor
            end = start + len(body)
            spans.append((start, end))
            parts.append(body)
            cursor = end + (len(sep) if idx < len(texts) - 1 else 0)
        return sep.join(parts), spans

    def _apply_highlights_and_jump(self, active_err=None):
        if not self.session:
            return
        orig_texts = [b.text for b in self.session.blocks]
        new_texts = self.session.rendered_blocks()

        orig_plain, orig_spans = self._compose_clean_paper(orig_texts)
        new_plain, new_spans = self._compose_clean_paper(new_texts)

        if self.txt_orig.toPlainText() != orig_plain:
            self.txt_orig.setPlainText(orig_plain)
            self._apply_paper_spacing(self.txt_orig)
        if self.txt_new.toPlainText() != new_plain:
            self.txt_new.setPlainText(new_plain)
            self._apply_paper_spacing(self.txt_new)

        # Keep the right pane a live, read-only rendering of all accepted edits.
        applied_count = sum(
            1 for item in self.session.errors
            if item.decision in ("confirmed", "manual") and item.final_text is not None
        )
        self.txt_orig.setToolTip("Original source preview. Read-only; source file is never modified.")
        self.txt_new.setToolTip(
            f"Live reviewed preview. {applied_count} accepted correction(s) shown. "
            "Use Save New Copy to export; the original remains untouched."
        )

        orig_sels: list[QTextEdit.ExtraSelection] = []
        new_sels: list[QTextEdit.ExtraSelection] = []

        def make_sel(doc, pos: int, length: int, bg_hex: str, fg_hex: str, underline: bool = False) -> QTextEdit.ExtraSelection:
            sel = QTextEdit.ExtraSelection()
            c = QTextCursor(doc)
            c.setPosition(pos)
            c.setPosition(min(pos + length, len(doc.toPlainText())), QTextCursor.KeepAnchor)
            sel.cursor = c
            fmt = QTextCharFormat()
            fmt.setBackground(QColor(bg_hex))
            fmt.setForeground(QColor(fg_hex))
            fmt.setFontWeight(700)
            if underline:
                fmt.setFontUnderline(True)
            sel.format = fmt
            return sel

        orig_doc = self.txt_orig.document()
        new_doc = self.txt_new.document()
        jump_orig_pos: int | None = None
        jump_new_pos: int | None = None

        for err in self.session.errors:
            is_selected = active_err is not None and err.error_id == active_err.error_id
            b_idx = err.block_idx
            if 0 <= b_idx < len(orig_spans):
                b_start, _ = orig_spans[b_idx]
                sub_orig = orig_plain[b_start:orig_spans[b_idx][1]]
                if err.original and err.original in sub_orig:
                    rel = sub_orig.index(err.original)
                    abs_pos = b_start + rel
                    if is_selected:
                        orig_sels.append(make_sel(orig_doc, abs_pos, len(err.original), "#FACC15", "#111827", True))
                        jump_orig_pos = abs_pos
                    else:
                        orig_sels.append(make_sel(orig_doc, abs_pos, len(err.original), "#FEE2E2", "#991B1B", False))

            if 0 <= b_idx < len(new_spans):
                nb_start, nb_end = new_spans[b_idx]
                sub_new = new_plain[nb_start:nb_end]
                target_new = err.final_text if err.decision in ("confirmed", "manual") and err.final_text is not None else err.original
                if target_new and target_new in sub_new:
                    n_rel = sub_new.index(target_new)
                    n_abs = nb_start + n_rel
                    if is_selected:
                        new_sels.append(make_sel(new_doc, n_abs, len(target_new), "#86EFAC", "#14532D", True))
                        jump_new_pos = n_abs
                    elif err.decision in ("confirmed", "manual"):
                        new_sels.append(make_sel(new_doc, n_abs, len(target_new), "#DCFCE7", "#166534", False))

        self.txt_orig.setExtraSelections(orig_sels)
        self.txt_new.setExtraSelections(new_sels)

        if jump_orig_pos is not None:
            c = self.txt_orig.textCursor()
            c.setPosition(jump_orig_pos)
            self.txt_orig.setTextCursor(c)
            self.txt_orig.ensureCursorVisible()
        elif active_err is not None and 0 <= active_err.block_idx < len(orig_spans):
            c = self.txt_orig.textCursor()
            c.setPosition(orig_spans[active_err.block_idx][0])
            self.txt_orig.setTextCursor(c)
            self.txt_orig.ensureCursorVisible()

        if jump_new_pos is not None:
            c = self.txt_new.textCursor()
            c.setPosition(jump_new_pos)
            self.txt_new.setTextCursor(c)
            self.txt_new.ensureCursorVisible()
        elif active_err is not None and 0 <= active_err.block_idx < len(new_spans):
            c = self.txt_new.textCursor()
            c.setPosition(new_spans[active_err.block_idx][0])
            self.txt_new.setTextCursor(c)
            self.txt_new.ensureCursorVisible()

    def _filtered_errors(self) -> list:
        if not self.session:
            return []
        mode = self.cmb_filter.currentData()
        if mode == "pending":
            return [e for e in self.session.errors if e.decision == "pending"]
        if mode == "resolved":
            return [e for e in self.session.errors if e.decision != "pending"]
        if mode == "profile":
            return [e for e in self.session.errors if str(getattr(e, "err_type", "")).startswith("Profile:")]
        return list(self.session.errors)

    def select_prev_issue(self):
        row = self.error_list.currentRow()
        if row > 0:
            self.error_list.setCurrentRow(row - 1)

    def select_next_issue(self):
        row = self.error_list.currentRow()
        if 0 <= row < self.error_list.count() - 1:
            self.error_list.setCurrentRow(row + 1)

    def refresh_views(self):
        if not self.session:
            return

        pending = sum(1 for e in self.session.errors if e.decision == "pending")
        resolved = len(self.session.errors) - pending
        self.badge_blocks.setText(f"Sections: {len(self.session.blocks)}")
        self.badge_pending.setText(f"Pending: {pending}")
        self.badge_resolved.setText(f"Resolved: {resolved}")

        status_icon = {
            "pending": "⏳",
            "confirmed": "✅",
            "manual": "✏️",
            "ignored": "⏭️",
        }

        self._visible_errors = self._filtered_errors()
        cur_row = self.error_list.currentRow()
        self.error_list.blockSignals(True)
        self.error_list.clear()
        for err in self._visible_errors:
            icon = status_icon.get(err.decision, "•")
            prob_tag = f"  →  {err.probable}" if err.probable else "  →  Review needed"
            issue_name = str(err.original).replace("\n", " ").strip()
            item = QListWidgetItem(
                f"{icon}  {issue_name}{prob_tag}\n{str(err.err_type).replace('_', ' ')}  •  {err.confidence}  •  {err.decision.title()}"
            )
            item.setToolTip("Select this issue to highlight it in both document panes and view its explanation.")
            self.error_list.addItem(item)
        self.error_list.blockSignals(False)

        if 0 <= cur_row < self.error_list.count():
            self.error_list.setCurrentRow(cur_row)
        elif self.error_list.count() > 0:
            self.error_list.setCurrentRow(0)
        self.on_select_error()

    def _current_error(self):
        row = self.error_list.currentRow()
        if not self.session or row < 0 or row >= len(self._visible_errors):
            return None
        return self._visible_errors[row]

    def on_item_clicked(self, _item: QListWidgetItem):
        self.on_select_error()

    def _issue_context_text(self, err) -> str:
        """Return a readable excerpt around the finding, not an internal parser location."""
        if not self.session or not self.session.blocks:
            return ""
        idx = getattr(err, "block_idx", -1)
        if not isinstance(idx, int) or idx < 0 or idx >= len(self.session.blocks):
            return ""
        text = str(self.session.blocks[idx].text or "").strip()
        if not text:
            return ""
        needle = str(getattr(err, "original", "") or "").strip()
        pos = text.casefold().find(needle.casefold()) if needle else -1
        if pos < 0:
            excerpt = text[:220]
        else:
            start = max(0, pos - 85)
            end = min(len(text), pos + len(needle) + 105)
            excerpt = ("…" if start else "") + text[start:end] + ("…" if end < len(text) else "")
        return excerpt

    def on_select_error(self):
        err = self._current_error()
        if not err:
            self.lbl_err_detail.setText("No issues detected or selected.")
            self.btn_confirm_prob.setEnabled(False)
            self._apply_highlights_and_jump(None)
            return
        prob_display = str(err.probable) if err.probable is not None else "Manual review required"
        context = self._issue_context_text(err)
        context_html = html.escape(context).replace("\n", " ")
        self.lbl_err_detail.setText(
            f"<b>{html.escape(str(err.error_id))}</b>  •  {html.escape(str(err.err_type).replace('_', ' '))}"
            f"  •  Severity: <b>{html.escape(str(err.confidence))}</b><br>"
            f"<b>Detected:</b> {html.escape(str(err.original))}<br>"
            f"<b>Suggested correction:</b> {html.escape(prob_display)}<br>"
            f"<b>Why this was flagged:</b> {html.escape(str(err.reason))}"
            + (f"<br><br><b>Document context:</b><br>{context_html}" if context_html else "")
        )
        self.btn_confirm_prob.setEnabled(err.probable is not None)
        self.edit_manual.setText(err.final_text if err.final_text is not None else (err.probable or str(err.original)))
        self._apply_highlights_and_jump(err)
        self.lbl_action_status.setText(f"Selected {err.error_id} — highlighted in the original and reviewed document.")

    def on_confirm_probable(self):
        err = self._require_selection()
        if not err or not self.session:
            return
        if isinstance(err, ProfileIssueAdapter):
            err.final_text = err.probable
            err.decision = "confirmed"
        else:
            self.session.confirm_probable(err.error_id)
        self.lbl_action_status.setText(f"Confirmed {err.error_id}: '{err.original}' → '{err.probable}'")
        self.refresh_views()

    def on_confirm_all_high(self):
        if not self.session:
            self.lbl_action_status.setText("Please load a file using 'Open Document' first.")
            return
        count = 0
        for err in self.session.errors:
            if err.decision == "pending" and err.confidence == "High" and err.probable is not None:
                if isinstance(err, ProfileIssueAdapter):
                    err.final_text = err.probable
                    err.decision = "confirmed"
                else:
                    self.session.confirm_probable(err.error_id)
                count += 1
        self.lbl_action_status.setText(f"Confirmed {count} high-confidence suggestions.")
        self.refresh_views()

    def on_apply_manual(self):
        err = self._require_selection()
        if not err or not self.session:
            return
        custom_val = self.edit_manual.text()
        if isinstance(err, ProfileIssueAdapter):
            err.final_text = custom_val
            err.decision = "manual"
        else:
            self.session.apply_manual(err.error_id, custom_val)
        self.lbl_action_status.setText(f"Manual edit applied on {err.error_id}: '{err.original}' → '{custom_val}'")
        self.refresh_views()

    def on_ignore(self):
        err = self._require_selection()
        if not err or not self.session:
            return
        if isinstance(err, ProfileIssueAdapter):
            err.final_text = None
            err.decision = "ignored"
        else:
            self.session.ignore_error(err.error_id)
        self.lbl_action_status.setText(f"Kept original on {err.error_id}: '{err.original}'")
        self.refresh_views()

    def save_copy(self):
        if not self.session:
            self.lbl_action_status.setText("Please open a file first.")
            return
        default_name = str(self.session.source_path.with_name(
            f"{self.session.source_path.stem}_reviewed{self.session.source_path.suffix}"
        ))
        out_str, _ = QFileDialog.getSaveFileName(self, "Save Reviewed Copy As", default_name)
        if not out_str:
            self.lbl_action_status.setText("Save cancelled.")
            return
        try:
            saved = save_new_copy(self.session, Path(out_str))
            audit_info = ""
            if self.active_profile:
                apply_safe = self.chk_safe_fixes.isChecked()
                prof_res = apply_safe_fixes_and_audit(
                    self.session.source_path,
                    self.active_profile,
                    Path(out_str).parent,
                    apply_safe_fixes=apply_safe,
                )
                fixes_applied = ", ".join(prof_res.get("applied_fixes", [])) or "none"
                audit_info = (
                    f"\nProfile audit log: {Path(prof_res['audit_file']).name}"
                    f"\nSafe auto-fixes applied: {fixes_applied}"
                )
            self.lbl_action_status.setText(f"Saved new copy: {saved.name}")
            QMessageBox.information(
                self,
                "Saved Non-Destructive Copy",
                f"New copy saved at:\n{saved}\n\nAudit log also generated alongside the copy.{audit_info}",
            )
        except Exception as exc:
            self.lbl_action_status.setText(f"Save failed: {exc}")
            QMessageBox.critical(self, "Save Failed", str(exc))

    def closeEvent(self, event):
        if self._active_thread is not None and self._active_thread.isRunning():
            self._active_thread.quit()
            self._active_thread.wait(2000)
        super().closeEvent(event)


if __name__ == "__main__":
    app = QApplication(sys.argv)
    app.setStyle("Fusion")
    app.setStyleSheet(APP_STYLESHEET)
    win = MainWindow()
    win.show()
    win.raise_()
    win.activateWindow()
    sys.exit(app.exec())