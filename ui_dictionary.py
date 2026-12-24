import re
import html
import urllib.parse
from collections import OrderedDict

from PyQt6.QtCore import Qt, QThread, pyqtSignal
from PyQt6.QtGui import QFont
from PyQt6.QtWidgets import (
    QApplication, QWidget, QLabel, QFrame, QVBoxLayout, QHBoxLayout,
    QPushButton, QComboBox, QLineEdit, QTextBrowser
)

from utils import exclude_from_capture
from translator import MultiTranslator
from ocr_worker import OneShotOcrWorker
from ui_overlay import RegionSelector


class DictionaryWorker(QThread):
    result_ready = pyqtSignal(int, dict)
    error_occurred = pyqtSignal(int, str)

    def __init__(self, req_id: int, word: str, ocr_lang: str, translator: MultiTranslator):
        super().__init__()
        self.req_id = req_id
        self.word = word
        self.ocr_lang = ocr_lang
        self.translator = translator

    def run(self):
        self.setPriority(QThread.Priority.LowPriority)
        try:
            data = self.translator.lookup(self.word, self.ocr_lang)
            self.result_ready.emit(self.req_id, data)
        except Exception as e:
            self.error_occurred.emit(self.req_id, str(e))


class DictionaryWindow(QWidget):
    """Cửa sổ tra từ điển nổi: gõ từ, dán clipboard, hoặc quét 1 từ trên màn hình."""
    def __init__(self, get_ocr_lang_fn):
        super().__init__()
        self._get_ocr_lang = get_ocr_lang_fn
        self._drag_pos = None
        self._req_id = 0
        self._translator = MultiTranslator()
        self._cache: OrderedDict[str, dict] = OrderedDict()
        self._history: list[str] = []
        self._worker = None
        self._ocr_worker = None
        self._selector = None

        self.setWindowFlags(
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.Tool
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.resize(440, 420)

        outer = QVBoxLayout(self)
        outer.setContentsMargins(6, 6, 6, 6)

        self.frame = QFrame()
        self.frame.setObjectName("dictFrame")
        self.frame.setStyleSheet(
            """
            QFrame#dictFrame {
                background-color: rgba(24, 24, 30, 242);
                border: 1px solid rgba(255, 255, 255, 45);
                border-radius: 10px;
            }
            QLabel {
                color: #EAEAEA;
                font-family: "Segoe UI";
            }
            QLineEdit {
                background-color: #16161C;
                color: #FFFFFF;
                border: 1px solid #3E3E50;
                border-radius: 6px;
                padding: 6px 10px;
                font-size: 13px;
                font-family: "Segoe UI";
            }
            QLineEdit:focus { border-color: #00BFA5; }
            QPushButton {
                background-color: #2E2E3A;
                color: #EAEAEA;
                border: 1px solid #3E3E4E;
                border-radius: 6px;
                padding: 5px 9px;
                font-size: 12px;
                font-family: "Segoe UI";
            }
            QPushButton:hover { background-color: #3E3E4E; }
            QPushButton#btnSearch {
                background-color: #00897B;
                border-color: #00BFA5;
                color: #FFFFFF;
                font-weight: bold;
            }
            QPushButton#btnSearch:hover { background-color: #00A191; }
            QComboBox {
                background-color: #16161C;
                color: #CCCCCC;
                border: 1px solid #323242;
                border-radius: 5px;
                padding: 3px 8px;
                font-size: 11px;
                font-family: "Segoe UI";
            }
            QTextBrowser {
                background-color: #16161C;
                color: #EAEAEA;
                border: 1px solid #2E2E3C;
                border-radius: 8px;
                padding: 8px;
                font-family: "Segoe UI";
                font-size: 13px;
            }
            QScrollBar:vertical {
                background: rgba(255, 255, 255, 12);
                width: 8px;
                border-radius: 4px;
            }
            QScrollBar::handle:vertical {
                background: rgba(255, 255, 255, 95);
                min-height: 24px;
                border-radius: 4px;
            }
            QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical { height: 0px; }
            """
        )

        layout = QVBoxLayout(self.frame)
        layout.setContentsMargins(12, 10, 12, 12)
        layout.setSpacing(8)

        header = QHBoxLayout()
        title = QLabel("📖 Tra từ điển nhanh")
        title.setFont(QFont("Segoe UI", 11, QFont.Weight.Bold))
        btn_close = QPushButton("✕")
        btn_close.setFixedSize(26, 24)
        btn_close.clicked.connect(self.hide)
        header.addWidget(title)
        header.addStretch()
        header.addWidget(btn_close)
        layout.addLayout(header)

        search_row = QHBoxLayout()
        search_row.setSpacing(6)
        self.input_word = QLineEdit()
        self.input_word.setPlaceholderText("Nhập từ cần tra (Anh / Nhật / Trung / Hàn / Việt)...")
        self.input_word.returnPressed.connect(self.lookup_current_input)

        self.btn_search = QPushButton("Tra")
        self.btn_search.setObjectName("btnSearch")
        self.btn_search.clicked.connect(self.lookup_current_input)

        search_row.addWidget(self.input_word)
        search_row.addWidget(self.btn_search)
        layout.addLayout(search_row)

        tools_row = QHBoxLayout()
        tools_row.setSpacing(6)

        self.btn_paste = QPushButton("📋 Dán & Tra")
        self.btn_paste.setToolTip("Dán từ vừa copy và tra ngay")
        self.btn_paste.clicked.connect(self.paste_and_lookup)

        self.btn_scan_word = QPushButton("🎯 Quét 1 từ")
        self.btn_scan_word.setToolTip("Kéo chuột khoanh 1 từ trên màn hình để tra ngay")
        self.btn_scan_word.clicked.connect(self.scan_word_from_screen)

        self.history_combo = QComboBox()
        self.history_combo.addItem("Lịch sử tra từ...")
        self.history_combo.activated.connect(self.on_history_selected)

        tools_row.addWidget(self.btn_paste)
        tools_row.addWidget(self.btn_scan_word)
        tools_row.addWidget(self.history_combo, 1)
        layout.addLayout(tools_row)

        self.result_view = QTextBrowser()
        self.result_view.setOpenLinks(False)
        self.result_view.anchorClicked.connect(self.on_link_clicked)
        self.result_view.setHtml(
            "<p style='color:#9EA4B0;'>Nhập từ rồi nhấn <b>Enter</b>, bấm <b>📋 Dán &amp; Tra</b>, "
            "hoặc bấm <b>🎯 Quét 1 từ</b> để khoanh trực tiếp chữ trên màn hình.</p>"
        )
        layout.addWidget(self.result_view)

        outer.addWidget(self.frame)

    def showEvent(self, event):
        super().showEvent(event)
        exclude_from_capture(self)
        self.input_word.setFocus()
        self.input_word.selectAll()

    def lookup_current_input(self):
        self.lookup_word(self.input_word.text())

    def paste_and_lookup(self):
        clip = QApplication.clipboard().text().strip()
        if clip:
            first_line = clip.splitlines()[0].strip()[:120]
            self.input_word.setText(first_line)
            self.lookup_word(first_line)
        else:
            self.result_view.setHtml("<p style='color:#FFB74D;'>Clipboard hiện đang trống.</p>")

    def scan_word_from_screen(self):
        self._selector = RegionSelector()
        self._selector.region_selected.connect(self.on_word_region_selected)
        self._selector.show()

    def on_word_region_selected(self, region: dict):
        self.show()
        self.raise_()
        self.result_view.setHtml("<p style='color:#80CBC4;'>🔍 Đang đọc chữ từ màn hình...</p>")
        self._ocr_worker = OneShotOcrWorker(region, self._get_ocr_lang())
        self._ocr_worker.text_extracted.connect(self.on_word_extracted)
        self._ocr_worker.start()

    def on_word_extracted(self, text: str):
        if not text:
            self.result_view.setHtml(
                "<p style='color:#EF9A9A;'>Không nhận diện được chữ trong vùng vừa quét. Hãy khoanh rộng hơn một chút.</p>"
            )
            return
        self.input_word.setText(text)
        self.lookup_word(text)

    def on_history_selected(self, index: int):
        if index <= 0:
            return
        word = self.history_combo.itemText(index)
        self.input_word.setText(word)
        self.lookup_word(word)

    def on_link_clicked(self, url):
        target = url.toString()
        if target.startswith("lookup:"):
            word = urllib.parse.unquote(target[len("lookup:"):])
            self.input_word.setText(word)
            self.lookup_word(word)

    def _add_history(self, word: str):
        if word in self._history:
            self._history.remove(word)
        self._history.insert(0, word)
        self._history = self._history[:30]

        self.history_combo.blockSignals(True)
        self.history_combo.clear()
        self.history_combo.addItem("Lịch sử tra từ...")
        for w in self._history:
            self.history_combo.addItem(w)
        self.history_combo.blockSignals(False)

    def lookup_word(self, raw_word: str):
        word = re.sub(r"\s+", " ", raw_word.strip())
        if not word:
            return

        ocr_lang = self._get_ocr_lang()
        cache_key = f"{ocr_lang}:{word.lower()}"
        self._add_history(word)

        if cache_key in self._cache:
            self._cache.move_to_end(cache_key)
            self.render_result(self._cache[cache_key])
            return

        self._req_id += 1
        current_req = self._req_id
        self.result_view.setHtml(
            f"<p style='color:#80CBC4;'>⏳ Đang tra từ <b>{html.escape(word)}</b>...</p>"
        )

        self._worker = DictionaryWorker(current_req, word, ocr_lang, self._translator)
        self._worker.result_ready.connect(
            lambda rid, data, ck=cache_key: self.on_lookup_done(rid, ck, data)
        )
        self._worker.error_occurred.connect(self.on_lookup_error)
        self._worker.start()

    def on_lookup_done(self, req_id: int, cache_key: str, data: dict):
        if req_id != self._req_id:
            return
        self._cache[cache_key] = data
        if len(self._cache) > 200:
            self._cache.popitem(last=False)
        self.render_result(data)

    def on_lookup_error(self, req_id: int, err: str):
        if req_id != self._req_id:
            return
        self.result_view.setHtml(
            f"<p style='color:#EF9A9A;'>Không tra được từ lúc này: {html.escape(err)}</p>"
        )

    def render_result(self, data: dict):
        word = html.escape(data.get("word", ""))
        direction = html.escape(data.get("direction", ""))
        phonetic = html.escape(data.get("phonetic", ""))
        main_meaning = html.escape(data.get("main_meaning", "")).replace("\n", "<br>")
        pos_groups = data.get("pos_groups", {})
        definitions = data.get("definitions", [])
        synonyms = data.get("synonyms", [])

        parts = [
            f"<div style='margin-bottom:6px;'>"
            f"<span style='font-size:18px; font-weight:bold; color:#FFFFFF;'>{word}</span> "
            f"<span style='font-size:11px; color:#8E96A5;'>[{direction}]</span>"
            f"</div>"
        ]

        if phonetic:
            parts.append(
                f"<div style='color:#80CBC4; font-size:13px; margin-bottom:8px;'>/{phonetic.strip('/')}/</div>"
            )

        if main_meaning:
            parts.append(
                f"<div style='background-color:#202B2B; border-left:3px solid #00BFA5; "
                f"padding:8px 10px; border-radius:4px; margin-bottom:10px; font-size:14px; color:#E0F2F1;'>"
                f"<b>Nghĩa chính:</b> {main_meaning}</div>"
            )

        if pos_groups:
            parts.append("<div style='margin-bottom:10px;'>")
            for pos, entries in pos_groups.items():
                parts.append(
                    f"<div style='color:#FFD54F; font-weight:bold; margin-top:6px;'>• {html.escape(pos)}</div>"
                )
                for e in entries[:6]:
                    tgt = html.escape(e["target"])
                    backs = ", ".join(html.escape(b) for b in e.get("back", []))
                    back_html = f" <span style='color:#8E96A5; font-size:12px;'>({backs})</span>" if backs else ""
                    parts.append(f"<div style='margin-left:12px; color:#EAEAEA;'>– {tgt}{back_html}</div>")
            parts.append("</div>")

        if definitions:
            parts.append(
                "<div style='border-top:1px solid #2E2E3C; padding-top:8px; margin-top:8px;'>"
                "<div style='color:#90CAF9; font-weight:bold; margin-bottom:4px;'>Định nghĩa &amp; Ví dụ (EN):</div>"
            )
            for idx, d in enumerate(definitions, 1):
                pos_tag = f"<i style='color:#B0BEC5;'>({html.escape(d['pos'])})</i> " if d.get("pos") else ""
                defn = html.escape(d.get("definition", ""))
                ex = html.escape(d.get("example", ""))
                parts.append(f"<div style='margin-bottom:5px;'>{idx}. {pos_tag}{defn}</div>")
                if ex:
                    parts.append(
                        f"<div style='margin-left:14px; margin-bottom:6px; color:#A5D6A7; font-style:italic;'>“{ex}”</div>"
                    )
            parts.append("</div>")

        if synonyms:
            links = " · ".join(
                f"<a href='lookup:{urllib.parse.quote(s)}' style='color:#4DD0E1; text-decoration:none;'>{html.escape(s)}</a>"
                for s in synonyms
            )
            parts.append(
                f"<div style='border-top:1px solid #2E2E3C; padding-top:8px; margin-top:8px;'>"
                f"<b style='color:#CE93D8;'>Từ đồng nghĩa:</b> {links}</div>"
            )

        self.result_view.setHtml("".join(parts))

    def keyPressEvent(self, event):
        if event.key() == Qt.Key.Key_Escape:
            self.hide()

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self._drag_pos = event.globalPosition().toPoint() - self.frameGeometry().topLeft()

    def mouseMoveEvent(self, event):
        if self._drag_pos is not None:
            self.move(event.globalPosition().toPoint() - self._drag_pos)

    def mouseReleaseEvent(self, event):
        self._drag_pos = None