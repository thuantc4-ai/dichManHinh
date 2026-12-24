import re

APP_VERSION = "1.1.0"
# Đổi thành "ten-github-cua-ban/ten-repo" sau khi tạo repo GitHub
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