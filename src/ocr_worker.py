import time
import asyncio
from collections import OrderedDict
from difflib import SequenceMatcher

import mss
import numpy as np
from PyQt6.QtCore import QThread, pyqtSignal

from winrt.windows.media.ocr import OcrEngine
from winrt.windows.globalization import Language
from winrt.windows.storage.streams import DataWriter
from winrt.windows.graphics.imaging import SoftwareBitmap, BitmapPixelFormat

from translator import MultiTranslator


class OneShotOcrWorker(QThread):
    """Chụp và OCR đúng 1 lần cho tính năng Quét 1 từ trên màn hình."""
    text_extracted = pyqtSignal(str)

    def __init__(self, region: dict, ocr_lang: str = "en-US"):
        super().__init__()
        self.region = region
        self.ocr_lang = ocr_lang

    async def _ocr(self, engine: OcrEngine, raw_bgra: bytes, width: int, height: int) -> str:
        writer = DataWriter()
        writer.write_bytes(raw_bgra)
        buf = writer.detach_buffer()
        bitmap = SoftwareBitmap.create_copy_from_buffer(
            buf, BitmapPixelFormat.BGRA8, width, height
        )
        result = await engine.recognize_async(bitmap)
        lines = [line.text.strip() for line in result.lines if line.text.strip()]
        return " ".join(lines).strip()

    def run(self):
        self.setPriority(QThread.Priority.LowPriority)
        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)
        try:
            lang = Language(self.ocr_lang)
            if OcrEngine.is_language_supported(lang):
                engine = OcrEngine.try_create_from_language(lang)
            else:
                engine = OcrEngine.try_create_from_user_profile_languages()
            if engine is None:
                self.text_extracted.emit("")
                return

            with mss.mss() as sct:
                shot = sct.grab(self.region)
                text = loop.run_until_complete(
                    self._ocr(engine, shot.bgra, shot.width, shot.height)
                )
            cleaned = text.strip(" \t\r\n.,;:!?\"'()[]{}<>«»「」『』")
            self.text_extracted.emit(cleaned)
        except Exception:
            self.text_extracted.emit("")
        finally:
            loop.close()


class TranslationWorker(QThread):
    """Luồng nền chụp màn hình -> OCR giữ bố cục -> Dịch ở độ ưu tiên thấp."""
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

    def _format_ocr_layout(self, result) -> str:
        items = []
        for line in result.lines:
            txt = line.text.strip()
            if not txt:
                continue
            try:
                words = list(line.words)
                if words:
                    top = min(w.bounding_rect.y for w in words)
                    bottom = max(w.bounding_rect.y + w.bounding_rect.height for w in words)
                    left = min(w.bounding_rect.x for w in words)
                    right = max(w.bounding_rect.x + w.bounding_rect.width for w in words)
                    height = max(1.0, bottom - top)
                    items.append({
                        "text": txt,
                        "top": top,
                        "bottom": bottom,
                        "left": left,
                        "right": right,
                        "cy": (top + bottom) / 2.0,
                        "h": height,
                    })
                else:
                    items.append(None)
            except Exception:
                return "\n".join(l.text.strip() for l in result.lines if l.text.strip())

        items = [x for x in items if x is not None]
        if not items:
            return "\n".join(l.text.strip() for l in result.lines if l.text.strip())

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
                sep = "   " if gap > avg_h * 1.5 else " "
                line_parts.append(sep + row[i]["text"])

            formatted_lines.append("".join(line_parts))
            prev_bottom = row_bottom

        return "\n".join(formatted_lines).strip()

    async def _run_ocr(
        self, engine: OcrEngine, raw_bgra: bytes, width: int, height: int
    ) -> str:
        writer = DataWriter()
        writer.write_bytes(raw_bgra)
        buf = writer.detach_buffer()
        bitmap = SoftwareBitmap.create_copy_from_buffer(
            buf, BitmapPixelFormat.BGRA8, width, height
        )
        result = await engine.recognize_async(bitmap)
        return self._format_ocr_layout(result)

    def run(self):
        self.setPriority(QThread.Priority.LowPriority)

        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)

        lang = Language(self.ocr_lang)
        if OcrEngine.is_language_supported(lang):
            engine = OcrEngine.try_create_from_language(lang)
        else:
            engine = OcrEngine.try_create_from_user_profile_languages()
            self.status_changed.emit(
                f"Chưa cài gói OCR '{self.ocr_lang}', đang dùng ngôn ngữ mặc định của Windows."
            )

        if engine is None:
            self.translated.emit("[Lỗi] Windows chưa cài gói ngôn ngữ OCR nào.")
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

                    text = loop.run_until_complete(
                        self._run_ocr(engine, raw, shot.width, shot.height)
                    )

                    if not self._running:
                        break

                    if not text or len(text) < 2 or not any(ch.isalpha() for ch in text):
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