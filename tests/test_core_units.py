import uuid

from app.api.v1.chat import is_answer_stream_event, sse
from app.models.usage import TokenUsage
from app.utils.quota import build_usage_payload, effective_quota, estimate_tokens


def test_sse_frame_is_valid_and_preserves_unicode():
    frame = sse({"type": "text", "content": "你好"})
    assert frame.startswith("data: {")
    assert "你好" in frame
    assert frame.endswith("\n\n")


def test_answer_stream_filter_excludes_nested_subgraphs():
    base = {
        "event": "on_chat_model_stream",
        "metadata": {"langgraph_node": "model"},
    }
    assert is_answer_stream_event({**base, "metadata": {**base["metadata"], "checkpoint_ns": "model:1"}})
    assert not is_answer_stream_event(
        {**base, "metadata": {**base["metadata"], "checkpoint_ns": "tools:1|model:2"}}
    )
    assert not is_answer_stream_event({"event": "on_tool_start", "metadata": {}})


def test_quota_helpers_handle_empty_and_account_overrides():
    assert estimate_tokens("") == 0
    assert estimate_tokens("中文") >= 1
    usage = TokenUsage(
        user_id=uuid.uuid4(),
        used_tokens=250,
        quota_tokens=1000,
        request_count=2,
    )
    assert effective_quota(usage) == 1000
    payload = build_usage_payload(usage)
    assert payload["used_tokens"] == 250
    assert payload["remaining_tokens"] == 750
    assert payload["exceeded"] is False
