"""Một lượt hỏi đáp: LLM tự tra cứu, soạn câu trả lời, rồi code kiểm tra trước khi gửi (mục 5)."""
import json
import time
from dataclasses import dataclass, field

from ..embedding import EmbeddingUnavailable
from ..llm.base import LLMError
from .facts import text_facts, unsupported
from .prompt import ANSWER_SCHEMA, build_system, catalog, today
from .tools import TOOLS, Toolbox

MAX_CALLS = 5
MAX_SECONDS = 30


@dataclass
class Turn:
    outcome: str
    answer: str
    error_code: str | None = None
    trace: list = field(default_factory=list)
    input_tokens: int = 0
    output_tokens: int = 0


def reply_to(question: str, history: list[dict], ctx, provider, toolbox: Toolbox, spend=lambda n: True,
             clock=time.monotonic) -> Turn:
    """spend(n) ghi nhận số token vừa dùng, trả về False khi site đã chạm trần trong ngày."""
    turn, deadline = Turn("error", ctx.busy_message), clock() + MAX_SECONDS
    for r in ctx.rules:
        toolbox.sources[f"u{r['id']}"] = text_facts(r["content"])
    toolbox.question_facts, toolbox.catalog_facts = text_facts(question), text_facts(catalog(ctx.tabs))
    try:
        session = provider.start(build_system(ctx), TOOLS, ANSWER_SCHEMA, [*history, {"role": "user", "content": question}])
        _loop(turn, session, toolbox, ctx, spend, lambda: deadline - clock())
    except LLMError as e:
        turn.error_code = e.code
    except EmbeddingUnavailable:
        turn.error_code = "EMBEDDING_UNAVAILABLE"
    turn.trace = toolbox.trace
    return turn


def _loop(turn: Turn, session, toolbox: Toolbox, ctx, spend, left) -> None:
    calls, repaired, retried = 0, False, False
    while True:
        if left() < 2:
            raise LLMError("LLM_TIMEOUT")
        calls += 1
        try:
            reply = session.step(allow_tools=calls < MAX_CALLS and left() > 10, timeout=left())
        except LLMError as e:
            turn.input_tokens += e.input_tokens
            turn.output_tokens += e.output_tokens
            within_budget = spend(e.input_tokens + e.output_tokens)
            if not e.retryable or retried or not within_budget or left() < 8 or calls >= MAX_CALLS:
                raise
            retried = True
            time.sleep(1)
            continue
        turn.input_tokens += reply.input_tokens
        turn.output_tokens += reply.output_tokens
        within_budget = spend(reply.input_tokens + reply.output_tokens)

        if reply.calls:
            if not within_budget:
                raise LLMError("DAILY_TOKENS_USED")
            if calls >= MAX_CALLS:
                raise LLMError("LLM_BAD_OUTPUT")
            results = [(c.id, toolbox.run(c.name, c.args)) for c in reply.calls]
            session.add_tool_results([(i, json.dumps(r.payload, ensure_ascii=False), r.error) for i, r in results])
            continue

        problems = check(reply.answer, toolbox)
        if not problems:
            turn.outcome, turn.answer = reply.answer["outcome"], reply.answer["answer"].strip()
            return
        toolbox.trace.append({"check": problems})
        if repaired or calls >= MAX_CALLS or left() < 8 or not within_budget:
            turn.outcome, turn.answer = "check_failed", ctx.fallback_message
            return
        repaired = True
        session.add_feedback("Câu trả lời trên chưa gửi được cho khách:\n- " + "\n- ".join(problems) +
                             "\nHãy tra lại nếu cần, rồi trả lời lại câu hỏi của khách theo đúng khuôn. Đừng nhắc tới việc sửa này.")


def check(answer: dict, toolbox: Toolbox) -> list[str]:
    """Trả về danh sách vấn đề, rỗng nghĩa là đạt."""
    text, outcome = answer["answer"].strip(), answer["outcome"]
    if not text:
        return ["Câu trả lời đang trống."]
    problems = []
    cited = [i for i in answer["source_ids"] if i in toolbox.sources]
    if outcome == "answered" and not cited:
        problems.append("Chưa có source_ids hợp lệ. Chỉ dùng mã xuất hiện trong kết quả công cụ của lượt này hoặc mã quy tắc.")
    if outcome == "no_info" and not toolbox.searched:
        problems.append("Chưa gọi search_knowledge trước khi kết luận là không có thông tin.")
    # Câu trả lời dùng dữ liệu thì con số phải nằm trong nguồn đã dẫn. Các loại khác thì được lấy từ mọi nguồn của lượt này.
    used = cited if outcome == "answered" else list(toolbox.sources)
    facts = set(toolbox.filter_values) | text_facts(today()) | {("num", sum(i[0] == "r" for i in cited))}
    # Số điện thoại trong quy tắc của chủ website thì lúc nào cũng được đưa cho khách, không cần dẫn nguồn.
    facts |= {f for i, known in toolbox.sources.items() if i[0] == "u" for f in known if f[0] == "tel"}
    for i in used:
        facts |= toolbox.sources[i]
    if outcome == "no_info":
        facts |= toolbox.question_facts
    if outcome in ("no_info", "clarify"):
        facts |= toolbox.catalog_facts
    bad = unsupported(text, facts)
    if bad:
        problems.append(f"Các con số sau không có trong nguồn đã dẫn, hoặc sai đơn vị: {', '.join(bad)}.")
    return problems
