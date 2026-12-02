from __future__ import annotations

import hashlib
import re
import unicodedata
from dataclasses import dataclass, field
from pathlib import Path

from vi_text import find_known_locations, normalize_text, split_sentences

# Schema gợi ý (CHO SẴN): các field mà câu hỏi recall trong `lab/raw-data/` cần tới.
# Không bắt buộc lưu đúng dạng key-value này (lưu câu khẳng định nguyên văn rồi truy xuất
# theo từ khoá cũng được); tách fact thành field có cấu trúc là hướng bonus "Entity extraction".
PROFILE_FIELDS = {
    "name": "Tên",
    "location": "Nơi ở hiện tại",
    "profession": "Nghề nghiệp hiện tại",
    "response_style": "Style trả lời mong muốn",
    "interests": "Mối quan tâm kỹ thuật",
    "favorite_drink": "Đồ uống yêu thích",
    "favorite_food": "Món ăn yêu thích",
    "pet": "Thú cưng",
}

# Field dạng danh sách: fact mới được gộp vào (không ghi đè) vì preference tích luỹ dần.
MERGE_FIELDS = {"response_style", "interests"}
LIST_SEPARATOR = "; "
MAX_LIST_ITEMS = 6


def estimate_tokens(text: str) -> int:
    """Ước lượng token dùng chung cho mọi agent: ~4 ký tự / token, chuỗi rỗng = 0."""

    stripped = (text or "").strip()
    if not stripped:
        return 0
    return max(1, len(stripped) // 4)


def _fold(text: str) -> str:
    return unicodedata.normalize("NFC", text or "").casefold()


@dataclass
class UserProfileStore:
    """Persistent storage for `User.md`: một file markdown cho mỗi user dưới `root_dir`."""

    root_dir: Path

    def path_for(self, user_id: str) -> Path:
        raw = str(user_id)
        slug = re.sub(r"[^A-Za-z0-9_-]", "_", raw)
        if slug != raw or not slug:
            # ID đã bị đổi ký tự: thêm hash để hai ID khác nhau không bao giờ trùng file.
            digest = hashlib.sha256(raw.encode("utf-8")).hexdigest()[:8]
            slug = f"{slug}-{digest}" if slug else digest
        return Path(self.root_dir) / slug / "User.md"

    def read_text(self, user_id: str) -> str:
        path = self.path_for(user_id)
        if not path.exists():
            return ""
        return path.read_text(encoding="utf-8")

    def write_text(self, user_id: str, content: str) -> Path:
        path = self.path_for(user_id)
        path.parent.mkdir(parents=True, exist_ok=True)
        # newline="" giữ nguyên byte để file_size khớp với nội dung đã ghi trên mọi OS.
        with path.open("w", encoding="utf-8", newline="") as handle:
            handle.write(content)
        return path

    def edit_text(self, user_id: str, search_text: str, replacement: str) -> bool:
        if not search_text:
            return False
        text = self.read_text(user_id)
        if search_text not in text:
            return False
        self.write_text(user_id, text.replace(search_text, replacement, 1))
        return True

    def file_size(self, user_id: str) -> int:
        path = self.path_for(user_id)
        return path.stat().st_size if path.exists() else 0

    # ---- helper có cấu trúc trên User.md (mỗi field một dòng `- key: value`) ----

    def facts(self, user_id: str) -> dict[str, str]:
        return parse_profile(self.read_text(user_id))

    def upsert_facts(self, user_id: str, updates: dict[str, str]) -> bool:
        """Ghi fact vào User.md; correction thay đúng dòng cũ bằng `edit_text`. Trả về có thay đổi không."""

        changed = False
        for key, value in updates.items():
            value = value.strip()
            if not value:
                continue
            current = self.facts(user_id)
            if key in MERGE_FIELDS:
                value = merge_list_values(current.get(key, ""), value)
            if current.get(key) == value:
                continue
            new_line = f"- {key}: {value}"
            if key in current:
                # Correction: thay đúng dòng cũ, không giữ giá trị lỗi thời trong file.
                self.edit_text(user_id, f"- {key}: {current[key]}", new_line)
            else:
                text = self.read_text(user_id)
                if not text.strip():
                    text = "# User Profile\n\n"
                elif not text.endswith("\n"):
                    text += "\n"
                self.write_text(user_id, text + new_line + "\n")
            changed = True
        return changed


_PROFILE_LINE = re.compile(r"^- ([a-z_]+): (.+)$")


def parse_profile(text: str) -> dict[str, str]:
    facts: dict[str, str] = {}
    for line in (text or "").splitlines():
        match = _PROFILE_LINE.match(line.strip())
        if match:
            facts[match.group(1)] = match.group(2).strip()
    return facts


def merge_list_values(existing: str, incoming: str) -> str:
    items: list[str] = []
    seen: set[str] = set()
    for chunk in (existing, incoming):
        for item in (chunk or "").split(LIST_SEPARATOR.strip()):
            item = item.strip()
            if item and _fold(item) not in seen:
                seen.add(_fold(item))
                items.append(item)
    return LIST_SEPARATOR.join(items[-MAX_LIST_ITEMS:])


def merge_facts(base: dict[str, str], updates: dict[str, str]) -> dict[str, str]:
    """Gộp fact theo thứ tự thời gian: field đơn ghi đè (correction), field danh sách được hợp."""

    result = dict(base)
    for key, value in updates.items():
        result[key] = merge_list_values(result.get(key, ""), value) if key in MERGE_FIELDS else value
    return result


# ---------------------------------------------------------------------------
# Trích fact từ câu nói của user
# ---------------------------------------------------------------------------

_REQUEST_PATTERNS = (
    r"^(?:bạn\s+)?(?:hãy\s+)?(?:nhắc|tóm tắt|cho mình biết|kể lại)",
    r"nhắc lại giúp",
    r"nhớ lại xem",
    r"\blà gì\b",
    r"\bở đâu\b",
    r"phải không",
    r"\bcó biết\b",
    r"\b(?:sẽ|lát nữa|sau đó)\b.*\bhỏi\b",
    r"\bhỏi (?:lại|tiếp)\b",
)


def is_question(sentence: str) -> bool:
    """Câu hỏi / yêu cầu nhắc lại: không được lưu thành fact."""

    text = _fold(normalize_text(sentence))
    if not text:
        return False
    if text.endswith("?"):
        return True
    return any(re.search(pattern, text) for pattern in _REQUEST_PATTERNS)


_CLAUSE_SPLIT = re.compile(r"[,;:]|\s(?:nhưng|chứ|dù|mặc dù|song)\s", re.IGNORECASE)


def _clauses(sentence: str) -> list[str]:
    return [part.strip() for part in _CLAUSE_SPLIT.split(sentence) if part and part.strip()]


_LOCATION_CUE = re.compile(r"(?:^|\s)(?:ở|sống|chuyển|về|tại)(?:\s|$)")
_LOCATION_STALE = (
    "không còn", "không sống", "không ở", "trước đó", "lúc đầu", "từng", "nhắc", "nếu",
    "đừng", "thay vì", "không phải", "đã từng",
)
_LOCATION_NOISE = ("đi họp", "họp", "công tác", "du lịch", "chỉ là", "đùa", "ghé", "thăm")


def _extract_location(sentence: str) -> str | None:
    found: str | None = None
    for clause in _clauses(sentence):
        folded = _fold(clause)
        if any(noise in folded for noise in _LOCATION_NOISE):
            continue
        for name, pos in find_known_locations(clause):
            prefix = folded[:pos]
            if any(marker in prefix for marker in _LOCATION_STALE):
                continue
            if re.search(r"\btừ\s*$", prefix):  # "từ Huế sang Đà Nẵng": nơi cũ
                continue
            if not (_LOCATION_CUE.search(prefix) or "nơi ở" in prefix):
                continue
            found = name
    return found


_ROLE_NOUN = (
    r"(?:engineer|developer|dev|manager|scientist|designer|analyst|architect|researcher|"
    r"consultant|lead|intern|tester|administrator|admin|specialist|officer)"
)
_ROLE_VI = r"(?:kỹ sư(?:\s+[\w-]+){0,2}|lập trình viên|giáo viên|giảng viên|bác sĩ|kế toán|nhà thiết kế|sinh viên|y tá|luật sư)"
_PROFESSION_PATTERN = re.compile(
    r"(?:làm|là|sang|nghề(?:\s+nghiệp)?)\s+(?:nghề\s+|một\s+|vị trí\s+)?"
    r"((?:[A-Za-z][A-Za-z0-9+./-]*\s+){0,3}?" + _ROLE_NOUN + r"|" + _ROLE_VI + r")(?!\w)",
    re.IGNORECASE,
)
_PROFESSION_STALE = (
    "không còn", "không phải", "đùa", "từng", "cũ", "trước đây", "đừng", "nếu", "thay vì",
    "muốn làm", "định", "mơ",
)


def _extract_profession(sentence: str) -> str | None:
    found: str | None = None
    for clause in _clauses(sentence):
        folded = _fold(clause)
        if any(marker in folded for marker in _PROFESSION_STALE):
            continue
        for match in _PROFESSION_PATTERN.finditer(clause):
            found = normalize_text(match.group(1))
    return found


_NAME_PATTERN = re.compile(
    r"(?:(?:mình|tôi|em|tớ)\s+tên\s+(?:là\s+)?|tên\s+(?:của\s+)?(?:mình|tôi|em|tớ)\s+là\s+|(?:^|\s)tên là\s+)(.+)",
    re.IGNORECASE,
)
_PET_WORDS = ("nuôi", "corgi", "chó", "mèo", "thú cưng", "bé ")


def _extract_name(sentence: str) -> str | None:
    match = _NAME_PATTERN.search(sentence)
    if not match:
        return None
    if any(word in _fold(sentence[: match.start()]) for word in _PET_WORDS):
        return None
    tokens: list[str] = []
    for token in re.split(r"\s+", match.group(1)):
        word = token.strip(",.;:!?\"'()")
        if not word or not word[0].isupper():
            break
        tokens.append(word)
        if token != word:  # gặp dấu câu: kết thúc tên
            break
    return " ".join(tokens) or None


_VALUE_STOP = re.compile(
    r"[,.;!?]|\s(?:như|nhưng|mỗi|vì|để|và|rồi|khi|lúc|buổi|hằng|hàng|nữa|thì)(?:\s|$)",
    re.IGNORECASE,
)


def _cut_value(text: str) -> str:
    return normalize_text(_VALUE_STOP.split(text, maxsplit=1)[0])


_DRINK_PATTERNS = (
    re.compile(r"(?:đồ|thức)\s+uống\s+(?:yêu thích|ưa thích|ruột)(?:\s+(?:của\s+)?(?:mình|tôi|em))?\s+(?:vẫn\s+)?là\s+(.+)", re.I),
    re.compile(r"(?:thích|vẫn|hay|thường|nghiện)\s+uống\s+(.+)", re.I),
)
_FOOD_PATTERNS = (
    re.compile(r"món\s+(?:ăn\s+)?(?:yêu thích|ưa thích|ruột|khoái khẩu)(?:\s+(?:của\s+)?(?:mình|tôi|em))?\s+(?:vẫn\s+)?là\s+(.+)", re.I),
    re.compile(r"(?:thích|mê)\s+ăn\s+(.+)", re.I),
)
_PET_PATTERN = re.compile(r"nuôi\s+(?:một\s+|hai\s+|ba\s+)?(?:bé\s+|con\s+|chú\s+|em\s+)?(.+)", re.I)


def _first_pattern_value(patterns, sentence: str) -> str | None:
    folded = _fold(sentence)
    if any(neg in folded for neg in ("không thích", "không còn", "bỏ", "đừng")):
        return None
    for pattern in patterns:
        match = pattern.search(sentence)
        if match:
            value = _cut_value(match.group(1))
            if value:
                return value
    return None


def _extract_pet(sentence: str) -> str | None:
    match = _PET_PATTERN.search(sentence)
    if not match or "không còn" in _fold(sentence):
        return None
    value = re.split(r"[,.;!?]|\s(?:và|nhưng|vì)\s", match.group(1), maxsplit=1)[0]
    return normalize_text(value) or None


_STYLE_CUE = ("trả lời", "giải thích", "style", "trình bày")
_STYLE_VERB = ("muốn", "thích", "hãy", "giữ", "nên", "ưu tiên", "cần")
_STYLE_NEG = ("đừng", "không muốn", "không thích", "không cần")


def _extract_style(sentence: str) -> str | None:
    folded = _fold(sentence)
    if not any(cue in folded for cue in _STYLE_CUE) or not any(verb in folded for verb in _STYLE_VERB):
        return None
    tags: list[str] = []
    for clause in _clauses(folded):
        if any(neg in clause for neg in _STYLE_NEG):
            continue
        numbered = re.search(r"(\d+)\s*bullet", clause)
        if numbered:
            tags.append(f"{numbered.group(1)} bullet")
        elif "bullet" in clause:
            tags.append("bullet")
        if re.search(r"\bngắn\b|\bgọn\b", clause):
            tags.append("ngắn gọn")
        if "rõ ý" in clause:
            tags.append("rõ ý")
        if "có cấu trúc" in clause:
            tags.append("có cấu trúc")
        example = re.search(r"ví dụ thực (tế|chiến)", clause)
        if example:
            tags.append(f"có ví dụ thực {example.group(1)}")
        if "trade-off" in clause:
            tags.append("nhấn trade-off")
    unique = list(dict.fromkeys(tags))
    return LIST_SEPARATOR.join(unique) or None


_INTEREST_PATTERN = re.compile(
    r"(?<!giải )(?<!yêu )(?:thích|quan tâm(?:\s+nhiều)?(?:\s+(?:đến|tới))?|đam mê)\s+(.+)", re.IGNORECASE
)


def _extract_interests(sentence: str) -> str | None:
    if "không thích" in _fold(sentence) or "không quan tâm" in _fold(sentence):
        return None
    match = _INTEREST_PATTERN.search(sentence)
    if not match:
        return None
    body = re.split(r"[.;!?]|\s(?:vì|để|khi|hơn|nhưng)\s", match.group(1), maxsplit=1)[0]
    items: list[str] = []
    for item in re.split(r",\s*(?:và\s+)?|\s+và\s+", body):
        words = item.strip().split()
        if words and words[0][0].isupper():
            items.append(" ".join(words[:3]))
    return LIST_SEPARATOR.join(dict.fromkeys(items)) or None


_EXTRACTORS = (
    ("name", _extract_name),
    ("location", _extract_location),
    ("profession", _extract_profession),
    ("response_style", _extract_style),
    ("interests", _extract_interests),
    ("favorite_drink", lambda s: _first_pattern_value(_DRINK_PATTERNS, s)),
    ("favorite_food", lambda s: _first_pattern_value(_FOOD_PATTERNS, s)),
    ("pet", _extract_pet),
)


def extract_profile_updates(message: str) -> dict[str, str]:
    """Tách fact ổn định theo `PROFILE_FIELDS` từ câu khẳng định của user.

    - Bỏ câu hỏi / yêu cầu nhắc lại.
    - Đính chính: giá trị bị đánh dấu "không còn", "lúc đầu", "từ X sang" bị bỏ; giá trị sau cùng thắng.
    - Nhiễu: mệnh đề "chỉ là câu đùa", "nơi đi họp" không thay fact thật.
    """

    facts: dict[str, str] = {}
    for sentence in split_sentences(message):
        if is_question(sentence):
            continue
        for key, extractor in _EXTRACTORS:
            value = extractor(sentence)
            if value:
                facts = merge_facts(facts, {key: value})
    return facts


# ---------------------------------------------------------------------------
# Trả lời từ fact (dùng chung cho Baseline và Advanced ở chế độ offline)
# ---------------------------------------------------------------------------

_FIELD_QUERIES = {
    "name": (r"\btên\b", r"là ai"),
    "location": (r"ở đâu", r"nơi ở", r"\bsống\b", r"đang ở", r"còn ở"),
    "profession": (r"\bnghề\b", r"làm gì", r"công việc"),
    "response_style": (r"\bstyle\b", r"trả lời", r"văn phong"),
    "interests": (r"quan tâm", r"sở thích"),
    "favorite_drink": (r"\buống\b",),
    "favorite_food": (r"\bmón\b", r"\băn\b"),
    "pet": (r"\bnuôi\b", r"thú cưng", r"con gì"),
}


def requested_fields(question: str) -> list[str]:
    folded = _fold(question)
    fields = [key for key, patterns in _FIELD_QUERIES.items() if any(re.search(p, folded) for p in patterns)]
    if not fields and re.search(r"về mình|là ai|tóm tắt", folded):
        fields = ["name", "profession", "location", "interests"]
    return fields


def answer_from_facts(facts: dict[str, str], message: str) -> str:
    """Câu trả lời xác định: chỉ in giá trị hiện tại của field được hỏi (không in cả profile)."""

    if not any(is_question(sentence) for sentence in split_sentences(message)):
        return "Đã ghi nhận."
    fields = requested_fields(message)
    if not fields:
        return "Mình chưa rõ bạn muốn hỏi thông tin nào."
    lines = []
    for key in fields:
        value = facts.get(key)
        label = PROFILE_FIELDS[key]
        lines.append(f"- {label}: {value.replace(LIST_SEPARATOR, ', ')}" if value else f"- {label}: chưa có thông tin")
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# Compact memory
# ---------------------------------------------------------------------------

SNIPPET_CHARS = 60


def _snippet(message: dict[str, str]) -> str:
    content = normalize_text(message.get("content", ""))
    if len(content) > SNIPPET_CHARS:
        content = content[:SNIPPET_CHARS].rstrip() + "…"
    return f"{message.get('role', 'user')}: {content}"


def _render_summary(facts: dict[str, str], snippets: list[str]) -> str:
    parts = []
    if facts:
        parts.append("Facts: " + "; ".join(f"{k}={v.replace(LIST_SEPARATOR, ', ')}" for k, v in facts.items()))
    if snippets:
        parts.append("Earlier: " + " | ".join(snippets))
    return "\n".join(parts)


def _facts_from_messages(messages: list[dict[str, str]]) -> dict[str, str]:
    facts: dict[str, str] = {}
    for message in messages:
        if message.get("role", "user") == "user":
            facts = merge_facts(facts, extract_profile_updates(message.get("content", "")))
    return facts


def summarize_messages(messages: list[dict[str, str]], max_items: int = 6) -> str:
    """Summary heuristic có giới hạn: fact đã trích (không bị cắt) + tối đa `max_items` trích đoạn ngắn."""

    snippets = [_snippet(m) for m in messages][-max_items:] if max_items > 0 else []
    return _render_summary(_facts_from_messages(messages), snippets)


@dataclass
class CompactMemoryManager:
    """Compact memory cho thread dài: giữ recent nguyên văn, dồn phần cũ vào summary có giới hạn."""

    threshold_tokens: int
    keep_messages: int
    state: dict[str, dict[str, object]] = field(default_factory=dict)
    max_snippets: int = 4
    # Phần có cấu trúc của summary, để summary mới kế thừa fact cũ qua nhiều lần nén.
    _summary_facts: dict[str, dict[str, str]] = field(default_factory=dict, repr=False)
    _summary_snippets: dict[str, list[str]] = field(default_factory=dict, repr=False)

    def _thread(self, thread_id: str) -> dict[str, object]:
        if thread_id not in self.state:
            self.state[thread_id] = {"messages": [], "summary": "", "compactions": 0}
        return self.state[thread_id]

    def _context_tokens(self, thread: dict[str, object]) -> int:
        messages = thread["messages"]  # type: ignore[assignment]
        return estimate_tokens(str(thread["summary"])) + sum(estimate_tokens(m["content"]) for m in messages)

    def append(self, thread_id: str, role: str, content: str) -> None:
        thread = self._thread(thread_id)
        messages: list[dict[str, str]] = thread["messages"]  # type: ignore[assignment]
        messages.append({"role": role, "content": content})
        keep = max(0, self.keep_messages)
        if self._context_tokens(thread) > self.threshold_tokens and len(messages) > keep:
            self._compact(thread_id, thread, keep)

    def _compact(self, thread_id: str, thread: dict[str, object], keep: int) -> None:
        messages: list[dict[str, str]] = thread["messages"]  # type: ignore[assignment]
        cut = len(messages) - keep
        older, recent = messages[:cut], messages[cut:]
        facts = merge_facts(self._summary_facts.get(thread_id, {}), _facts_from_messages(older))
        snippets = (self._summary_snippets.get(thread_id, []) + [_snippet(m) for m in older])[-self.max_snippets :]
        self._summary_facts[thread_id] = facts
        self._summary_snippets[thread_id] = snippets
        thread["messages"] = list(recent)
        thread["summary"] = _render_summary(facts, snippets)
        thread["compactions"] = int(thread["compactions"]) + 1

    def context(self, thread_id: str) -> dict[str, object]:
        thread = self.state.get(thread_id)
        if thread is None:
            return {"messages": [], "summary": "", "compactions": 0}
        return {
            "messages": [dict(m) for m in thread["messages"]],  # type: ignore[union-attr]
            "summary": str(thread["summary"]),
            "compactions": int(thread["compactions"]),
        }

    def compaction_count(self, thread_id: str) -> int:
        thread = self.state.get(thread_id)
        return int(thread["compactions"]) if thread else 0
