import re
import time
import json
import urllib.parse
import urllib.request
import urllib.error

from config import USER_AGENT, VIETNAMESE_CHARS_RE, POS_LABELS_VI


class MultiTranslator:
    """
    Dịch giữ nguyên từng dòng và hỗ trợ tra từ điển:
    1. Microsoft Edge Translator + Edge Dictionary Lookup
    2. Google Translate (dự phòng + dữ liệu từ loại)
    3. MyMemory API (dự phòng cuối)
    """
    def __init__(self):
        self._edge_token = None
        self._edge_token_exp = 0.0
        self._cooldowns = {"edge": 0.0, "google": 0.0, "mymemory": 0.0}

    def _get_edge_token(self, force: bool = False) -> str:
        now = time.time()
        if not force and self._edge_token and now < self._edge_token_exp:
            return self._edge_token
        req = urllib.request.Request(
            "https://edge.microsoft.com/translate/auth",
            headers={"User-Agent": USER_AGENT},
        )
        with urllib.request.urlopen(req, timeout=5) as resp:
            self._edge_token = resp.read().decode("utf-8").strip()
        self._edge_token_exp = now + 480
        return self._edge_token

    def _translate_edge(self, text: str, target_lang: str) -> str:
        raw_lines = text.split("\n")
        non_empty = [(i, line) for i, line in enumerate(raw_lines) if line.strip()]
        if not non_empty:
            return ""

        result_lines = [""] * len(raw_lines)
        batch_size = 25
        for start in range(0, len(non_empty), batch_size):
            batch = non_empty[start:start + batch_size]
            body = json.dumps([{"Text": line[:1000]} for _, line in batch]).encode("utf-8")

            translated_batch = None
            for attempt in range(2):
                token = self._get_edge_token(force=(attempt == 1))
                url = (
                    "https://api-edge.cognitive.microsofttranslator.com/translate"
                    f"?api-version=3.0&to={urllib.parse.quote(target_lang)}"
                )
                req = urllib.request.Request(
                    url,
                    data=body,
                    headers={
                        "Authorization": f"Bearer {token}",
                        "Content-Type": "application/json; charset=utf-8",
                        "User-Agent": USER_AGENT,
                    },
                    method="POST",
                )
                try:
                    with urllib.request.urlopen(req, timeout=6) as resp:
                        translated_batch = json.loads(resp.read().decode("utf-8"))
                    break
                except urllib.error.HTTPError as e:
                    if e.code == 401 and attempt == 0:
                        continue
                    raise

            if translated_batch:
                for (orig_idx, _), item in zip(batch, translated_batch):
                    result_lines[orig_idx] = item["translations"][0]["text"].strip()

        return "\n".join(result_lines).strip()

    def _translate_google(self, text: str, target_lang: str) -> str:
        url = (
            "https://translate.googleapis.com/translate_a/single"
            f"?client=gtx&sl=auto&tl={urllib.parse.quote(target_lang)}&dt=t"
        )
        body = urllib.parse.urlencode({"q": text[:4000]}).encode("utf-8")
        req = urllib.request.Request(
            url,
            data=body,
            headers={
                "User-Agent": USER_AGENT,
                "Content-Type": "application/x-www-form-urlencoded;charset=utf-8",
            },
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=6) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        if data and data[0]:
            return "".join(part[0] for part in data[0] if part and part[0]).strip()
        return ""

    def _translate_mymemory(self, text: str, source_lang: str, target_lang: str) -> str:
        lang_map = {"en-US": "en", "ja": "ja", "zh-Hans": "zh-CN", "ko": "ko", "vi": "vi"}
        src = lang_map.get(source_lang, "en")
        out_lines = []
        for line in text.split("\n")[:15]:
            if not line.strip():
                out_lines.append("")
                continue
            url = (
                "https://api.mymemory.translated.net/get"
                f"?q={urllib.parse.quote(line[:450])}"
                f"&langpair={urllib.parse.quote(src)}|{urllib.parse.quote(target_lang)}"
            )
            req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
            with urllib.request.urlopen(req, timeout=5) as resp:
                data = json.loads(resp.read().decode("utf-8"))
            if data.get("responseStatus") == 200:
                out_lines.append(data["responseData"]["translatedText"].strip())
            else:
                raise urllib.error.HTTPError(url, 429, "MyMemory limit", {}, None)
        return "\n".join(out_lines).strip()

    def translate(self, text: str, source_lang: str = "en-US", target_lang: str = "vi") -> str:
        now = time.time()
        last_err = None

        providers = [
            ("edge", lambda: self._translate_edge(text, target_lang)),
            ("google", lambda: self._translate_google(text, target_lang)),
            ("mymemory", lambda: self._translate_mymemory(text, source_lang, target_lang)),
        ]

        for name, fn in providers:
            if now < self._cooldowns[name]:
                continue
            try:
                res = fn()
                if res:
                    return res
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
            req = urllib.request.Request(
                url,
                data=body,
                headers={
                    "Authorization": f"Bearer {token}",
                    "Content-Type": "application/json; charset=utf-8",
                    "User-Agent": USER_AGENT,
                },
                method="POST",
            )
            with urllib.request.urlopen(req, timeout=5) as resp:
                data = json.loads(resp.read().decode("utf-8"))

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
            req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
            with urllib.request.urlopen(req, timeout=5) as resp:
                data = json.loads(resp.read().decode("utf-8"))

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
            req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
            with urllib.request.urlopen(req, timeout=4) as resp:
                data = json.loads(resp.read().decode("utf-8"))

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
        else:
            lang_map = {"en-US": "en", "ja": "ja", "zh-Hans": "zh-Hans", "ko": "ko"}
            if re.fullmatch(r"[A-Za-z0-9\s'\-\.,!?]+", word):
                src_code = "en"
            else:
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
        if not pos_groups or (not phonetic and src_code in ("ja", "zh-Hans", "ko")):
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