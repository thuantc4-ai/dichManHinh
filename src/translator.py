import re
import ssl
import time
import json
import threading
import http.client
import urllib.parse
import urllib.request
import urllib.error
from collections import OrderedDict

from config import USER_AGENT, VIETNAMESE_CHARS_RE, CJK_CHARS_RE, POS_LABELS_VI


# Nhận diện kết thúc câu, danh sách, nhãn UI ngắn và ký tự CJK/Kana
END_PUNCT_RE = re.compile(r'[.!?。！？…;:：；]["\'”’」』】》)\]]*$')
LIST_START_RE = re.compile(r'^\s*(?:[-•·*▪▸►◆◇]|(?:\d+|[A-Za-z])[.)、]|[\[【(])')
KEY_VALUE_RE = re.compile(r'^[^:：]{1,28}[:：]\s*\S+')
CJK_OR_KANA_RE = re.compile(r"[\u4e00-\u9fff\u3400-\u4dbf\u3040-\u30ff\u3000-\u303f\uff00-\uffef]")

# Tách trọn từng câu theo dấu kết thúc câu (tránh tách nhầm Mr., Dr., số thập phân 3.5)
SENTENCE_BOUNDARY_RE = re.compile(
    r'((?:[。！？…]+["\'”’」』】》)\]]*)'
    r'|(?:(?<!\bMr)(?<!\bMs)(?<!\bDr)(?<!\bSt)(?<!\bvs)(?<!\bMrs)'
    r'(?<!\b[A-Z])(?<!\d)[.!?]+["\'”’」』】》)\]]*(?=\s+|$)))'
)

# Regex đối chiếu để loại bỏ dấu câu do bộ dịch tự ý thêm vào
NUM_SEP_RE = re.compile(r"\d+(?:[.,:]\d+)+")
TRAILING_PUNCT_RE = re.compile(r"[.!?。！？…;:：；,，、]+$")
SRC_SENT_PUNCT_RE = re.compile(r"[.!?。！？…;；]")
SRC_PAUSE_PUNCT_RE = re.compile(r"[,，、:：]")


def _strip_punct_keep_numbers(text: str, punct_chars: str) -> str:
    """Xóa các dấu câu chỉ định nhưng giữ nguyên dấu . , : nằm giữa chữ số (3.5, 1.500, 10:30)."""
    pattern = re.compile(rf"(\d+(?:[.,:]\d+)+)|([{punct_chars}]+)")

    def _repl(m: re.Match) -> str:
        if m.group(1) is not None:
            return m.group(1)
        start, end = m.span()
        left_ch = text[start - 1] if start > 0 else " "
        right_ch = text[end] if end < len(text) else " "
        if left_ch.isalnum() and right_ch.isalnum():
            return " "
        return ""

    return pattern.sub(_repl, text)


def _sanitize_added_punctuation(src: str, tgt: str) -> str:
    """Không cho bộ dịch tự ý chèn thêm dấu câu mà câu gốc không có."""
    s = src.strip()
    t = tgt.strip()
    if not s or not t:
        return t

    s_no_num = NUM_SEP_RE.sub("", s)

    # 1. Câu gốc không có dấu kết thúc câu -> bỏ mọi dấu kết thúc câu bị thêm
    if not SRC_SENT_PUNCT_RE.search(s_no_num):
        t = _strip_punct_keep_numbers(t, r".!?。！？…;；")
    elif not END_PUNCT_RE.search(s):
        # Câu gốc có dấu chấm ở giữa (vd: "1. Giới thiệu", "Mr. A") nhưng không kết thúc bằng dấu câu
        t = TRAILING_PUNCT_RE.sub("", t)

    # 2. Câu gốc không có dấu phẩy / hai chấm -> bỏ dấu phẩy / hai chấm bị tự ý thêm
    if not SRC_PAUSE_PUNCT_RE.search(s_no_num):
        t = _strip_punct_keep_numbers(t, r",，、:：")

    # 3. Chuẩn hóa khoảng trắng và đảm bảo không sót dấu câu thừa ở cuối
    t = re.sub(r" {2,}", " ", t).strip()
    if not END_PUNCT_RE.search(s) and not s.endswith((",", "，", "、")):
        t = TRAILING_PUNCT_RE.sub("", t).strip()

    return t


def _should_merge_with_prev(prev: str, curr: str) -> bool:
    """
    Gộp liên tục các dòng trong cùng 1 cụm câu (không xuống dòng giữa chừng),
    chỉ xuống dòng khi gặp dòng trống hết đoạn, mục danh sách hoặc cặp Key: Value.
    """
    if not prev or not curr:
        return False
    if LIST_START_RE.match(curr):
        return False
    if (
        len(prev) < 45
        and len(curr) < 45
        and KEY_VALUE_RE.match(prev)
        and KEY_VALUE_RE.match(curr)
    ):
        return False
    return True

def _join_wrapped_lines(prev: str, curr: str) -> str:
    prev = prev.rstrip()
    curr = curr.lstrip()
    if not prev:
        return curr
    if not curr:
        return prev
    if prev.endswith("-") and len(prev) >= 2 and prev[-2].isalpha() and curr[0].islower():
        return prev[:-1] + curr
    if CJK_OR_KANA_RE.match(prev[-1]) and CJK_OR_KANA_RE.match(curr[0]):
        return prev + curr
    return f"{prev} {curr}"


def _split_into_sentences(block: str) -> list[str]:
    """Tách đoạn thành từng câu hoàn chỉnh theo dấu câu để dịch và cache chính xác."""
    parts = SENTENCE_BOUNDARY_RE.split(block)
    if len(parts) <= 1:
        s = block.strip()
        return [s] if s else []

    sentences = []
    i = 0
    while i < len(parts):
        chunk = parts[i].strip()
        punct = parts[i + 1] if (i + 1) < len(parts) else ""
        combined = f"{chunk}{punct}".strip()
        if combined:
            sentences.append(combined)
        i += 2
    return sentences


def prepare_layout_sentences(text: str) -> list[list[str] | None]:
    """
    Gộp các dòng bị ngắt giữa câu (không có dấu câu) thành câu trọn vẹn,
    đồng thời giữ nguyên xuống dòng sau dấu câu / dòng trống / danh sách.
    """
    raw_lines = text.split("\n")
    merged_blocks: list[str | None] = []
    buf = ""

    for raw in raw_lines:
        line = raw.strip()
        if not line:
            if buf:
                merged_blocks.append(buf)
                buf = ""
            merged_blocks.append(None)
            continue

        if not buf:
            buf = line
        elif _should_merge_with_prev(buf, line):
            buf = _join_wrapped_lines(buf, line)
        else:
            merged_blocks.append(buf)
            buf = line

    if buf:
        merged_blocks.append(buf)

    layout_rows: list[list[str] | None] = []
    for block in merged_blocks:
        if block is None:
            layout_rows.append(None)
        else:
            sents = _split_into_sentences(block)
            if sents:
                layout_rows.append(sents)
    return layout_rows


class _KeepAlivePool:
    """Giữ kết nối HTTPS mở sẵn (Keep-Alive) để giảm mạnh độ trễ khi dịch liên tục."""
    def __init__(self):
        self._lock = threading.Lock()
        self._conns: dict[str, http.client.HTTPSConnection] = {}
        self._ctx = ssl.create_default_context()
        self._has_proxy = bool(urllib.request.getproxies())

    def _close_host(self, host: str):
        conn = self._conns.pop(host, None)
        if conn is not None:
            try:
                conn.close()
            except Exception:
                pass

    def request(
        self,
        url: str,
        method: str = "GET",
        body: bytes | None = None,
        headers: dict | None = None,
        timeout: float = 5.0,
    ) -> bytes:
        hdrs = dict(headers or {})
        if self._has_proxy:
            req = urllib.request.Request(url, data=body, headers=hdrs, method=method)
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                return resp.read()

        parsed = urllib.parse.urlsplit(url)
        host = parsed.netloc
        path = parsed.path + (f"?{parsed.query}" if parsed.query else "")
        hdrs.setdefault("Connection", "keep-alive")

        with self._lock:
            for attempt in range(2):
                conn = self._conns.get(host)
                try:
                    if conn is None:
                        conn = http.client.HTTPSConnection(
                            host, timeout=timeout, context=self._ctx
                        )
                        self._conns[host] = conn
                    else:
                        conn.timeout = timeout
                        if conn.sock is not None:
                            conn.sock.settimeout(timeout)

                    conn.request(method, path, body=body, headers=hdrs)
                    resp = conn.getresponse()
                    data = resp.read()

                    if 300 <= resp.status < 400 and resp.getheader("Location"):
                        if resp.will_close:
                            self._close_host(host)
                        req = urllib.request.Request(url, data=body, headers=hdrs, method=method)
                        with urllib.request.urlopen(req, timeout=timeout) as r2:
                            return r2.read()

                    if resp.status >= 400:
                        if resp.will_close:
                            self._close_host(host)
                        raise urllib.error.HTTPError(
                            url, resp.status, resp.reason, resp.headers, None
                        )
                    if resp.will_close:
                        self._close_host(host)
                    return data
                except urllib.error.HTTPError:
                    raise
                except Exception:
                    self._close_host(host)
                    if attempt == 1:
                        raise
        return b""


class MultiTranslator:
    """
    Dịch trọn câu (kể cả câu dài xuống dòng không dấu câu) + không tự thêm dấu câu + Keep-Alive HTTPS:
    1. Microsoft Edge Translator + Edge Dictionary + Edge Pinyin
    2. Google Translate (dự phòng + dữ liệu từ loại)
    3. MyMemory API (dự phòng cuối)
    """
    def __init__(self):
        self._http = _KeepAlivePool()
        self._token_lock = threading.Lock()
        self._edge_token = None
        self._edge_token_exp = 0.0
        self._cooldowns = {"edge": 0.0, "google": 0.0, "mymemory": 0.0}

    def warmup_async(self):
        """Lấy trước token Edge ở luồng nền để câu dịch đầu tiên không bị trễ."""
        def _warm():
            try:
                self._get_edge_token()
            except Exception:
                pass
        threading.Thread(target=_warm, daemon=True).start()

    def _get_edge_token(self, force: bool = False) -> str:
        now = time.time()
        if not force and self._edge_token and now < self._edge_token_exp:
            return self._edge_token
        with self._token_lock:
            now = time.time()
            if not force and self._edge_token and now < self._edge_token_exp:
                return self._edge_token
            raw = self._http.request(
                "https://edge.microsoft.com/translate/auth",
                headers={"User-Agent": USER_AGENT},
                timeout=4.5,
            )
            self._edge_token = raw.decode("utf-8").strip()
            self._edge_token_exp = now + 480
            return self._edge_token

    def _translate_edge_batch(self, items: list[str], target_lang: str) -> list[str]:
        results = [""] * len(items)
        url = (
            "https://api-edge.cognitive.microsofttranslator.com/translate"
            f"?api-version=3.0&to={urllib.parse.quote(target_lang)}"
        )

        # Gom batch linh hoạt (tối đa 25 câu hoặc 8000 ký tự) để không cắt cụt câu rất dài
        batches: list[tuple[int, list[str]]] = []
        cur_batch: list[str] = []
        cur_start = 0
        cur_chars = 0
        for idx, s in enumerate(items):
            clipped = s[:4500]
            if cur_batch and (len(cur_batch) >= 25 or cur_chars + len(clipped) > 8000):
                batches.append((cur_start, cur_batch))
                cur_batch = []
                cur_start = idx
                cur_chars = 0
            cur_batch.append(clipped)
            cur_chars += len(clipped)
        if cur_batch:
            batches.append((cur_start, cur_batch))

        for start, batch in batches:
            body = json.dumps([{"Text": s} for s in batch]).encode("utf-8")

            translated_batch = None
            for attempt in range(2):
                token = self._get_edge_token(force=(attempt == 1))
                try:
                    raw = self._http.request(
                        url,
                        method="POST",
                        body=body,
                        headers={
                            "Authorization": f"Bearer {token}",
                            "Content-Type": "application/json; charset=utf-8",
                            "User-Agent": USER_AGENT,
                        },
                        timeout=6.0,
                    )
                    translated_batch = json.loads(raw.decode("utf-8"))
                    break
                except urllib.error.HTTPError as e:
                    if e.code == 401 and attempt == 0:
                        continue
                    raise

            if translated_batch:
                for offset, item in enumerate(translated_batch):
                    results[start + offset] = item["translations"][0]["text"].strip()

        return results

    def _translate_google_single(self, text: str, target_lang: str) -> str:
        url = (
            "https://translate.googleapis.com/translate_a/single"
            f"?client=gtx&sl=auto&tl={urllib.parse.quote(target_lang)}&dt=t"
        )
        body = urllib.parse.urlencode({"q": text[:4500]}).encode("utf-8")
        raw = self._http.request(
            url,
            method="POST",
            body=body,
            headers={
                "User-Agent": USER_AGENT,
                "Content-Type": "application/x-www-form-urlencoded;charset=utf-8",
            },
            timeout=6.0,
        )
        data = json.loads(raw.decode("utf-8"))
        if data and data[0]:
            return "".join(part[0] for part in data[0] if part and part[0]).strip()
        return ""

    def _translate_google_batch(self, items: list[str], target_lang: str) -> list[str]:
        if len(items) == 1:
            return [self._translate_google_single(items[0], target_lang)]

        joined = "\n".join(s.replace("\n", " ") for s in items)
        if len(joined) <= 4200:
            translated = self._translate_google_single(joined, target_lang)
            parts = translated.split("\n")
            if len(parts) == len(items):
                return [p.strip() for p in parts]

        return [self._translate_google_single(s, target_lang) for s in items]

    def _translate_mymemory_batch(
        self, items: list[str], source_lang: str, target_lang: str
    ) -> list[str]:
        lang_map = {
            "en-US": "en",
            "en": "en",
            "ja": "ja",
            "zh-Hans": "zh-CN",
            "zh-Hant": "zh-TW",
            "ko": "ko",
            "vi": "vi",
        }
        src = lang_map.get(source_lang, "en")
        out = []
        for s in items[:15]:
            url = (
                "https://api.mymemory.translated.net/get"
                f"?q={urllib.parse.quote(s[:450])}"
                f"&langpair={urllib.parse.quote(src)}|{urllib.parse.quote(target_lang)}"
            )
            raw = self._http.request(url, headers={"User-Agent": USER_AGENT}, timeout=5.0)
            data = json.loads(raw.decode("utf-8"))
            if data.get("responseStatus") == 200:
                out.append(data["responseData"]["translatedText"].strip())
            else:
                raise urllib.error.HTTPError(url, 429, "MyMemory limit", {}, None)
        return out

    def _translate_batch(
        self, items: list[str], source_lang: str = "en-US", target_lang: str = "vi"
    ) -> list[str]:
        if not items:
            return []

        now = time.time()
        last_err = None
        providers = [
            ("edge", lambda: self._translate_edge_batch(items, target_lang)),
            ("google", lambda: self._translate_google_batch(items, target_lang)),
            ("mymemory", lambda: self._translate_mymemory_batch(items, source_lang, target_lang)),
        ]

        for name, fn in providers:
            if now < self._cooldowns[name]:
                continue
            try:
                res = fn()
                if res and any(res):
                    return [
                        _sanitize_added_punctuation(src_s, tgt_s)
                        for src_s, tgt_s in zip(items, res)
                    ]
            except urllib.error.HTTPError as e:
                last_err = e
                if e.code in (429, 403):
                    self._cooldowns[name] = time.time() + 180
                else:
                    self._cooldowns[name] = time.time() + 20
            except Exception as e:
                last_err = e
                self._cooldowns[name] = time.time() + 15

        if last_err:
            raise last_err
        raise RuntimeError("Tất cả nguồn dịch đang tạm nghỉ, vui lòng đợi vài giây.")

    def translate_with_cache(
        self,
        text: str,
        source_lang: str = "en-US",
        target_lang: str = "vi",
        cache: OrderedDict[str, str] | None = None,
        cache_limit: int = 1500,
    ) -> tuple[str, bool]:
        """
        Dịch văn bản theo từng câu trọn vẹn nhưng giữ nguyên bố cục xuống dòng.
        Trả về (bản_dịch, có_gọi_mạng_hay_không).
        """
        layout_rows = prepare_layout_sentences(text)
        if not layout_rows:
            return "", False

        missing: list[str] = []
        seen_missing: set[str] = set()
        for row in layout_rows:
            if not row:
                continue
            for sent in row:
                if cache is not None and sent in cache:
                    cache.move_to_end(sent)
                elif sent not in seen_missing:
                    seen_missing.add(sent)
                    missing.append(sent)

        local_map: dict[str, str] = {}
        did_network = False
        if missing:
            did_network = True
            translated_list = self._translate_batch(missing, source_lang, target_lang)
            for src_sent, tgt_sent in zip(missing, translated_list):
                if cache is not None:
                    cache[src_sent] = tgt_sent
                    if len(cache) > cache_limit:
                        cache.popitem(last=False)
                else:
                    local_map[src_sent] = tgt_sent

        out_lines: list[str] = []
        for row in layout_rows:
            if row is None:
                out_lines.append("")
            else:
                translated_row = []
                for sent in row:
                    val = cache[sent] if (cache is not None and sent in cache) else local_map.get(sent, "")
                    if val:
                        translated_row.append(val)
                out_lines.append(" ".join(translated_row))

        return "\n".join(out_lines).strip(), did_network

    def translate(self, text: str, source_lang: str = "en-US", target_lang: str = "vi") -> str:
        if "\n" in text:
            res, _ = self.translate_with_cache(text, source_lang, target_lang, cache=None)
            return res
        res_list = self._translate_batch([text.strip()], source_lang, target_lang)
        return res_list[0] if res_list else ""

    def _edge_transliterate_zh(self, word: str, src_lang: str) -> str:
        try:
            token = self._get_edge_token()
            is_hant = src_lang == "zh-Hant"
            from_script = "Hant" if is_hant else "Hans"
            lang_param = "zh-Hant" if is_hant else "zh-Hans"
            url = (
                "https://api-edge.cognitive.microsofttranslator.com/transliterate"
                f"?api-version=3.0&language={lang_param}&fromScript={from_script}&toScript=Latn"
            )
            body = json.dumps([{"Text": word[:120]}]).encode("utf-8")
            raw = self._http.request(
                url,
                method="POST",
                body=body,
                headers={
                    "Authorization": f"Bearer {token}",
                    "Content-Type": "application/json; charset=utf-8",
                    "User-Agent": USER_AGENT,
                },
                timeout=4.5,
            )
            data = json.loads(raw.decode("utf-8"))
            if data and isinstance(data, list):
                return data[0].get("text", "").strip()
        except Exception:
            pass
        return ""

    def _edge_dict_lookup(self, word: str, src_lang: str, tgt_lang: str) -> dict[str, list[dict]]:
        grouped: dict[str, list[dict]] = {}
        try:
            token = self._get_edge_token()
            url = (
                "https://api-edge.cognitive.microsofttranslator.com/dictionary/lookup"
                f"?api-version=3.0&from={urllib.parse.quote(src_lang)}"
                f"&to={urllib.parse.quote(tgt_lang)}"
            )
            body = json.dumps([{"Text": word[:120]}]).encode("utf-8")
            raw = self._http.request(
                url,
                method="POST",
                body=body,
                headers={
                    "Authorization": f"Bearer {token}",
                    "Content-Type": "application/json; charset=utf-8",
                    "User-Agent": USER_AGENT,
                },
                timeout=4.5,
            )
            data = json.loads(raw.decode("utf-8"))

            if data and isinstance(data, list):
                for item in data[0].get("translations", [])[:14]:
                    pos = item.get("posTag", "OTHER")
                    pos_vi = POS_LABELS_VI.get(pos, pos)
                    target = item.get("displayTarget", "").strip()
                    backs = [
                        b.get("displayText", "").strip()
                        for b in item.get("backTranslations", [])[:3]
                        if b.get("displayText")
                    ]
                    if target:
                        grouped.setdefault(pos_vi, []).append({
                            "target": target,
                            "back": backs,
                        })
        except Exception:
            pass
        return grouped

    def _free_en_dict(self, word: str) -> dict:
        info = {"phonetic": "", "definitions": [], "synonyms": []}
        if not re.fullmatch(r"[A-Za-z][A-Za-z'\-\s]{0,38}", word):
            return info
        try:
            url = f"https://api.dictionaryapi.dev/api/v2/entries/en/{urllib.parse.quote(word.lower())}"
            raw = self._http.request(url, headers={"User-Agent": USER_AGENT}, timeout=4.5)
            data = json.loads(raw.decode("utf-8"))

            if not data or not isinstance(data, list):
                return info

            entry = data[0]
            phonetic = entry.get("phonetic", "")
            if not phonetic:
                for p in entry.get("phonetics", []):
                    if p.get("text"):
                        phonetic = p["text"]
                        break
            info["phonetic"] = phonetic

            syns_set = []
            for meaning in entry.get("meanings", []):
                pos_raw = meaning.get("partOfSpeech", "")
                pos_vi = POS_LABELS_VI.get(pos_raw.lower(), pos_raw)
                for s in meaning.get("synonyms", []):
                    if s and s not in syns_set:
                        syns_set.append(s)
                for d in meaning.get("definitions", [])[:2]:
                    info["definitions"].append({
                        "pos": pos_vi,
                        "definition": d.get("definition", ""),
                        "example": d.get("example", ""),
                    })
                    for s in d.get("synonyms", []):
                        if s and s not in syns_set:
                            syns_set.append(s)
                    if len(info["definitions"]) >= 5:
                        break
                if len(info["definitions"]) >= 5:
                    break
            info["synonyms"] = syns_set[:10]
        except Exception:
            pass
        return info

    def _google_dict_extra(self, word: str, tgt_lang: str) -> tuple[str, dict[str, list[dict]]]:
        phonetic = ""
        grouped: dict[str, list[dict]] = {}
        if time.time() < self._cooldowns["google"]:
            return phonetic, grouped
        try:
            url = (
                "https://translate.googleapis.com/translate_a/single"
                f"?client=gtx&sl=auto&tl={urllib.parse.quote(tgt_lang)}"
                f"&dt=t&dt=bd&dt=rm&q={urllib.parse.quote(word[:120])}"
            )
            raw = self._http.request(url, headers={"User-Agent": USER_AGENT}, timeout=4.0)
            data = json.loads(raw.decode("utf-8"))

            if data and len(data) > 0 and isinstance(data[0], list):
                for part in data[0]:
                    if isinstance(part, list) and len(part) >= 4 and part[3]:
                        phonetic = str(part[3]).strip()
                        break

            if data and len(data) > 1 and isinstance(data[1], list):
                for block in data[1]:
                    if not isinstance(block, list) or len(block) < 2:
                        continue
                    pos_raw = str(block[0]).strip()
                    pos_vi = POS_LABELS_VI.get(pos_raw.lower(), pos_raw.capitalize())
                    entries = block[1] if isinstance(block[1], list) else []
                    for w in entries[:6]:
                        grouped.setdefault(pos_vi, []).append({"target": str(w), "back": []})
        except urllib.error.HTTPError as e:
            if e.code in (429, 403):
                self._cooldowns["google"] = time.time() + 180
        except Exception:
            pass
        return phonetic, grouped

    def lookup(self, query: str, ocr_lang: str = "en-US") -> dict:
        word = re.sub(r"\s+", " ", query.strip())
        if not word:
            return {"word": "", "main_meaning": ""}

        if VIETNAMESE_CHARS_RE.search(word):
            src_code, tgt_code = "vi", "en"
            direction = "Việt → Anh"
        elif re.search(r"[\u3040-\u30ff]", word):
            src_code, tgt_code = "ja", "vi"
            direction = "Nhật → Việt"
        elif re.search(r"[\uac00-\ud7af]", word):
            src_code, tgt_code = "ko", "vi"
            direction = "Hàn → Việt"
        elif CJK_CHARS_RE.search(word):
            src_code = "zh-Hant" if ocr_lang == "zh-Hant" else "zh-Hans"
            tgt_code = "vi"
            direction = "Trung (Phồn) → Việt" if src_code == "zh-Hant" else "Trung (Giản) → Việt"
        elif re.fullmatch(r"[A-Za-z0-9\s'\-\.,!?]+", word):
            src_code, tgt_code = "en", "vi"
            direction = "Anh → Việt"
        else:
            lang_map = {"en-US": "en", "ja": "ja", "zh-Hans": "zh-Hans", "zh-Hant": "zh-Hant", "ko": "ko"}
            src_code = lang_map.get(ocr_lang, "en")
            tgt_code = "vi"
            direction = f"{src_code.upper()} → VI"

        main_meaning = self.translate(word, src_code, tgt_code)

        pos_groups = {}
        if len(word.split()) <= 4:
            pos_groups = self._edge_dict_lookup(word, src_code, tgt_code)

        en_info = {"phonetic": "", "definitions": [], "synonyms": []}
        if src_code == "en":
            en_info = self._free_en_dict(word)
        elif tgt_code == "en" and main_meaning and len(main_meaning.split()) <= 2:
            en_info = self._free_en_dict(main_meaning)

        phonetic = en_info["phonetic"]
        if not phonetic and src_code in ("zh-Hans", "zh-Hant"):
            phonetic = self._edge_transliterate_zh(word, src_code)

        if not pos_groups or (not phonetic and src_code in ("ja", "zh-Hans", "zh-Hant", "ko")):
            g_phonetic, g_groups = self._google_dict_extra(word, tgt_code)
            if not phonetic and g_phonetic:
                phonetic = g_phonetic
            if not pos_groups and g_groups:
                pos_groups = g_groups

        return {
            "word": word,
            "direction": direction,
            "main_meaning": main_meaning,
            "phonetic": phonetic,
            "pos_groups": pos_groups,
            "definitions": en_info["definitions"],
            "synonyms": en_info["synonyms"],
        }