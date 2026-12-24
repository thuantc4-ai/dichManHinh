import time
import asyncio
import threading
from collections import OrderedDict
from difflib import SequenceMatcher

import mss
import numpy as np
from PyQt6.QtCore import QThread, pyqtSignal

from winrt.windows.media.ocr import OcrEngine
from winrt.windows.globalization import Language
from winrt.windows.storage.streams import DataWriter
from winrt.windows.graphics.imaging import SoftwareBitmap, BitmapPixelFormat

from config import CJK_CHARS_RE, CJK_SPACE_RE, OCR_LANG_FALLBACKS
from translator import MultiTranslator


# Bộ nhớ đệm dùng chung cho RapidOCR (chỉ nạp 1 lần khi thiếu gói Windows OCR)
_RAPID_LOCK = threading.Lock()
_RAPID_ENGINE = None


def get_rapid_ocr():
    """Khởi tạo RapidOCR (ONNX Runtime thuần CPU) theo cơ chế lazy-load."""
    global _RAPID_ENGINE
    if _RAPID_ENGINE is not None:
        return _RAPID_ENGINE
    with _RAPID_LOCK:
        if _RAPID_ENGINE is not None:
            return _RAPID_ENGINE
        try:
            from rapidocr_onnxruntime import RapidOCR
            try:
                # Giới hạn 2 luồng CPU để không làm tụt FPS game/app chính
                _RAPID_ENGINE = RapidOCR(intra_op_num_threads=2)
            except TypeError:
                _RAPID_ENGINE = RapidOCR()
            return _RAPID_ENGINE
        except Exception:
            return None


def create_winrt_engine(ocr_lang: str) -> tuple[OcrEngine | None, bool]:
    """Khởi tạo Windows Native OCR Engine theo danh sách mã ngôn ngữ tương thích."""
    candidates = OCR_LANG_FALLBACKS.get(ocr_lang, [ocr_lang])
    for tag in candidates:
        try:
            lang = Language(tag)
            if OcrEngine.is_language_supported(lang):
                engine = OcrEngine.try_create_from_language(lang)
                if engine is not None:
                    return engine, True
        except Exception:
            continue
    return OcrEngine.try_create_from_user_profile_languages(), False


def clean_cjk_spaces(text: str) -> str:
    """Xóa dấu cách thừa giữa các chữ Hán."""
    return CJK_SPACE_RE.sub("", text).strip()


def format_items_layout(items: list[dict], is_zh: bool) -> str:
    """Sắp xếp tọa độ chữ thành từng hàng và tách đoạn theo đúng định dạng ảnh."""
    if not items:
        return ""

    items.sort(key=lambda x: (x["top"], x["left"]))

    visual_rows = []
    for it in items:
        placed = False
        for row in visual_rows:
            ref = row[0]
            if abs(it["cy"] - ref["cy"]) <= 0.55 * min(it["h"], ref["h"]):
                row.append(it)
                placed = True
                break
        if not placed:
            visual_rows.append([it])

    visual_rows.sort(key=lambda r: min(x["top"] for x in r))

    avg_h = sum(x["h"] for x in items) / len(items)
    formatted_lines = []
    prev_bottom = None

    for row in visual_rows:
        row.sort(key=lambda x: x["left"])
        row_top = min(x["top"] for x in row)
        row_bottom = max(x["bottom"] for x in row)

        if prev_bottom is not None and (row_top - prev_bottom) > (avg_h * 0.75):
            formatted_lines.append("")

        line_parts = [row[0]["text"]]
        for i in range(1, len(row)):
            gap = row[i]["left"] - row[i - 1]["right"]
            if gap > avg_h * 1.5:
                sep = "   "
            elif (
                is_zh
                and CJK_CHARS_RE.search(row[i - 1]["text"][-1:])
                and CJK_CHARS_RE.search(row[i]["text"][:1])
            ):
                sep = ""
            else:
                sep = " "
            line_parts.append(sep + row[i]["text"])

        formatted_lines.append("".join(line_parts))
        prev_bottom = row_bottom

    return "\n".join(formatted_lines).strip()


def run_rapid_ocr(engine, raw_bgra: bytes, width: int, height: int, is_zh: bool) -> str:
    """Nhận diện chữ trực tiếp từ buffer BGRA của mss bằng RapidOCR."""
    bgra = np.frombuffer(raw_bgra, dtype=np.uint8).reshape(height, width, 4)
    bgr = np.ascontiguousarray(bgra[:, :, :3])

    try:
        result, _ = engine(bgr, use_det=True, use_cls=False, use_rec=True)
    except TypeError:
        result, _ = engine(bgr)

    if not result:
        return ""

    items = []
    for box, txt, score in result:
        if score is not None and float(score) < 0.45:
            continue
        txt = str(txt).strip()
        if not txt:
            continue
        if is_zh:
            txt = clean_cjk_spaces(txt)
        xs = [p[0] for p in box]
        ys = [p[1] for p in box]
        top, bottom = float(min(ys)), float(max(ys))
        left, right = float(min(xs)), float(max(xs))
        items.append({
            "text": txt,
            "top": top,
            "bottom": bottom,
            "left": left,
            "right": right,
            "cy": (top + bottom) / 2.0,
            "h": max(1.0, bottom - top),
        })

    return format_items_layout(items, is_zh)


class OneShotOcrWorker(QThread):
    """Chụp và OCR đúng 1 lần cho tính năng Quét 1 từ trên màn hình."""
    text_extracted = pyqtSignal(str)

    def __init__(self, region: dict, ocr_lang: str = "en-US"):
        super().__init__()
        self.region = region
        self.ocr_lang = ocr_lang

    async def _ocr_winrt(self, engine: OcrEngine, raw_bgra: bytes, width: int, height: int) -> str:
        writer = DataWriter()
        writer.write_bytes(raw_bgra)
        buf = writer.detach_buffer()
        bitmap = SoftwareBitmap.create_copy_from_buffer(
            buf, BitmapPixelFormat.BGRA8, width, height
        )
        result = await engine.recognize_async(bitmap)
        lines = [line.text.strip() for line in result.lines if line.text.strip()]
        joined = "".join(lines) if self.ocr_lang.startswith("zh") else " ".join(lines)
        if self.ocr_lang.startswith("zh"):
            joined = clean_cjk_spaces(joined)
        return joined.strip()

    def run(self):
        self.setPriority(QThread.Priority.LowPriority)
        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)
        try:
            is_zh = self.ocr_lang.startswith("zh")
            winrt_engine, exact_match = create_winrt_engine(self.ocr_lang)
            rapid_engine = None
            if not exact_match and (is_zh or self.ocr_lang == "en-US"):
                rapid_engine = get_rapid_ocr()

            with mss.mss() as sct:
                shot = sct.grab(self.region)
                if rapid_engine is not None:
                    text = run_rapid_ocr(rapid_engine, shot.bgra, shot.width, shot.height, is_zh)
                    text = text.replace("\n", "" if is_zh else " ")
                elif winrt_engine is not None:
                    text = loop.run_until_complete(
                        self._ocr_winrt(winrt_engine, shot.bgra, shot.width, shot.height)
                    )
                else:
                    text = ""

            cleaned = text.strip(" \t\r\n.,;:!?\"'()[]{}<>«»「」『』【】《》，。！？")
            self.text_extracted.emit(cleaned)
        except Exception:
            self.text_extracted.emit("")
        finally:
            loop.close()


class TranslationWorker(QThread):
    """Luồng nền chụp màn hình -> OCR (Windows OCR / RapidOCR) -> Dịch ở độ ưu tiên thấp."""
    translated = pyqtSignal(str)
    status_changed = pyqtSignal(str)

    def __init__(
        self,
        region: dict,
        ocr_lang: str = "en-US",
        target_lang: str = "vi",
        interval_ms: int = 350,
    ):
        super().__init__()
        self.region = region
        self.ocr_lang = ocr_lang
        self.target_lang = target_lang
        self.interval_s = interval_ms / 1000.0
        self._running = True

        self._translator = MultiTranslator()
        self._cache: OrderedDict[str, str] = OrderedDict()
        self._cache_limit = 500
        self._last_req_time = 0.0

    def stop(self):
        self._running = False

    def _sleep(self, seconds: float):
        end = time.perf_counter() + seconds
        while self._running and time.perf_counter() < end:
            time.sleep(min(0.08, max(0.0, end - time.perf_counter())))

    def _get_cached_or_translate(self, text: str) -> str:
        if text in self._cache:
            self._cache.move_to_end(text)
            return self._cache[text]

        wait = 0.6 - (time.perf_counter() - self._last_req_time)
        if wait > 0:
            self._sleep(wait)
        if not self._running:
            return ""

        self._last_req_time = time.perf_counter()
        result = self._translator.translate(text, self.ocr_lang, self.target_lang)
        self._cache[text] = result
        if len(self._cache) > self._cache_limit:
            self._cache.popitem(last=False)
        return result

    def _format_winrt_layout(self, result, is_zh: bool) -> str:
        items = []
        for line in result.lines:
            txt = line.text.strip()
            if not txt:
                continue
            if is_zh:
                txt = clean_cjk_spaces(txt)
            try:
                words = list(line.words)
                if words:
                    top = min(w.bounding_rect.y for w in words)
                    bottom = max(w.bounding_rect.y + w.bounding_rect.height for w in words)
                    left = min(w.bounding_rect.x for w in words)
                    right = max(w.bounding_rect.x + w.bounding_rect.width for w in words)
                    items.append({
                        "text": txt,
                        "top": float(top),
                        "bottom": float(bottom),
                        "left": float(left),
                        "right": float(right),
                        "cy": (top + bottom) / 2.0,
                        "h": max(1.0, float(bottom - top)),
                    })
                else:
                    items.append(None)
            except Exception:
                raw_lines = [l.text.strip() for l in result.lines if l.text.strip()]
                return "\n".join(clean_cjk_spaces(l) if is_zh else l for l in raw_lines)

        items = [x for x in items if x is not None]
        if not items:
            raw_lines = [l.text.strip() for l in result.lines if l.text.strip()]
            return "\n".join(clean_cjk_spaces(l) if is_zh else l for l in raw_lines)

        return format_items_layout(items, is_zh)

    async def _run_winrt_ocr(
        self, engine: OcrEngine, raw_bgra: bytes, width: int, height: int, is_zh: bool
    ) -> str:
        writer = DataWriter()
        writer.write_bytes(raw_bgra)
        buf = writer.detach_buffer()
        bitmap = SoftwareBitmap.create_copy_from_buffer(
            buf, BitmapPixelFormat.BGRA8, width, height
        )
        result = await engine.recognize_async(bitmap)
        return self._format_winrt_layout(result, is_zh)

    def run(self):
        self.setPriority(QThread.Priority.LowPriority)

        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)

        is_zh = self.ocr_lang.startswith("zh")
        winrt_engine, exact_match = create_winrt_engine(self.ocr_lang)
        rapid_engine = None

        # Nếu Windows thiếu gói ngôn ngữ (đặc biệt là Tiếng Trung) -> tự chuyển sang RapidOCR
        if not exact_match and (is_zh or self.ocr_lang == "en-US"):
            self.status_changed.emit("Đang nạp bộ nhận diện chữ Trung tích hợp (không cần gói Windows)...")
            rapid_engine = get_rapid_ocr()

        if rapid_engine is None and not exact_match:
            self.status_changed.emit(
                f"Chưa có gói OCR '{self.ocr_lang}'.\n"
                "Cài 'pip install rapidocr-onnxruntime' (cho Trung/Anh) hoặc thêm gói ngôn ngữ trong Windows Settings."
            )

        if rapid_engine is None and winrt_engine is None:
            self.translated.emit("[Lỗi] Không khởi tạo được bộ OCR nào.")
            loop.close()
            return

        prev_sample = None
        last_translated_text = ""
        pending_text = ""
        idle_cycles = 0

        with mss.mss() as sct:
            while self._running:
                t0 = time.perf_counter()
                try:
                    shot = sct.grab(self.region)
                    raw = shot.bgra

                    sample = np.frombuffer(raw, dtype=np.uint8)[::64].astype(np.int16)
                    frame_changed = (
                        prev_sample is None
                        or sample.shape != prev_sample.shape
                        or np.abs(sample - prev_sample).mean() >= 1.8
                    )

                    if not frame_changed and not pending_text:
                        idle_cycles = min(idle_cycles + 1, 5)
                        self._sleep(self.interval_s + idle_cycles * 0.05)
                        continue

                    prev_sample = sample
                    idle_cycles = 0

                    if rapid_engine is not None:
                        text = run_rapid_ocr(rapid_engine, raw, shot.width, shot.height, is_zh)
                    else:
                        text = loop.run_until_complete(
                            self._run_winrt_ocr(winrt_engine, raw, shot.width, shot.height, is_zh)
                        )

                    if not self._running:
                        break

                    min_len = 1 if CJK_CHARS_RE.search(text) else 2
                    if not text or len(text) < min_len or not any(ch.isalpha() for ch in text):
                        pending_text = ""
                        self._sleep(self.interval_s)
                        continue

                    if SequenceMatcher(None, text, last_translated_text).ratio() >= 0.94:
                        pending_text = ""
                        self._sleep(self.interval_s)
                        continue

                    if SequenceMatcher(None, text, pending_text).ratio() < 0.95:
                        pending_text = text
                        self._sleep(0.25)
                        continue

                    pending_text = ""

                    vi_text = self._get_cached_or_translate(text)
                    if self._running and vi_text:
                        last_translated_text = text
                        self.translated.emit(vi_text)

                except Exception as e:
                    if not self._running:
                        break
                    prev_sample = None
                    pending_text = ""
                    self.status_changed.emit(f"Tạm nghẽn mạng ({e}), tự thử lại...")
                    self._sleep(3)

                elapsed = time.perf_counter() - t0
                sleep_time = max(0.05, self.interval_s - elapsed)
                self._sleep(sleep_time)

        loop.close()