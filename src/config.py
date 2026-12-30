import re

APP_VERSION = "1.3.1"
# Giữ nguyên đúng "ten-tai-khoan/ten-repo" GitHub của bạn
GITHUB_REPO = "thuantc4-ai/dichManHinh"

# Ẩn cửa sổ khỏi trình chụp màn hình (Windows 10 2004+)
WDA_EXCLUDEFROMCAPTURE = 0x00000011

USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
)

VIETNAMESE_CHARS_RE = re.compile(
    r"[ăâđêôơưĂÂĐÊÔƠƯàáảãạằắẳẵặầấẩẫậèéẻẽẹềếểễệìíỉĩịòóỏõọồốổỗộờớởỡợùúủũụừứửữựỳýỷỹỵ]"
)

# Nhận diện chữ Hán & xóa dấu cách thừa giữa các chữ Hán
CJK_CHARS_RE = re.compile(r"[\u4e00-\u9fff\u3400-\u4dbf]")
CJK_SPACE_RE = re.compile(
    r"(?<=[\u4e00-\u9fff\u3400-\u4dbf\u3000-\u303f\uff00-\uffef]) +"
    r"(?=[\u4e00-\u9fff\u3400-\u4dbf\u3000-\u303f\uff00-\uffef])"
)

# Danh sách mã ngôn ngữ dự phòng để khớp gói OCR Windows
OCR_LANG_FALLBACKS = {
    "en-US": ["en-US", "en-GB", "en"],
    "zh-Hans": ["zh-Hans-CN", "zh-Hans", "zh-CN", "zh-Hans-SG"],
    "zh-Hant": ["zh-Hant-TW", "zh-Hant-HK", "zh-Hant", "zh-TW", "zh-HK"],
    "ja": ["ja-JP", "ja"],
    "ko": ["ko-KR", "ko"],
}

POS_LABELS_VI = {
    "NOUN": "Danh từ",
    "VERB": "Động từ",
    "ADJ": "Tính từ",
    "ADV": "Trạng từ",
    "PRON": "Đại từ",
    "PREP": "Giới từ",
    "CONJ": "Liên từ",
    "DET": "Từ hạn định",
    "MODAL": "Động từ khuyết thiếu",
    "OTHER": "Khác",
    "noun": "Danh từ",
    "verb": "Động từ",
    "adjective": "Tính từ",
    "adverb": "Trạng từ",
    "pronoun": "Đại từ",
    "preposition": "Giới từ",
    "conjunction": "Liên từ",
    "interjection": "Thán từ",
}
