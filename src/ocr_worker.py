import os
import time
import asyncio
import threading
from collections import OrderedDict
from difflib import SequenceMatcher
import re
import mss
import numpy as np
from PyQt6.QtCore import QThread, pyqtSignal

from winrt.windows.media.ocr import OcrEngine
from winrt.windows.globalization import Language
from winrt.windows.storage.streams import DataWriter
from winrt.windows.graphics.imaging import SoftwareBitmap, BitmapPixelFormat

from config import CJK_CHARS_RE, CJK_SPACE_RE, OCR_LANG_FALLBACKS
from translator import MultiTranslator


_RAPID_LOCK = threading.Lock()
_RAPID_ENGINE = None
_RAPID_ERROR = ""


def get_rapid_ocr():
    """Khởi tạo RapidOCR (ONNX Runtime thuần CPU) theo cơ chế lazy-load."""
    global _RAPID_ENGINE, _RAPID_ERROR
    if _RAPID_ENGINE is not None:
        return _RAPID_ENGINE
    with _RAPID_LOCK:
        if _RAPID_ENGINE is not None:
            return _RAPID_ENGINE
        try:
            from rapidocr_onnxruntime import RapidOCR

            threads = min(4, max(2, (os.cpu_count() or 2) // 2))
            try:
                _RAPID_ENGINE = RapidOCR(intra_op_num_threads=threads)
            except TypeError:
                _RAPID_ENGINE = RapidOCR()
            _RAPID_ERROR = ""
            return _RAPID_ENGINE
        except Exception as e:
            _RAPID_ERROR = f"{type(e).__name__}: {e}"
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


CLUSTER_END_PUNCT_RE = re.compile(r'[.!?。！？…]["\'”’」』】》)\]]*$')


def format_items_layout(items: list[dict], is_zh: bool) -> str:
    """Sắp xếp chữ theo hàng; chỉ tách dòng trống khi thực sự hết cụm câu/đoạn."""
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

    row_infos = []
    for row in visual_rows:
        row.sort(key=lambda x: x["left"])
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

        row_infos.append(
            {
                "text": "".join(line_parts),
                "top": min(x["top"] for x in row),
                "bottom": max(x["bottom"] for x in row),
                "left": min(x["left"] for x in row),
                "right": max(x["right"] for x in row),
            }
        )

    # Tính ngưỡng tách đoạn dựa trên khoảng cách dòng thực tế của khối chữ
    gaps = [
        row_infos[i]["top"] - row_infos[i - 1]["bottom"]
        for i in range(1, len(row_infos))
        if row_infos[i]["top"] > row_infos[i - 1]["bottom"]
    ]
    if len(gaps) >= 2:
        sorted_gaps = sorted(gaps)
        base_gap = sorted_gaps[len(sorted_gaps) // 3]
        para_gap_thresh = min(avg_h * 1.5, max(avg_h * 1.15, base_gap * 1.6))
    else:
        para_gap_thresh = avg_h * 1.15

    min_left = min(r["left"] for r in row_infos)
    max_right = max(r["right"] for r in row_infos)
    block_width = max_right - min_left

    formatted_lines = []
    for idx, r in enumerate(row_infos):
        if idx > 0:
            prev = row_infos[idx - 1]
            is_big_gap = (r["top"] - prev["bottom"]) > para_gap_thresh

            # Chỉ coi là hết cụm câu khi dòng trước có dấu kết thúc câu và dừng ngắn hẳn trước lề phải
            is_left_aligned = (prev["left"] - min_left) <= avg_h * 2.5
            is_short_end = (
                block_width > avg_h * 10
                and is_left_aligned
                and bool(CLUSTER_END_PUNCT_RE.search(prev["text"]))
                and (max_right - prev["right"]) > max(avg_h * 3.0, block_width * 0.25)
            )

            if (
                (is_big_gap or is_short_end)
                and formatted_lines
                and formatted_lines[-1] != ""
            ):
                formatted_lines.append("")

        formatted_lines.append(r["text"])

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
        items.append(
            {
                "text": txt,
                "top": top,
                "bottom": bottom,
                "left": left,
                "right": right,
                "cy": (top + bottom) / 2.0,
                "h": max(1.0, bottom - top),
            }
        )

    return format_items_layout(items, is_zh)


class OneShotOcrWorker(QThread):
    """Chụp và OCR đúng 1 lần cho tính năng Quét 1 từ trên màn hình."""

    text_extracted = pyqtSignal(str)

    def __init__(self, region: dict, ocr_lang: str = "en-US"):
        super().__init__()
        self.region = region
        self.ocr_lang = ocr_lang

    async def _ocr_winrt(
        self, engine: OcrEngine, raw_bgra: bytes, width: int, height: int
    ) -> str:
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
                    text = run_rapid_ocr(
                        rapid_engine, shot.bgra, shot.width, shot.height, is_zh
                    )
                    text = text.replace("\n", "" if is_zh else " ")
                elif winrt_engine is not None:
                    text = loop.run_until_complete(
                        self._ocr_winrt(
                            winrt_engine, shot.bgra, shot.width, shot.height
                        )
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
    """Luồng nền chụp màn hình -> OCR (Windows OCR / RapidOCR) -> Dịch nhanh theo câu."""

    translated = pyqtSignal(str)
    status_changed = pyqtSignal(str)

    def __init__(
        self,
        region: dict,
        ocr_lang: str = "en-US",
        target_lang: str = "vi",
        interval_ms: int = 160,
    ):
        super().__init__()
        self.region = region
        self.ocr_lang = ocr_lang
        self.target_lang = target_lang
        self.interval_s = interval_ms / 1000.0
        self._running = True

        self._translator = MultiTranslator()
        self._seg_cache: OrderedDict[str, str] = OrderedDict()
        self._cache_limit = 1500
        self._last_req_time = 0.0

    def stop(self):
        self._running = False

    def _sleep(self, seconds: float):
        end = time.perf_counter() + seconds
        while self._running and time.perf_counter() < end:
            time.sleep(min(0.04, max(0.0, end - time.perf_counter())))

    def _translate_fast(self, text: str) -> str:
        # Giảm tối đa thời gian nghỉ giữa các lần gọi mạng (120ms)
        wait = 0.12 - (time.perf_counter() - self._last_req_time)
        if wait > 0:
            self._sleep(wait)
        if not self._running:
            return ""

        result, did_network = self._translator.translate_with_cache(
            text,
            self.ocr_lang,
            self.target_lang,
            cache=self._seg_cache,
            cache_limit=self._cache_limit,
        )
        if did_network:
            self._last_req_time = time.perf_counter()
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
                    bottom = max(
                        w.bounding_rect.y + w.bounding_rect.height for w in words
                    )
                    left = min(w.bounding_rect.x for w in words)
                    right = max(
                        w.bounding_rect.x + w.bounding_rect.width for w in words
                    )
                    items.append(
                        {
                            "text": txt,
                            "top": float(top),
                            "bottom": float(bottom),
                            "left": float(left),
                            "right": float(right),
                            "cy": (top + bottom) / 2.0,
                            "h": max(1.0, float(bottom - top)),
                        }
                    )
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

    def _is_similar_text(self, new_text: str, old_text: str) -> bool:
        if new_text == old_text:
            return True
        if not old_text:
            return False
        len_a, len_b = len(new_text), len(old_text)
        if abs(len_a - len_b) / max(len_a, len_b) > 0.08:
            return False
        return SequenceMatcher(None, new_text, old_text).ratio() >= 0.95

    def run(self):
        self.setPriority(QThread.Priority.LowPriority)
        # Làm ấm token Edge song song trong lúc khởi tạo OCR
        self._translator.warmup_async()

        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)

        is_zh = self.ocr_lang.startswith("zh")
        winrt_engine, exact_match = create_winrt_engine(self.ocr_lang)
        rapid_engine = None

        if not exact_match and (is_zh or self.ocr_lang == "en-US"):
            self.status_changed.emit("Đang nạp bộ nhận diện chữ Trung tích hợp...")
            rapid_engine = get_rapid_ocr()

        if rapid_engine is None and not exact_match:
            err_detail = (
                f"\nChi tiết lỗi RapidOCR: {_RAPID_ERROR}" if _RAPID_ERROR else ""
            )
            self.status_changed.emit(f"Chưa có gói OCR '{self.ocr_lang}'.{err_detail}")

        if rapid_engine is None and winrt_engine is None:
            self.translated.emit("[Lỗi] Không khởi tạo được bộ OCR nào.")
            loop.close()
            return

        prev_sample = None
        last_translated_text = ""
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
                        or np.abs(sample - prev_sample).mean() >= 1.6
                    )

                    if not frame_changed:
                        idle_cycles = min(idle_cycles + 1, 4)
                        self._sleep(self.interval_s + idle_cycles * 0.025)
                        continue

                    idle_cycles = 0

                    # Nếu màn hình đang chuyển động/chạy chữ (trừ khung đầu tiên) -> chờ tối đa 2 nhịp ngắn 75ms
                    if prev_sample is not None:
                        for _ in range(2):
                            self._sleep(0.075)
                            if not self._running:
                                break
                            shot2 = sct.grab(self.region)
                            raw2 = shot2.bgra
                            sample2 = np.frombuffer(raw2, dtype=np.uint8)[::64].astype(
                                np.int16
                            )
                            still_moving = (
                                sample2.shape != sample.shape
                                or np.abs(sample2 - sample).mean() >= 1.4
                            )
                            shot, raw, sample = shot2, raw2, sample2
                            if not still_moving:
                                break

                    if not self._running:
                        break

                    prev_sample = sample

                    if rapid_engine is not None:
                        text = run_rapid_ocr(
                            rapid_engine, raw, shot.width, shot.height, is_zh
                        )
                    else:
                        text = loop.run_until_complete(
                            self._run_winrt_ocr(
                                winrt_engine, raw, shot.width, shot.height, is_zh
                            )
                        )

                    if not self._running:
                        break

                    min_len = 1 if CJK_CHARS_RE.search(text) else 2
                    if (
                        not text
                        or len(text) < min_len
                        or not any(ch.isalpha() for ch in text)
                    ):
                        self._sleep(self.interval_s)
                        continue

                    if self._is_similar_text(text, last_translated_text):
                        self._sleep(self.interval_s)
                        continue

                    vi_text = self._translate_fast(text)
                    if self._running and vi_text:
                        last_translated_text = text
                        self.translated.emit(vi_text)

                except Exception as e:
                    if not self._running:
                        break
                    prev_sample = None
                    self.status_changed.emit(f"Tạm nghẽn mạng ({e}), tự thử lại...")
                    self._sleep(2.0)

                elapsed = time.perf_counter() - t0
                sleep_time = max(0.03, self.interval_s - elapsed)
                self._sleep(sleep_time)

        loop.close()
