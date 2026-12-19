import json
from pathlib import Path

from shibaclaw.agent.checkpoint_manager import CheckpointManager


def _write_checkpoint(tmp_path: Path, session_key: str, data: object) -> None:
    checkpoint_dir = tmp_path / "memory" / "checkpoints"
    checkpoint_dir.mkdir(parents=True)
    (checkpoint_dir / f"{session_key}.json").write_text(json.dumps(data), encoding="utf-8")


def test_checkpoint_manager_save_load_delete(tmp_path: Path):
    mgr = CheckpointManager(tmp_path)
    session_key = "test_session_123"
    messages = [
        {"role": "system", "content": "System prompt"},
        {"role": "user", "content": "Hello"},
        {"role": "assistant", "content": "Hi there!"},
    ]
    iteration = 2
    metadata = {"model": "test-model"}

    # 1. Save checkpoint
    assert mgr.save_checkpoint(session_key, messages, iteration, metadata)

    # Verify file exists
    checkpoint_file = tmp_path / "memory" / "checkpoints" / f"{session_key}.json"
    assert checkpoint_file.is_file()

    # 2. Load checkpoint
    loaded = mgr.load_checkpoint(session_key)
    assert loaded is not None
    loaded_messages, loaded_iteration, loaded_metadata = loaded
    assert loaded_messages == messages
    assert loaded_iteration == iteration
    assert loaded_metadata == metadata

    # 3. Delete checkpoint
    assert mgr.delete_checkpoint(session_key)
    assert not checkpoint_file.is_file()

    # Load after delete should be None
    assert mgr.load_checkpoint(session_key) is None

def test_checkpoint_manager_load_nonexistent(tmp_path: Path):
    mgr = CheckpointManager(tmp_path)
    assert mgr.load_checkpoint("nonexistent") is None

def test_checkpoint_manager_delete_nonexistent(tmp_path: Path):
    mgr = CheckpointManager(tmp_path)
    assert not mgr.delete_checkpoint("nonexistent")


def test_checkpoint_manager_does_not_persist_ordered_content_blocks(tmp_path: Path):
    mgr = CheckpointManager(tmp_path)
    messages = [
        {"role": "system", "content": "System prompt"},
        {
            "role": "user",
            "content": "Hello",
            "content_blocks": [{"type": "text", "text": "Hello"}],
        },
        {
            "role": "assistant",
            "content": None,
            "thinking_blocks": [{"type": "thinking", "text": "t", "signature": "s"}],
            "content_blocks": [{"type": "thinking", "thinking": "t", "signature": "s"}],
        },
        {
            "role": "tool",
            "content": "result",
            "content_blocks": [{"type": "tool_result", "tool_use_id": "call_1"}],
        },
    ]

    assert mgr.save_checkpoint("ordered", messages, 1)
    checkpoint_file = tmp_path / "memory" / "checkpoints" / "ordered.json"
    persisted_messages = json.loads(checkpoint_file.read_text(encoding="utf-8"))["messages"]
    loaded_messages, _, _ = mgr.load_checkpoint("ordered")

    assert persisted_messages == [
        {"role": "system", "content": "System prompt"},
        {"role": "user", "content": "Hello"},
        {"role": "assistant", "content": None},
        {"role": "tool", "content": "result"},
    ]
    assert loaded_messages == persisted_messages
    assert "content_blocks" in messages[1]
    assert "thinking_blocks" in messages[2]
    assert "content_blocks" in messages[3]


def test_checkpoint_manager_rejects_non_list_messages(tmp_path: Path):
    mgr = CheckpointManager(tmp_path)
    _write_checkpoint(tmp_path, "invalid", {"messages": {"role": "user"}})

    assert mgr.load_checkpoint("invalid") is None


def test_checkpoint_manager_rejects_messages_empty_after_filtering(tmp_path: Path):
    mgr = CheckpointManager(tmp_path)
    _write_checkpoint(tmp_path, "invalid", {"messages": [None, "message", 3]})

    assert mgr.load_checkpoint("invalid") is None


def test_checkpoint_manager_loads_checkpoint_without_leading_system_message(tmp_path: Path):
    mgr = CheckpointManager(tmp_path)
    _write_checkpoint(
        tmp_path,
        "user-first",
        {"messages": [None, {"role": "user", "content": "go"}]},
    )

    assert mgr.load_checkpoint("user-first") == (
        [{"role": "user", "content": "go"}],
        0,
        {},
    )


def test_checkpoint_manager_sanitizes_loaded_checkpoint(tmp_path: Path):
    mgr = CheckpointManager(tmp_path)
    user_message = {
        "role": "user",
        "content": "Hello",
        "thinking_blocks": ["user-value"],
        "content_blocks": ["user-value"],
    }
    assistant_message = {
        "role": "assistant",
        "content": "Hi",
        "thinking_blocks": [{"type": "thinking", "signature": "signed"}],
        "content_blocks": [{"type": "thinking", "signature": "signed"}],
    }
    tool_message = {
        "role": "tool",
        "content": "result",
        "thinking_blocks": ["tool-value"],
        "content_blocks": ["tool-value"],
    }
    _write_checkpoint(
        tmp_path,
        "old-format",
        {
            "messages": [
                {"role": "system", "content": "System prompt"},
                user_message,
                "drop me",
                assistant_message,
                tool_message,
            ],
            "iteration": "not-an-int",
            "metadata": ["not-a-dict"],
        },
    )

    loaded = mgr.load_checkpoint("old-format")

    assert loaded is not None
    loaded_messages, iteration, metadata = loaded
    assert loaded_messages == [
        {"role": "system", "content": "System prompt"},
        {"role": "user", "content": "Hello", "thinking_blocks": ["user-value"]},
        {"role": "assistant", "content": "Hi"},
        {"role": "tool", "content": "result", "thinking_blocks": ["tool-value"]},
    ]
    assert iteration == 0
    assert metadata == {}
