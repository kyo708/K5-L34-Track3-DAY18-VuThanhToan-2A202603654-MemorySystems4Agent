from __future__ import annotations

from dataclasses import replace
from pathlib import Path

from agent_advanced import AdvancedAgent
from agent_baseline import BaselineAgent
from config import load_config
from memory_store import UserProfileStore, estimate_tokens


def make_config(tmp_path: Path):
    """Config cô lập: state nằm trong tmp_path, ngưỡng compact thấp để compact xảy ra nhanh."""

    return replace(
        load_config(tmp_path),
        state_dir=tmp_path / "state",
        compact_threshold_tokens=80,
        compact_keep_messages=2,
    )


def test_user_markdown_read_write_edit(tmp_path: Path) -> None:
    config = make_config(tmp_path)
    store = UserProfileStore(config.state_dir / "profiles")

    assert store.read_text("bao_tran") == ""
    assert store.file_size("bao_tran") == 0

    path = store.write_text("bao_tran", "- location: Quy Nhơn\n- pet: mèo Mướp\n")
    assert path.exists() and path.name == "User.md"
    assert store.edit_text("bao_tran", "Quy Nhơn", "Vũng Tàu") is True
    assert store.read_text("bao_tran") == "- location: Vũng Tàu\n- pet: mèo Mướp\n"
    assert store.edit_text("bao_tran", "Cần Thơ", "Huế") is False

    # Hai user khác nhau không đè dữ liệu của nhau, kể cả ID cần chuẩn hoá.
    store.write_text("bao.tran", "- location: Cần Thơ\n")
    assert store.path_for("bao.tran") != store.path_for("bao_tran")
    assert store.read_text("bao_tran").startswith("- location: Vũng Tàu")
    assert store.path_for("../escape").resolve().is_relative_to(store.root_dir.resolve())

    # Correction qua agent: dòng cũ bị thay, không còn giá trị cũ trong file.
    agent = AdvancedAgent(config, force_offline=True)
    agent.reply("khoa", "t1", "Mình đang sống ở Quy Nhơn. Mình làm data analyst.")
    agent.reply("khoa", "t1", "Mình không còn ở Quy Nhơn nữa, giờ mình chuyển về sống ở Vũng Tàu.")
    profile = agent.profile_store.read_text("khoa")
    assert "- location: Vũng Tàu" in profile and "Quy Nhơn" not in profile
    assert "- profession: data analyst" in profile


def test_compact_trigger(tmp_path: Path) -> None:
    config = make_config(tmp_path)
    agent = AdvancedAgent(config, force_offline=True)
    agent.reply("khoa", "long", "Mình tên là Trần Bảo Khoa.")
    for index in range(8):
        agent.reply("khoa", "long", f"Ghi chú vận hành pipeline số {index}: " + "kiểm tra log và retry job. " * 8)

    assert agent.compaction_count("long") > 0
    context = agent.compact_memory.context("long")
    summary = str(context["summary"])
    assert summary.strip()
    # Fact ở lượt đầu đã bị nén nhưng vẫn được summary giữ lại.
    assert "Trần Bảo Khoa" in summary
    # Recent giữ nguyên văn và đúng thứ tự: lượt user cuối + câu trả lời của agent.
    messages = context["messages"]
    assert len(messages) == config.compact_keep_messages
    assert messages[0]["role"] == "user" and messages[0]["content"].startswith("Ghi chú vận hành pipeline số 7")
    assert messages[1]["role"] == "assistant"
    # Thread khác không dùng chung counter.
    assert agent.compaction_count("other") == 0


def test_cross_session_recall(tmp_path: Path) -> None:
    config = make_config(tmp_path)
    advanced = AdvancedAgent(config, force_offline=True)
    baseline = BaselineAgent(config, force_offline=True)
    intro = "Chào bạn, mình tên là Trần Bảo Khoa. Mình đang sống ở Quy Nhơn và làm data analyst."
    advanced.reply("khoa", "session-1", intro)
    baseline.reply("khoa", "session-1", intro)

    # Baseline vẫn nhớ trong cùng thread.
    assert "Trần Bảo Khoa" in baseline.reply("khoa", "session-1", "Mình tên gì?")["response"]

    question = "Tên mình là gì, mình đang ở đâu và làm nghề gì?"
    restarted = AdvancedAgent(config, force_offline=True)  # instance mới, chỉ còn state trên file
    answer = restarted.reply("khoa", "session-2", question)["response"]
    assert "Trần Bảo Khoa" in answer and "Quy Nhơn" in answer and "data analyst" in answer

    forgotten = baseline.reply("khoa", "session-2", question)["response"]
    assert "Trần Bảo Khoa" not in forgotten and "Quy Nhơn" not in forgotten
    assert baseline.memory_file_size("khoa") == 0
    # User khác không thấy hồ sơ của khoa.
    other = restarted.reply("lan", "session-3", question)["response"]
    assert "Trần Bảo Khoa" not in other


def test_compact_reduces_prompt_load_on_long_thread(tmp_path: Path) -> None:
    config = make_config(tmp_path)
    baseline = BaselineAgent(config, force_offline=True)
    advanced = AdvancedAgent(config, force_offline=True)
    for index in range(30):
        text = f"Lượt {index}: mô tả dài về hệ thống giám sát mô hình và cảnh báo drift. " * 6
        baseline.reply("khoa", "long", text)
        advanced.reply("khoa", "long", text)

    base_prompt = baseline.prompt_token_usage("long")
    advanced_prompt = advanced.prompt_token_usage("long")
    assert advanced.compaction_count("long") > 0
    assert 0 < advanced_prompt < base_prompt
    # Thread dài 30 lượt: compact phải giảm đáng kể (ít nhất một nửa) so với gửi lại toàn bộ lịch sử.
    assert advanced_prompt * 2 < base_prompt
    # Agent tokens only không phụ thuộc lịch sử nên hai agent tương đương nhau.
    assert baseline.token_usage("long") > 0 and advanced.token_usage("long") > 0
    assert estimate_tokens(text) > 0
