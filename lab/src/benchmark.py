from __future__ import annotations

import json
import tempfile
import unicodedata
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any

from tabulate import tabulate

from agent_advanced import AdvancedAgent
from agent_baseline import BaselineAgent
from config import load_config


@dataclass
class BenchmarkRow:
    agent_name: str
    agent_tokens_only: int
    prompt_tokens_processed: int
    recall_score: float
    response_quality: float
    memory_growth_bytes: int
    compactions: int


def load_conversations(path: Path) -> list[dict[str, Any]]:
    """TODO CP4: read JSON conversations from disk."""

    return json.loads(Path(path).read_text(encoding="utf-8"))


def recall_points(answer: str, expected: list[str]) -> float:
    """TODO CP4: return 0 / 0.5 / 1 depending on how many expected facts appear."""

    if not expected:
        return 0
    haystack = _norm(answer)
    hits = sum(1 for item in expected if _norm(item) in haystack)
    if hits == len(expected):
        return 1
    return 0.5 if hits else 0


def _norm(text: str) -> str:
    return unicodedata.normalize("NFC", text or "").casefold()


UNKNOWN_MARKERS = ("không biết", "chưa có thông tin", "chưa rõ")
MAX_REASONABLE_CHARS = 400


def heuristic_quality(answer: str, expected: list[str]) -> float:
    """TODO CP4: add a lightweight quality score for offline mode.

    quality = 3 * recall_points
            + 1 nếu response không rỗng
            + 1 nếu 0 < độ dài <= 400 ký tự và không chứa "không biết"/"chưa có thông tin"/"chưa rõ"
    Kẹp trong [0, 5]. Đây là heuristic chuỗi, không phải đánh giá ngữ nghĩa của model.
    """

    text = (answer or "").strip()
    score = 3 * recall_points(text, expected)
    if text:
        score += 1
        if len(text) <= MAX_REASONABLE_CHARS and not any(m in _norm(text) for m in UNKNOWN_MARKERS):
            score += 1
    return float(max(0.0, min(5.0, score)))


def run_agent_benchmark(agent_name: str, agent, conversations: list[dict[str, Any]], config) -> BenchmarkRow:
    """TODO CP4: evaluate one agent over many conversations.

    Pseudocode:
    1. For each conversation: feed its turns, then immediately ask its recall questions.
    2. Track `agent tokens only`.
    3. Track `prompt tokens processed`.
    4. Give EVERY recall question its own fresh thread. Include those turns in token totals.
    5. Compute average recall and quality.
    6. Record memory file growth and compaction count.
    """

    users = list(dict.fromkeys(conv["user_id"] for conv in conversations))
    size_before = {user: agent.memory_file_size(user) for user in users}
    threads: list[str] = []
    recall_scores: list[float] = []
    quality_scores: list[float] = []

    for conv in conversations:
        user, conv_id = conv["user_id"], conv["id"]
        train_thread = f"{conv_id}:{user}:train"
        threads.append(train_thread)
        for turn in conv["turns"]:
            agent.reply(user, train_thread, turn)
        # Recall ngay sau conversation, mỗi câu một thread mới; agent chỉ thấy câu hỏi.
        for index, item in enumerate(conv.get("recall_questions", [])):
            recall_thread = f"{conv_id}:{user}:recall:{index}"
            threads.append(recall_thread)
            answer = agent.reply(user, recall_thread, item["question"])["response"]
            expected = item.get("expected_contains", [])
            recall_scores.append(recall_points(answer, expected))
            quality_scores.append(heuristic_quality(answer, expected))

    growth = sum(agent.memory_file_size(user) - size_before[user] for user in users)
    return BenchmarkRow(
        agent_name=agent_name,
        agent_tokens_only=sum(agent.token_usage(t) for t in threads),
        prompt_tokens_processed=sum(agent.prompt_token_usage(t) for t in threads),
        recall_score=sum(recall_scores) / len(recall_scores) if recall_scores else 0.0,
        response_quality=sum(quality_scores) / len(quality_scores) if quality_scores else 0.0,
        memory_growth_bytes=growth,
        compactions=sum(agent.compaction_count(t) for t in threads),
    )


def format_rows(rows: list[BenchmarkRow]) -> str:
    """TODO CP4: print a markdown table or tabulated output."""

    headers = [
        "Agent",
        "Agent tokens only",
        "Prompt tokens processed",
        "Cross-session recall",
        "Response quality",
        "Memory growth (bytes)",
        "Compactions",
    ]
    table = [
        [
            row.agent_name,
            row.agent_tokens_only,
            row.prompt_tokens_processed,
            f"{row.recall_score:.2f}",
            f"{row.response_quality:.2f}",
            row.memory_growth_bytes,
            row.compactions,
        ]
        for row in rows
    ]
    return tabulate(table, headers=headers, tablefmt="github")


SUITES = (
    ("Standard benchmark", "conversations.json"),
    ("Long-context stress benchmark", "advanced_long_context.json"),
)


def main() -> None:
    """TODO CP4: run both benchmark suites.

    Required benchmark sections:
    - Standard benchmark from `lab/raw-data/conversations.json`
    - Long-context stress benchmark from `lab/raw-data/advanced_long_context.json`

    Compare:
    - Baseline
    - Advanced

    Keep the same output columns as listed in README.md:
    - Agent tokens only
    - Prompt tokens processed
    - Cross-session recall
    - Response quality
    - Memory growth (bytes)
    - Compactions
    """

    config = load_config(Path(__file__).resolve().parents[2])

    for title, filename in SUITES:
        conversations = load_conversations(config.base_dir / "lab/raw-data" / filename)
        turns = sum(len(c["turns"]) for c in conversations)
        questions = sum(len(c.get("recall_questions", [])) for c in conversations)
        rows = []
        for name, agent_cls in (("Baseline", BaselineAgent), ("Advanced", AdvancedAgent)):
            # Mỗi suite + agent: state tạm riêng và agent mới, nên lần chạy sau bắt đầu sạch.
            with tempfile.TemporaryDirectory() as tmp:
                suite_config = replace(config, state_dir=Path(tmp))
                agent = agent_cls(suite_config, force_offline=True)
                rows.append(run_agent_benchmark(name, agent, conversations, suite_config))
        print(f"## {title} ({len(conversations)} conversations, {turns} turns, {questions} recall questions)")
        print()
        print(format_rows(rows))
        print()


if __name__ == "__main__":
    main()
