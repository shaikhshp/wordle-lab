"""Wordle Lab native desktop client by Sulaiman Shaikh."""

import csv
import json
import os
import signal
import sys
from collections import Counter
from datetime import date
from pathlib import Path

from PySide6.QtCore import QProcess, QSettings, QTimer, Qt
from PySide6.QtGui import QIcon
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QComboBox,
    QFileDialog,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QListWidget,
    QMainWindow,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QScrollArea,
    QSpinBox,
    QTabWidget,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
    QAbstractItemView,
)

from desktop_engine import ranked
from wordle_decisions import parse, position, branches
from wordle_dictionary import DICTIONARIES, DESCRIPTIONS
from game_data import ROOT, dataset, replay
from wordle_analyzer import feedback_tiles
from wordle_solver import ENGINE, normalize_feedback


def label(text="", role=""):
    obj = QLabel(text)
    obj.setTextFormat(Qt.PlainText)
    obj.setObjectName(role)
    obj.setWordWrap(True)
    return obj


def button(text, fn, role=""):
    obj = QPushButton(text)
    obj.setObjectName(role)
    obj.clicked.connect(lambda: fn())
    return obj


def field(hint, limit=500):
    obj = QLineEdit()
    obj.setPlaceholderText(hint)
    obj.setAccessibleName(hint)
    obj.setMaxLength(limit)
    obj.setClearButtonEnabled(True)
    return obj


def combo(options):
    obj = QComboBox()
    obj.addItems(options)
    return obj


def spin(value, low=0, high=100):
    obj = QSpinBox()
    obj.setRange(low, high)
    obj.setValue(value)
    return obj


def box(*items, horizontal=False, role=""):
    obj = QFrame()
    obj.setObjectName(role)
    layout = (QHBoxLayout if horizontal else QVBoxLayout)(obj)
    margin = 18 if role == "panel" else 0
    layout.setContentsMargins(margin, margin, margin, margin)
    layout.setSpacing(10)
    for x in items:
        if x is None:
            layout.addStretch()
        else:
            layout.addWidget(x)
    return obj


def row(*items):
    return box(*items, horizontal=True)


def panel(*items):
    return box(*items, role="panel")


def table(headers):
    obj = QTableWidget(0, len(headers))
    obj.setHorizontalHeaderLabels(headers)
    obj.setEditTriggers(QAbstractItemView.NoEditTriggers)
    obj.setSelectionBehavior(QAbstractItemView.SelectRows)
    obj.setSelectionMode(QAbstractItemView.SingleSelection)
    obj.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
    obj.setShowGrid(False)
    obj.setMinimumHeight(175)
    return obj


def fill(obj, rows):
    obj.setRowCount(len(rows))
    for i, r in enumerate(rows):
        for j, v in enumerate(r):
            obj.setItem(i, j, QTableWidgetItem(str(v)))


def fmt(v):
    return "—" if v is None else f"{v:.1f}"


def clue_text(moves):
    return ",".join(g + ":" + t for g, t in moves)


def paint_tiles(tiles, word, pattern):
    for i, b in enumerate(tiles):
        letter = word.upper().ljust(5, "·")[i]
        mark = pattern[i]
        b.setObjectName(mark)
        b.setText(letter + "\n" + "−↔✓"["BYG".index(mark)])
        b.setAccessibleName(f"Position {i + 1}, {letter}, {mark}")
        b.style().unpolish(b)
        b.style().polish(b)


def game_key(g):
    return g["mode"], g.get("dictionary", "auto"), g["text"], g["date"]


def style(light, contrast):
    bg, surface, border, ink, dim, accent, button_text = (
        ("#eff1f5", "#ffffff", "#ccd0da", "#363849", "#585b70", "#086962", "#ffffff")
        if light
        else (
            "#1e1e2e",
            "#252538",
            "#45475a",
            "#cdd6f4",
            "#a6adc8",
            "#94e2d5",
            "#11111b",
        )
    )
    return f"""
    QWidget {{color:{ink};font-size:14px;}}
    QMainWindow,QScrollArea,QTabWidget::pane {{background:{bg};border:none;}}
    QFrame#panel {{background:{surface};border:1px solid {border};border-radius:16px;}}
    QLabel#title,QLabel#brand {{font-family:Georgia,serif;font-size:31px;}}
    QLabel#brand {{font-weight:bold;font-size:25px;}}
    QLabel#word {{color:{accent};font-family:monospace;font-size:36px;letter-spacing:5px;font-weight:bold;}}
    QLabel#sub {{font-size:13px;color:{dim};}}
    QLabel#tag {{color:{accent};font-size:13px;letter-spacing:1px;font-weight:bold;}}
    QTabBar::tab,QPushButton,QComboBox,QSpinBox,QLineEdit,QListWidget,QPlainTextEdit,QTableWidget {{
      background:{bg};border-radius:8px;border:1px solid {border};padding:9px;selection-background-color:{border};selection-color:{ink};}}
    QTabBar::tab {{margin-right:4px;padding:10px 16px;}}
    QTabBar::tab:selected,QPushButton#primary {{background:{accent};color:{button_text};font-weight:bold;}}
    QPushButton:hover,QLineEdit:focus,QPushButton:focus {{border:1px solid {accent};}}
    QPushButton:disabled {{color:{dim};}}
    QHeaderView::section {{background:{surface};color:{dim};border:none;padding:6px;}}
    QTableView::item:selected,QListWidget::item:selected {{background:{border};color:{ink};}}
    QPushButton#B,QPushButton#Y,QPushButton#G {{font:bold 17px monospace;min-height:38px;background:{border};}}
    QPushButton#Y {{background:{"#fab387" if contrast else "#f9e2af"};color:#1e1e2e;}}
    QPushButton#G {{background:{"#89b4fa" if contrast else "#a6e3a1"};color:#1e1e2e;}}
    QPushButton#reviewMove {{padding:3px;background:transparent;border:1px solid transparent;}}
    QPushButton#reviewMove:checked,QPushButton#reviewMove:hover,QPushButton#reviewMove:focus {{border:1px solid {accent};background:{bg};}}
    QLabel[mark] {{font:bold 15px monospace;border-radius:5px;background:{border};color:{ink};}}
    QLabel[mark="Y"] {{background:{"#fab387" if contrast else "#f9e2af"};color:#1e1e2e;}}
    QLabel[mark="G"] {{background:{"#89b4fa" if contrast else "#a6e3a1"};color:#1e1e2e;}}
    QComboBox QAbstractItemView,QMessageBox {{background:{surface};color:{ink};}}
    """


class Window(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("Wordle Lab")
        icon = QIcon(str(ROOT / "web/public/recap.svg"))
        self.setWindowIcon(icon)
        logo = label()
        logo.setPixmap(icon.pixmap(48, 48))
        self.resize(1110, 850)
        self.prefs = QSettings("Sulaiman Shaikh", "Wordle Lab")
        self.data = dataset()
        self.games = json.loads(self.prefs.value("games", "[]"))
        self.moves = parse(self.prefs.value("moves", ""))
        self.edit = None
        self.mode = combo(["Normal", "Hard"])
        self.mode.setCurrentIndex(self.prefs.value("mode", 0, type=int))
        self.dictionary = combo(list(DICTIONARIES.values()))
        self.dictionary.setAccessibleName("Dictionary")
        self.dictionary.setCurrentText(
            DICTIONARIES.get(self.prefs.value("dictionary", "auto"), "Automatic")
        )
        self.dictionary_label = label("Dictionary", "sub")
        self.dictionary_hint = label("", "sub")
        self.previews = {}
        self.tabs = QTabWidget()
        self.process = None
        self.status = label("Ready", "sub")
        self.stop = button("Stop", self.cancel)
        self.stop.hide()
        self.clock = QTimer(self)
        self.clock.timeout.connect(self.tick)
        self.settings_page = self.settings()
        self.theme()
        for name, widget in [
            ("Assistant", self.assistant()),
            ("Starters", self.starters()),
            ("Solver", self.solver()),
            ("Review", self.review()),
            ("History", self.history()),
            ("Settings", self.settings_page),
        ]:
            scroll = QScrollArea()
            scroll.setWidgetResizable(True)
            scroll.setWidget(widget)
            widget.setStyleSheet("QFrame#page{background:transparent}")
            widget.setObjectName("page")
            self.tabs.addTab(scroll, name)
        self.tabs.setMinimumSize(780, 500)
        main = box(
            row(
                logo,
                label("Wordle Lab", "brand"),
                None,
                self.dictionary_label,
                self.dictionary,
                label("Game mode", "sub"),
                self.mode,
            ),
            self.dictionary_hint,
            self.tabs,
            row(self.status, None, self.stop),
            label("Sulaiman Shaikh · Independent of the New York Times", "sub"),
        )
        main.layout().setContentsMargins(22, 16, 22, 16)
        main.layout().setStretch(2, 1)
        self.setCentralWidget(main)
        self.tabs.currentChanged.connect(self.page_changed)
        self.dictionary.currentIndexChanged.connect(self.mode_changed)
        self.mode.currentIndexChanged.connect(self.mode_changed)
        self.mode_changed()
        self.refresh_games()

    def current(self):
        return self.mode.currentText().lower()

    def dictionary_key(self):
        return list(DICTIONARIES)[self.dictionary.currentIndex()]

    def page_changed(self, index):
        for widget in [self.dictionary_label, self.dictionary, self.dictionary_hint]:
            widget.setVisible(index in (0, 2, 3))
        if index == 2:
            self.show_tree()
            self.show_path()
        else:
            self.stop_preview("tree")
            self.stop_preview("route")

    def mode_changed(self):
        self.prefs.setValue("dictionary", self.dictionary_key())
        self.dictionary_hint.setText(DESCRIPTIONS[self.dictionary_key()])
        self.prefs.setValue("mode", self.mode.currentIndex())
        self.refresh()
        self.tree = []
        self.page_changed(self.tabs.currentIndex())
        self.invalidate_review()

    def theme(self):
        self.setStyleSheet(style(self.light.isChecked(), self.contrast.isChecked()))

    def alert(self, message):
        QMessageBox.warning(self, "Wordle Lab", str(message))

    def tick(self):
        self.elapsed += 1
        self.status.setText(f"{self.action} · {self.elapsed}s")

    def cancel(self):
        if self.process:
            self.stopping = True
            pid = self.process.processId()
            if pid <= 0:
                # A starting worker gets its PID when QProcess emits started.
                return
            if os.name == "posix":
                try:
                    os.kill(pid, signal.SIGINT)
                except ProcessLookupError:
                    pass
            else:
                self.process.kill()

    def stop_preview(self, slot):
        previous = self.previews.pop(slot, None)
        if previous:
            previous.kill()
            previous.waitForFinished(1000)
            previous.deleteLater()

    def preview(self, slot, args, ready, error_label):
        # Editing a replay target must never overwrite a newer tree or block
        # the user's independently running exact search.
        self.stop_preview(slot)
        proc = QProcess(self)
        self.previews[slot] = proc
        proc.setWorkingDirectory(str(ROOT))

        def finished(code):
            if self.previews.get(slot) is not proc:
                return
            self.previews.pop(slot)
            proc.deleteLater()
            if code:
                error_label.setText(
                    bytes(proc.readAllStandardError())
                    .decode(errors="replace")
                    .strip()[-350:]
                    or "Could not calculate this position."
                )
                return
            ready(json.loads(bytes(proc.readAllStandardOutput())))

        proc.finished.connect(lambda code, _: finished(code))
        proc.errorOccurred.connect(
            lambda e: finished(1) if e == QProcess.FailedToStart else None
        )
        proc.start(sys.executable, ["desktop_engine.py", *args])

    def closeEvent(self, event):
        if self.process:
            event.ignore()
            self.alert("Stop the current calculation before closing.")
        else:
            for slot in list(self.previews):
                self.stop_preview(slot)
            super().closeEvent(event)

    def launch(self, title, program, args, callback=None):
        if self.process:
            self.alert("Finish or stop the current task first.")
            return
        proc = QProcess(self)
        self.process = proc
        self.action = title
        self.stopping = False
        self.elapsed = 0
        self.status.setText(title)
        self.clock.start(1000)
        self.stop.show()
        proc.setWorkingDirectory(str(ROOT))
        self.log.clear()

        def messages():
            msg = bytes(proc.readAllStandardError()).decode(errors="replace").strip()
            if msg:
                self.log.appendPlainText(msg)

        def done(code):
            if self.process is not proc:
                return
            messages()
            out = bytes(proc.readAllStandardOutput()).decode(errors="replace").strip()
            self.clock.stop()
            self.stop.hide()
            self.process = None
            proc.deleteLater()
            if self.stopping:
                self.status.setText("Stopped")
            elif code:
                self.status.setText("Task failed")
                self.alert(
                    self.log.toPlainText()[-700:] or "Could not start the process."
                )
            else:
                self.status.setText(title + f" · finished in {self.elapsed}s")
                if callback:
                    try:
                        callback(json.loads(out))
                    except (ValueError, KeyError, TypeError) as e:
                        self.alert(e)
                else:
                    self.log.appendPlainText(out)

        proc.readyReadStandardError.connect(messages)
        proc.started.connect(lambda: self.cancel() if self.stopping else None)
        proc.finished.connect(lambda code, _: done(code))
        proc.errorOccurred.connect(
            lambda e: done(1) if e == QProcess.FailedToStart else None
        )
        proc.start(str(program), args)

    def rust(self, title, args, callback=None):
        from wordle_solver import newest_source_mtime

        if not ENGINE.exists() or ENGINE.stat().st_mtime < newest_source_mtime():
            self.launch(
                "Compile Rust",
                sys.executable,
                ["desktop_engine.py", "compile", "normal", ""],
                lambda _: self.launch(title, ENGINE, args, callback),
            )
        else:
            self.launch(title, ENGINE, args, callback)

    def assistant(self):
        self.played = QListWidget()
        self.played.setMinimumHeight(125)
        self.played.itemClicked.connect(self.edit_move)
        self.guess = field("Five-letter guess", 5)
        self.marks = field("Feedback or emoji", 20)
        self.marks.setText("BBBBB")
        self.tiles = [button("", lambda i=i: self.cycle(i)) for i in range(5)]
        self.guess.textChanged.connect(self.draw)
        self.marks.textChanged.connect(self.draw)
        self.guess.returnPressed.connect(self.submit)
        self.marks.returnPressed.connect(self.submit)
        self.submit_btn = button("Add clue", self.submit, "primary")
        self.paste = field("tarse:BYYBB,brond:BYBBB")
        self.error = label()
        self.pick = label("", "word")
        self.explanation = label()
        self.use = button(
            "Use suggestion", lambda: self.guess.setText(self.pick.text()), "primary"
        )
        self.exact = button("Run exact search", self.search)
        self.budget = combo(["10 seconds", "60 seconds", "Unlimited", "Heuristic only"])
        self.more = button("Compare one-turn picks", self.alternatives)
        self.options = label()
        self.reveal = QCheckBox("Show candidates")
        self.pool = QPlainTextEdit()
        self.pool.setReadOnly(True)
        self.pool.setMaximumHeight(120)
        self.reveal.toggled.connect(self.pool.setVisible)
        self.draw()
        left = panel(
            label("Your clues · select to edit", "tag"),
            self.played,
            row(self.guess, self.marks),
            row(*self.tiles),
            label("Tap letters to cycle   − absent   ↔ misplaced   ✓ correct", "sub"),
            row(
                self.submit_btn,
                button("Undo", lambda: self.commit(self.moves[:-1])),
                button("Reset", lambda: self.commit([])),
            ),
            self.error,
            row(self.paste, button("Import", self.import_moves)),
            button("Review this game", self.transfer),
        )
        right = panel(
            label("RECOMMENDATION", "tag"),
            self.pick,
            self.explanation,
            self.use,
            row(self.budget, self.exact),
            self.more,
            self.options,
            self.reveal,
            self.pool,
            None,
        )
        return box(label("Plan your next guess", "title"), row(left, right), None)

    def edit_move(self, item):
        self.edit = self.played.row(item)
        g, t = self.moves[self.edit]
        self.guess.setText(g.upper())
        self.marks.setText(t)
        self.submit_btn.setText(f"Save turn {self.edit + 1}")

    def draw(self):
        try:
            p = normalize_feedback(self.marks.text())
        except ValueError:
            p = "BBBBB"
        paint_tiles(self.tiles, self.guess.text(), p)

    def cycle(self, i):
        p = "".join(b.objectName() for b in self.tiles)
        self.marks.setText(p[:i] + "YGB"["BYG".index(p[i])] + p[i + 1 :])

    def submit(self):
        try:
            t = normalize_feedback(self.marks.text())
        except ValueError as e:
            self.error.setText(str(e))
            return
        moves = self.moves.copy()
        entry = (self.guess.text().lower().strip(), t)
        if self.edit is None:
            moves.append(entry)
        else:
            moves[self.edit] = entry
        self.commit(moves)

    def import_moves(self):
        try:
            self.commit(parse(self.paste.text()))
        except ValueError as e:
            self.error.setText(str(e))

    def commit(self, moves):
        try:
            position(self.data, self.current(), moves, self.dictionary_key())
        except ValueError as e:
            self.error.setText(str(e))
            return
        self.moves = moves
        self.prefs.setValue("moves", clue_text(moves))
        self.edit = None
        self.submit_btn.setText("Add clue")
        self.guess.clear()
        self.marks.setText("BBBBB")
        self.refresh()

    def refresh(self):
        self.stop_preview("assistant")
        self.played.clear()
        self.played.addItems(
            [
                f"{i + 1}     {g.upper()}       {t}"
                for i, (g, t) in enumerate(self.moves)
            ]
        )
        self.error.clear()
        self.options.clear()
        self.pick.clear()
        self.explanation.clear()
        self.pool.clear()
        self.use.setEnabled(False)
        self.exact.setEnabled(False)
        self.more.setEnabled(False)
        try:
            tier, pool, node, solved = position(
                self.data, self.current(), self.moves, self.dictionary_key()
            )
        except ValueError as e:
            self.error.setText(str(e))
            return
        self.reveal.setChecked(not self.hidden.isChecked())
        self.pool.setVisible(self.reveal.isChecked())
        self.pool.setPlainText("   ".join(pool).upper() if not solved else "")
        self.info = f"{len(pool):,} {tier} candidate{'s' if len(pool) != 1 else ''} · {6 - len(self.moves)} turns left"
        if solved or len(self.moves) == 6:
            self.explanation.setText("Solved!" if solved else "Turn limit reached.")
            return
        self.more.setEnabled(True)
        if node:
            self.suggest(
                self.data["guesses"][node["best_guess"]],
                f"Saved optimal policy · {node['total_guesses'] / len(pool):.3f} expected · {node['worst_depth']} worst",
            )
        elif len(pool) == 1:
            self.suggest(pool[0], "Exact for this candidate set · one turn")
        else:
            self.explanation.setText(
                self.info + "\nChoose exact search or compare one-turn picks."
            )
            self.exact.setEnabled(True)
            dictionary = self.dictionary_key()
            if not self.moves and self.data["openings"][dictionary]:
                self.suggest(
                    self.data["openings"][dictionary][0], "One-turn pick · no guarantee"
                )
            elif dictionary not in ("auto", "legacy") or tier != "legacy":
                self.explanation.setText(self.info + "\nRanking legal guesses…")
                self.preview(
                    "assistant",
                    ["choices", self.current(), clue_text(self.moves), dictionary],
                    lambda rows: self.suggest(
                        rows[0]["guess"], "One-turn pick · no guarantee"
                    ),
                    self.explanation,
                )

    def suggest(self, g, why):
        self.pick.setText(g.upper() if g else "")
        self.use.setEnabled(bool(g))
        self.explanation.setText(self.info + "\n" + why)

    def alternatives(self):
        self.stop_preview("assistant")
        mode, moves, dictionary = self.current(), self.moves, self.dictionary_key()

        def show(rows):
            if (
                mode != self.current()
                or moves != self.moves
                or dictionary != self.dictionary_key()
            ):
                return
            self.options.setText(
                "Average left · worst case\n"
                + "\n".join(
                    f"{r['guess'].upper()}   {r['mean']:.2f}   ·   {r['worst']}"
                    for r in rows
                )
            )
            if not self.pick.text():
                self.suggest(rows[0]["guess"], "One-turn heuristic · no guarantee")

        self.launch(
            "Comparing moves",
            sys.executable,
            ["desktop_engine.py", "choices", mode, clue_text(moves), dictionary],
            show,
        )

    def search(self):
        self.stop_preview("assistant")
        mode, moves, dictionary = self.current(), self.moves, self.dictionary_key()
        option = self.budget.currentIndex()
        if option == 3:
            self.alternatives()
            return

        def show(result):
            if (
                mode != self.current()
                or moves != self.moves
                or dictionary != self.dictionary_key()
            ):
                return
            why = result.get("message") or ""
            if result.get("expected_remaining_guesses") is not None:
                why = f"Exact · {result['expected_remaining_guesses']:.3f} expected · {result['worst_remaining_depth']} worst"
            elif result.get("best_guess"):
                why = "Heuristic · " + why
            best = result.get("best_guess")
            if not best and self.pick.text():
                best = self.pick.text()
                why += " Showing a one-turn pick."
            self.suggest(best, why)

        if dictionary not in ("auto", "legacy"):
            self.launch(
                "Exact search",
                sys.executable,
                [
                    "desktop_engine.py",
                    "exact",
                    mode,
                    clue_text(moves),
                    dictionary,
                    str((10, 60, 0)[option]),
                ],
                show,
            )
            return
        args = [
            "suggest",
            "--mode",
            mode,
            "--history",
            clue_text(moves),
            "--policy",
            f"outputs/wordle-{mode}.policy.zst",
            "--jobs",
            str(self.jobs.value()),
            "--memory-gb",
            str(self.memory.value()),
            "--fallback-strategy",
            "exact" if option == 2 else "auto",
            "--fallback-timeout",
            str(10 if option == 0 else 60),
        ]
        self.rust("Exact search", args, show)

    def transfer(self):
        self.review_input.setText(clue_text(self.moves))
        self.solution.clear()
        self.tabs.setCurrentIndex(3)
        if self.moves:
            self.analyze()

    def starters(self):
        self.query = field("Search")
        self.include = field("Must include")
        self.exclude = field("Exclude")
        self.only = QCheckBox("Legacy only")
        self.unique = QCheckBox("No repeats")
        self.sort = combo(
            [
                "Score",
                "Entropy",
                "Mean left",
                "Worst left",
                "Coverage",
                "Position",
                "Unique",
                "Patterns",
            ]
        )
        self.ranks = table(["Word", "Score", "Bits", "Mean", "Worst"])
        self.ranks.cellClicked.connect(self.compare)
        self.page = 0
        self.pagination = label()
        self.compare_words = []
        self.detail = QPlainTextEdit()
        self.detail.setReadOnly(True)
        self.detail.setMinimumHeight(260)
        self.weights = []
        sliders = QGridLayout()
        for i, (name, value) in enumerate(
            zip(
                ["Entropy", "Mean cut", "Worst cut", "Coverage", "Position", "Unique"],
                [35, 35, 15, 8, 5, 2],
            )
        ):
            v = spin(int(self.prefs.value("weight" + str(i), value)))
            self.weights.append(v)
            sliders.addWidget(label(name), 0, i)
            sliders.addWidget(v, 1, i)
        widget = QWidget()
        widget.setLayout(sliders)
        for field_ in (self.query, self.include, self.exclude):
            field_.textChanged.connect(self.filter_ranks)
        self.only.toggled.connect(self.filter_ranks)
        self.unique.toggled.connect(self.filter_ranks)
        self.sort.currentIndexChanged.connect(self.filter_ranks)
        self.reweight()
        return box(
            label("Explore starters", "title"),
            label("14,855 guesses · 2,309 legacy answers", "sub"),
            row(
                self.query,
                self.include,
                self.exclude,
                self.only,
                self.unique,
                self.sort,
            ),
            row(
                panel(
                    self.ranks,
                    row(
                        button("Previous", lambda: self.paginate(-1)),
                        self.pagination,
                        button("Next", lambda: self.paginate(1)),
                        button("CSV", self.export_csv),
                    ),
                ),
                panel(
                    label("Select up to five words to compare", "tag"),
                    self.detail,
                    button("Clear comparison", self.clear_words),
                ),
            ),
            panel(
                row(
                    label("Score weights", "tag"),
                    None,
                    button("Reset", self.reset_weights),
                    button("Apply", self.reweight, "primary"),
                ),
                widget,
            ),
        )

    def reset_weights(self):
        for item, v in zip(self.weights, [35, 35, 15, 8, 5, 2]):
            item.setValue(v)
        self.reweight()

    def reweight(self):
        weights = [x.value() for x in self.weights]
        if not sum(weights):
            self.alert("At least one weight must be positive.")
            return
        for i, v in enumerate(weights):
            self.prefs.setValue("weight" + str(i), v)
        self.listing = ranked(self.data, weights)
        self.filter_ranks()
        self.describe()

    def filter_ranks(self):
        answers = set(self.data["answers"])
        q = self.query.text().lower()
        inc = set(self.include.text().lower())
        exc = set(self.exclude.text().lower())
        self.filtered = [
            r
            for r in self.listing
            if q in r[0]
            and inc.issubset(r[0])
            and exc.isdisjoint(r[0])
            and (not self.only.isChecked() or r[0] in answers)
            and (not self.unique.isChecked() or r[7] == 5)
        ]
        k = self.sort.currentIndex() + 1
        if k != 1:
            self.filtered.sort(key=lambda r: r[k], reverse=k not in (3, 4))
        self.page = 0
        self.paginate(0)

    def paginate(self, delta):
        n = len(self.filtered)
        self.page = max(0, min(self.page + delta, (n - 1) // 100))
        i = self.page * 100
        self.pagination.setText(f"{i + 1 if n else 0}–{min(n, i + 100)} of {n:,}")
        fill(
            self.ranks,
            [
                (r[0].upper(), f"{r[1]:.2f}", f"{r[2]:.3f}", f"{r[3]:.2f}", int(r[4]))
                for r in self.filtered[i : i + 100]
            ],
        )

    def compare(self, i, _):
        word = self.filtered[self.page * 100 + i][0]
        if word in self.compare_words:
            self.compare_words.remove(word)
        elif len(self.compare_words) < 5:
            self.compare_words.insert(0, word)
        else:
            self.alert("Remove a selected word to compare another.")
            return
        self.describe()

    def clear_words(self):
        self.compare_words.clear()
        self.describe()

    def describe(self):
        answers = self.data["answers"]
        lines = []
        for word in self.compare_words:
            index, r = next(
                (j, r) for j, r in enumerate(self.listing, 1) if r[0] == word
            )
            buckets = Counter(feedback_tiles(word, a) for a in answers)
            lines.append(
                f"#{index}   {word.upper()}   ·   {r[1]:.2f}/100\n{r[2]:.3f} bits · {r[3]:.2f} mean · {r[4]:.0f} worst\nCoverage {r[5]:.1f}% · Position {r[6]:.1f}%\n{r[7]:.0f} distinct letters · {len(buckets)} patterns\nLargest groups   "
                + ", ".join(f"{k} {n}" for k, n in buckets.most_common(3))
            )
            lines.extend(
                f"{c.upper()}   {sum(c in a for a in answers) / len(answers):.1%} anywhere · {sum(c == a[i] for a in answers) / len(answers):.1%} here"
                for i, c in enumerate(word)
            )
            lines.append("")
        self.detail.setPlainText("\n".join(lines))

    def export_csv(self):
        path, _ = QFileDialog.getSaveFileName(
            self, "Export rankings", "starters.csv", "CSV (*.csv)"
        )
        if path:
            with open(path, "w", newline="") as f:
                writer = csv.writer(f)
                writer.writerow(
                    "word score entropy mean worst coverage position unique patterns".split()
                )
                writer.writerows(self.filtered)

    def solver(self):
        self.target = field("Target word", 5)
        self.target.setText("CIGAR")
        self.date = combo(["Past puzzle"] + list(reversed(self.data["dates"])))
        self.date.currentTextChanged.connect(
            lambda day: self.target.setText(self.data["dates"].get(day, "").upper())
        )
        self.target.textEdited.connect(self.clear_date)
        self.path = QListWidget()
        self.path.setMinimumHeight(165)
        self.path.itemClicked.connect(self.load_turn)
        self.target.textChanged.connect(self.show_path)
        self.other = label()
        self.strategy = label("", "tag")
        self.summary = label()
        self.branch = label("", "tag")
        self.branch_info = label()
        self.patterns = QListWidget()
        self.patterns.setMinimumHeight(112)
        self.patterns.setMaximumHeight(155)
        self.patterns.itemClicked.connect(self.choose_pattern)
        self.tree_tiles = [button("", lambda i=i: self.cycle_tree(i)) for i in range(5)]
        self.apply = button("Apply feedback", self.apply_tree, "primary")
        self.feedback_hint = label("", "sub")
        self.tree_history = label("", "sub")
        self.tile_editor = box(
            self.branch,
            row(*self.tree_tiles),
            label("Tap a letter to cycle   − absent   ↔ misplaced   ✓ correct", "sub"),
            row(self.apply, self.feedback_hint),
            label("Or select a feedback branch", "sub"),
            self.patterns,
        )
        self.tree = []
        self.route = []
        self.back = button("Back", lambda: self.set_tree(self.tree[:-1]))
        columns = row(
            panel(
                self.strategy,
                self.summary,
                label("Replay a solution", "tag"),
                row(self.target, self.date),
                label("Select a turn to explore", "sub"),
                self.path,
                self.other,
            ),
            panel(
                row(self.back, button("Root", lambda: self.set_tree([]))),
                self.tree_history,
                self.branch_info,
                self.tile_editor,
                button("Continue in Assistant", self.from_tree),
            ),
        )
        for col in range(2):
            columns.layout().setStretch(col, 1)
        return box(label("Explore the decision tree", "title"), columns)

    def clear_date(self):
        self.date.blockSignals(True)
        self.date.setCurrentIndex(0)
        self.date.blockSignals(False)

    def set_tree(self, moves):
        try:
            snapshot = position(
                self.data,
                self.current(),
                moves,
                self.dictionary_key(),
                include_pools=True,
            )
        except ValueError as error:
            self.feedback_hint.setText(str(error))
            return
        self.tree = moves
        self.show_tree(snapshot)

    def choose_pattern(self, item):
        self.apply_tree(item.text().split()[0])

    def apply_tree(self, marks=None):
        if self.tree_guess:
            self.set_tree(self.tree + [(self.tree_guess, marks or self.pattern)])

    def cycle_tree(self, i):
        self.pattern = (
            self.pattern[:i]
            + "YGB"["BYG".index(self.pattern[i])]
            + self.pattern[i + 1 :]
        )
        self.paint_tree()

    def paint_tree(self):
        paint_tiles(self.tree_tiles, self.tree_guess, self.pattern)
        self.feedback_hint.setText(
            f"{self.pattern} · {self.branch_list.get(self.pattern, 'No match')}"
        )

    def from_tree(self):
        if (
            self.moves
            and QMessageBox.question(
                self, "Replace clues", "Replace the current assistant clues?"
            )
            != QMessageBox.Yes
        ):
            return
        self.commit(self.tree.copy())
        self.tabs.setCurrentIndex(0)

    def show_tree(self, snapshot=None):
        self.stop_preview("tree")
        mode, dictionary = self.current(), self.dictionary_key()
        s = self.data["policies"][mode]["summary"]
        if dictionary in ("auto", "legacy"):
            self.strategy.setText("OPTIMAL POLICY · 2,309 LEGACY ANSWERS")
            self.summary.setText(
                f"{s['optimal_opener'].upper()}   ·   {s['expected_guesses']:.4f} mean   ·   {s['worst_case_guesses']} worst\nTurns 1–6     "
                + "   /   ".join(str(s["turn_histogram"][str(i)]) for i in range(1, 7))
            )
        else:
            self.strategy.setText("ONE-TURN STRATEGY")
            self.summary.setText(
                "Ranks legal moves using the current pool. A six-turn finish is not guaranteed."
            )
        tier, pool, node, solved, pools = snapshot or position(
            self.data, mode, self.tree, dictionary, include_pools=True
        )
        self.tree_guess = ""
        self.pattern = "BBBBB"
        self.back.setEnabled(bool(self.tree))
        self.tree_history.setText(
            "   ·   ".join(g.upper() + " " + t for g, t in self.tree)
        )
        self.tree_history.setVisible(bool(self.tree))
        self.patterns.clear()
        self.tile_editor.hide()
        if solved or len(self.tree) == 6:
            self.branch_info.setText(
                f"Solved in {len(self.tree)}/6"
                if solved
                else f"Turn limit reached · {len(pool)} candidates"
            )
            return
        info = f"Turn {len(self.tree) + 1}   ·   {len(pool):,} {tier} candidate" + (
            "s" if len(pool) != 1 else ""
        )

        def draw(guess, caption):
            self.tree_guess = guess
            self.branch.setText("FEEDBACK FOR " + guess.upper())
            self.branch_info.setText(info + "\n" + caption)
            self.branch_list = branches(self.data, dictionary, pools, guess)
            self.patterns.addItems(
                [f"{pattern}      {hint}" for pattern, hint in self.branch_list.items()]
            )
            self.paint_tree()
            self.tile_editor.show()

        if node:
            draw(
                self.data["guesses"][node["best_guess"]],
                f"Saved policy · {node['total_guesses'] / len(pool):.3f} expected · {node['worst_depth']} worst",
            )
        elif len(pool) == 1:
            draw(pool[0], "Forced finish")
        elif not self.tree and self.data["openings"][dictionary]:
            draw(self.data["openings"][dictionary][0], "One-turn pick")
        else:
            self.branch_info.setText(info + "\nRanking legal guesses…")
            self.preview(
                "tree",
                ["choices", mode, clue_text(self.tree), dictionary],
                lambda rows: draw(rows[0]["guess"], "One-turn pick"),
                self.branch_info,
            )

    def show_path(self):
        self.stop_preview("route")
        a = self.target.text().lower()
        mode, dictionary = self.current(), self.dictionary_key()
        self.path.clear()
        self.route = []
        if len(a) != 5:
            self.other.setText("Enter a five-letter solution or choose a date.")
            return

        def display(route):
            self.route = [tuple(step) for step in route]
            self.path.addItems(
                [
                    f"Turn {i}      {g.upper()}      {t}"
                    for i, (g, t) in enumerate(self.route, 1)
                ]
            )

        if dictionary in ("auto", "legacy") and a in self.data["answers"]:
            display(
                [(g, feedback_tiles(g, a)) for g, _, _ in replay(self.data, mode, a)]
            )
            other = replay(self.data, "hard" if mode == "normal" else "normal", a)
            self.other.setText(
                "Optimal policy · Other mode   "
                + " → ".join(g.upper() for g, _, _ in other)
            )
        elif self.tabs.currentIndex() == 2:
            self.other.setText("Replaying…")

            def ready(route):
                display(route)
                kind = "Fallback solver" if dictionary == "auto" else "One-turn solver"
                outcome = "Solved" if route[-1][1] == "GGGGG" else "Unsolved"
                self.other.setText(f"{kind} · {outcome} in {len(route)}/6")

            self.preview("route", ["simulate", mode, a, dictionary], ready, self.other)

    def load_turn(self, item):
        self.set_tree(self.route[: self.path.row(item)])

    def review(self):
        self.review_input = field("Enter guesses in order or WORD:TILES")
        self.solution = field("Optional answer", 5)
        self.review_input.returnPressed.connect(self.analyze)
        self.review_summary = label()
        self.review_summary.setWordWrap(False)
        self.review_save = button("Save game", self.save_game)
        self.boards = QGridLayout()
        self.boards.setContentsMargins(0, 0, 0, 0)
        self.boards.setSpacing(5)
        board_widget = QWidget()
        board_widget.setLayout(self.boards)
        self.board_caption = label("", "sub")
        self.review_title = label("", "tag")
        self.review_detail = label()
        self.review_picks = table(["#", "Guess", "Skill", "Avg left", "Worst"])
        self.review_picks.verticalHeader().hide()
        self.review_picks.horizontalHeader().setSectionResizeMode(0, QHeaderView.Fixed)
        self.review_picks.setColumnWidth(0, 35)
        self.review_picks.setSelectionMode(QAbstractItemView.NoSelection)
        self.review_picks.setFixedHeight(211)
        self.review_reveal = QCheckBox()
        self.review_answers = QPlainTextEdit()
        self.review_answers.setReadOnly(True)
        self.review_answers.setFixedHeight(92)
        self.review_reveal.toggled.connect(self.show_remaining)
        self.review_results = row(
            panel(
                label("Select a turn on either board", "tag"),
                board_widget,
                self.board_caption,
                None,
            ),
            panel(
                self.review_title,
                self.review_detail,
                label("Top one-turn guesses", "tag"),
                self.review_picks,
                self.review_reveal,
                self.review_answers,
                None,
            ),
        )
        for col in range(2):
            self.review_results.layout().setStretch(col, 1)
            self.boards.setColumnStretch(col, 1)
        self.review_input.textChanged.connect(self.invalidate_review)
        self.solution.textChanged.connect(self.invalidate_review)
        return box(
            label("Skill and luck", "title"),
            panel(
                row(
                    self.review_input,
                    self.solution,
                    button("Analyze", self.analyze, "primary"),
                ),
                label(
                    "Plain words assume a win on the final word. Supply the answer for a loss or enter clues for a partial game.",
                    "sub",
                ),
            ),
            row(self.review_summary, None, self.review_save),
            self.review_results,
            label(
                "Skill measures one-turn progress. Luck measures how favorable the clue was, with 50 neutral. A change of dictionary leaves luck unscored.",
                "sub",
            ),
            None,
        )

    def invalidate_review(self):
        self.report = None
        self.review_results.hide()
        self.review_save.hide()
        self.review_reveal.setChecked(False)
        self.review_answers.hide()
        self.review_answers.clear()
        self.review_picks.setRowCount(0)
        self.review_buttons = {}
        while self.boards.count():
            widget = self.boards.takeAt(0).widget()
            widget.hide()
            widget.deleteLater()
        self.review_summary.setText("Analyze a game to see the results.")

    def review_move(self, side, index, turn, title):
        word, marks = turn["guess"].upper(), turn["feedback"]
        move = button("", lambda: self.turn_detail(side, index), "reviewMove")
        move.setCheckable(True)
        move.setAccessibleName(f"{title} turn {index + 1}, {word}, {marks}")
        move.setFixedHeight(49)
        layout = QHBoxLayout(move)
        layout.setContentsMargins(6, 5, 6, 5)
        layout.setSpacing(4)
        number = label(str(index + 1), "sub")
        number.setFixedWidth(14)
        number.setAttribute(Qt.WA_TransparentForMouseEvents)
        layout.addWidget(number)
        for char, mark in zip(word, marks):
            tile = label(char + "\n" + "−↔✓"["BYG".index(mark)])
            tile.setWordWrap(False)
            tile.setProperty("mark", mark)
            tile.setAlignment(Qt.AlignCenter)
            tile.setAttribute(Qt.WA_TransparentForMouseEvents)
            layout.addWidget(tile, 1)
        self.review_buttons[(side, index)] = move
        return move

    def analyze(self):
        def inputs():
            return [
                self.current(),
                self.review_input.text().strip(),
                self.solution.text().strip(),
                self.dictionary_key(),
            ]

        args = inputs()
        if not args[1]:
            self.alert("Enter at least one guess.")
            return
        self.launch(
            "Analyzing",
            sys.executable,
            ["desktop_engine.py", "review", *args],
            lambda r: self.show_report(r) if inputs() == args else None,
        )

    def show_report(self, report):
        self.invalidate_review()
        self.report = report
        self.review_summary.setText(
            f"{report['outcome'].title()}   {len(report['turns'])}/6       Skill   {fmt(report['skill'])}       Luck   {fmt(report['luck'])}"
        )
        kind = report["solver_kind"]
        solver_title = {
            "optimal": "Optimal policy",
            "fallback": "Fallback solver",
            "one-turn": "One-turn solver",
            None: "Solver",
        }[kind]
        for col, (side, title) in enumerate(
            [("turns", "Your game"), ("solver_turns", solver_title)]
        ):
            turns = report[side]
            self.boards.addWidget(label(title, "tag"), 0, col)
            if not turns:
                self.boards.addWidget(
                    label("Enter a solution to see a replay.", "sub"), 1, col
                )
                continue
            outcome = (
                "Solved"
                if turns[-1]["feedback"] == "GGGGG"
                else "Unsolved"
                if len(turns) == 6
                else "In progress"
            )
            self.boards.addWidget(label(f"{len(turns)}/6 · {outcome}", "sub"), 1, col)
            for index, turn in enumerate(turns):
                self.boards.addWidget(
                    self.review_move(side, index, turn, title), index + 2, col
                )
        self.board_caption.setText(
            {
                "optimal": "The saved policy minimizes average turns. The table ranks immediate one-turn progress.",
                "fallback": "Outside the certified set, the solver follows the saved policy until a dictionary switch, then uses one-turn picks.",
                "one-turn": "The solver ranks one-turn picks for the selected dictionary. A six-turn finish is not guaranteed.",
                None: "You can still explore guesses and answers for each turn.",
            }[kind]
        )
        self.turn_detail("turns", 0)
        self.review_results.show()
        self.review_save.show()

    def turn_detail(self, side, index):
        for key, move in self.review_buttons.items():
            move.setChecked(key == (side, index))
        r = self.report[side][index]
        title = "Your game" if side == "turns" else "Solver"
        self.review_title.setText(
            f"{title} · Turn {index + 1} · {r['guess'].upper()} · {r['universe']}"
        )
        self.review_detail.setText(
            f"Skill {fmt(r['skill'])}    Luck {fmt(r['luck'])}    Candidates {r['before']:,} → {r['after']:,}\n"
            f"{r['expected_left']:.2f} average left · {r['worst_left']} worst\n{r['note']}"
        )
        fill(
            self.review_picks,
            [
                (
                    i,
                    c["guess"].upper() + (" ✓" if c["guess"] == r["guess"] else ""),
                    fmt(c["skill"]),
                    f"{c['expected_left']:.2f}",
                    c["worst_left"],
                )
                for i, c in enumerate(r["top_guesses"], 1)
            ],
        )
        self.review_reveal.setChecked(False)
        self.review_reveal.setEnabled(bool(r["remaining"]))
        self.review_reveal.setText(
            f"Remaining answers ({r['after']}) · {r['after_universe']} after {r['guess'].upper()}"
            if r["remaining"]
            else "Solved · No answers left to guess"
        )
        self.review_answers.setPlainText("   ".join(r["remaining"]).upper())

    def show_remaining(self, visible):
        self.review_answers.setVisible(visible)
        if visible:
            # Scroll after Qt has expanded the page to fit the answer list.
            QTimer.singleShot(0, self.scroll_to_answers)

    def scroll_to_answers(self):
        if self.review_answers.isVisible():
            bar = self.tabs.widget(3).verticalScrollBar()
            bar.setValue(bar.maximum())

    def save_game(self):
        if not self.report:
            self.alert("Analyze a game first.")
            return
        r = self.report
        game = {k: r[k] for k in ("mode", "dictionary", "outcome", "skill", "luck")}
        game.update(
            text=clue_text([(t["guess"], t["feedback"]) for t in r["turns"]]),
            answer=r["answer"] or "",
            count=len(r["turns"]),
            date=date.today().isoformat(),
        )
        self.games = [game] + [g for g in self.games if game_key(g) != game_key(game)]
        self.refresh_games()
        self.tabs.setCurrentIndex(4)

    def history(self):
        self.stats = label()
        self.game_list = table(
            [
                "Date",
                "Mode",
                "Dictionary",
                "Starter",
                "Outcome",
                "Turns",
                "Skill",
                "Luck",
            ]
        )
        self.game_list.horizontalHeader().setSectionResizeMode(
            2, QHeaderView.ResizeToContents
        )
        self.game_list.cellDoubleClicked.connect(self.reopen)
        return box(
            label("Your history", "title"),
            panel(
                self.stats,
                self.game_list,
                row(
                    button("Open", lambda: self.reopen(self.game_list.currentRow(), 0)),
                    button("Delete", self.remove),
                    None,
                    button("Import JSON", self.import_games),
                    button("Export JSON", self.export_games),
                ),
            ),
        )

    def refresh_games(self):
        self.prefs.setValue("games", json.dumps(self.games))
        fill(
            self.game_list,
            [
                (
                    g["date"],
                    g["mode"],
                    DICTIONARIES[g.get("dictionary", "auto")],
                    g["text"][:5].upper(),
                    g["outcome"],
                    g["count"],
                    fmt(g["skill"]),
                    fmt(g["luck"]),
                )
                for g in self.games
            ],
        )
        done = [g for g in self.games if g["outcome"] != "unfinished"]
        wins = [g for g in done if g["outcome"] == "solved"]

        def mean(items, k):
            v = [g[k] for g in items if g[k] is not None]
            return fmt(sum(v) / len(v)) if v else "—"

        distribution = Counter(g["count"] for g in wins)
        winrate = f"{len(wins) / len(done):.1%}" if done else "—"
        self.stats.setText(
            f"{len(done)} completed   ·   {winrate} wins   ·   {mean(wins, 'count')} turns per win   ·   Skill {mean(done, 'skill')}   ·   Luck {mean(done, 'luck')}\nTurns 1–6    "
            + "   /   ".join(str(distribution[i]) for i in range(1, 7))
            + "\n"
            + "      ".join(
                f"{m.title()}   {sum(g['mode'] == m for g in wins)} / {sum(g['mode'] == m for g in done)} wins"
                for m in ("normal", "hard")
            )
        )

    def reopen(self, i, _):
        if i < 0:
            return
        g = self.games[i]
        self.mode.setCurrentText(g["mode"].title())
        self.dictionary.setCurrentText(DICTIONARIES[g.get("dictionary", "auto")])
        self.review_input.setText(g["text"])
        self.solution.setText(g["answer"])
        self.tabs.setCurrentIndex(3)
        self.analyze()

    def remove(self):
        i = self.game_list.currentRow()
        if (
            i >= 0
            and QMessageBox.question(self, "History", "Delete this game?")
            == QMessageBox.Yes
        ):
            self.games.pop(i)
            self.refresh_games()

    def import_games(self):
        path, _ = QFileDialog.getOpenFileName(self, "Import games", "", "JSON (*.json)")
        if not path:
            return
        try:
            games = json.loads(Path(path).read_text(encoding="utf-8"))
            if not isinstance(games, list):
                raise ValueError()
            for g in games:
                date.fromisoformat(g["date"])
                if (
                    g["mode"] not in ("normal", "hard")
                    or g.get("dictionary", "auto") not in DICTIONARIES
                    or g["outcome"] not in ("solved", "lost", "unfinished")
                    or not isinstance(g["answer"], str)
                    or not 1 <= g["count"] <= 6
                    or len(parse(g["text"])) != g["count"]
                ):
                    raise ValueError()
                for k in ("skill", "luck"):
                    if g[k] is not None and not 0 <= g[k] <= 100:
                        raise ValueError()
            seen = {game_key(g) for g in self.games}
            self.games.extend(g for g in games if game_key(g) not in seen)
            self.refresh_games()
        except (OSError, TypeError, KeyError, ValueError, AttributeError):
            self.alert("Invalid game archive.")

    def export_games(self):
        path, _ = QFileDialog.getSaveFileName(
            self, "Export games", "wordle-lab.json", "JSON (*.json)"
        )
        if path:
            Path(path).write_text(json.dumps(self.games, indent=2), encoding="utf-8")

    def settings(self):
        self.light = QCheckBox("Light theme")
        self.contrast = QCheckBox("Blue and orange tiles")
        self.hidden = QCheckBox("Hide candidates by default")
        for key, b in [
            ("light", self.light),
            ("contrast", self.contrast),
            ("hidden", self.hidden),
        ]:
            b.setChecked(self.prefs.value(key, key == "hidden", type=bool))
            b.toggled.connect(lambda value, k=key: self.prefs.setValue(k, value))
            b.toggled.connect(self.theme)
        self.jobs = spin(int(self.prefs.value("jobs", 0)), 0, 256)
        self.memory = spin(int(self.prefs.value("memory", 2)), 1, 128)
        self.jobs.valueChanged.connect(lambda n: self.prefs.setValue("jobs", n))
        self.memory.valueChanged.connect(lambda n: self.prefs.setValue("memory", n))
        self.log = QPlainTextEdit()
        self.log.setReadOnly(True)
        self.log.setMaximumBlockCount(500)
        self.log.setMinimumHeight(120)
        about_icon = label()
        about_icon.setFixedSize(84, 72)
        about_icon.setPixmap(self.windowIcon().pixmap(72, 72))
        return box(
            label("Preferences and engine", "title"),
            panel(
                row(self.light, self.contrast, self.hidden),
                label(
                    f"{len(self.data['answers'])} legacy answers   ·   {len(self.data['guesses'])} guesses   ·   Archive through {max(self.data['dates'], default='—')}",
                    "sub",
                ),
            ),
            panel(
                row(
                    label("Threads (0 = auto)"),
                    self.jobs,
                    label("Cache budget (GB)"),
                    self.memory,
                ),
                label(
                    "Time choices apply to broader dictionaries and fallback searches. Off-policy legacy searches run until completion or Stop. Rebuild policy always uses legacy answers.",
                    "sub",
                ),
                row(
                    button(
                        "Prepare fallback", lambda: self.maintain("prepare-fallback")
                    ),
                    button("Verify policy", lambda: self.maintain("verify")),
                    button("Rebuild policy", lambda: self.maintain("build")),
                    button("Refresh archive", lambda: self.maintain("update")),
                ),
                self.log,
            ),
            panel(
                row(
                    about_icon,
                    box(
                        label("About Wordle Lab", "tag"),
                        label(
                            "AI assistance included debugging and generating parts of the interface code.",
                            "sub",
                        ),
                    ),
                ),
            ),
        )

    def maintain(self, task):
        mode = self.current()
        if (
            QMessageBox.question(
                self,
                "Engine task",
                f"Run {task} for {mode} mode? Generated files may change. Restart after updating data.",
            )
            != QMessageBox.Yes
        ):
            return
        if task == "update":
            self.launch(
                "Refreshing archive",
                sys.executable,
                ["update_word_lists.py", "--history-only"],
            )
            return
        args = [task, "--jobs", str(self.jobs.value())]
        if task != "prepare-fallback":
            args += ["--memory-gb", str(self.memory.value())]
        if task == "verify":
            self.launch(
                "Replay both policies",
                sys.executable,
                ["desktop_engine.py", "verify", mode, ""],
                lambda totals: self.log.appendPlainText(str(totals)),
            )
            return
        if task == "build":
            args += ["--mode", mode]
        self.rust(task, args)


if __name__ == "__main__":
    application = QApplication(sys.argv)
    app = Window()
    app.show()
    sys.exit(application.exec())
