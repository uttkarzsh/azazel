from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, Literal

from azazel.llm import LLMClient
from azazel.tools.registry import Registry
from azazel.trace import Tracer

Message = dict[str, Any]

EMPTY_REPLY = "Your last reply was empty. Call a tool, or give your answer in the requested format."


@dataclass(slots=True)
class RunResult:
    status: Literal["done", "step_limit", "budget"]
    final: str
    steps: int
    prompt_tokens: int
    completion_tokens: int


@dataclass
class Agent:
    llm: LLMClient
    tools: Registry
    tracer: Tracer
    max_steps: int = 20
    max_run_tokens: int = 200_000
    tool_output_chars: int = 8_000
    on_message: Callable[[Message], None] | None = None  # Day 4: persist every message

    def run(self, messages: list[Message]) -> RunResult:
        used_in = used_out = 0
        for step in range(1, self.max_steps + 1):
            resp = self.llm.chat(messages, self.tools.schemas())
            used_in += resp.prompt_tokens
            used_out += resp.completion_tokens
            self.tracer.log(
                "llm",
                step=step,
                content=resp.content,
                tool_calls=[c.name for c in resp.tool_calls],
                prompt_tokens=resp.prompt_tokens,
                completion_tokens=resp.completion_tokens,
            )

            empty = not resp.tool_calls and not (resp.content or "").strip()
            if empty:  # some models end a turn with no text and no call: that is not an answer
                self._append(messages, {"role": "user", "content": EMPTY_REPLY})
            else:
                self._append(messages, resp.as_message())

            if not resp.tool_calls and not empty:  # it answered instead of acting: we're done
                return RunResult("done", resp.content or "", step, used_in, used_out)

            for call in resp.tool_calls:  # every call MUST get a matching tool message
                result = self.tools.run(call.name, call.arguments, self.tool_output_chars)
                self.tracer.log(
                    "tool", step=step, name=call.name, args=call.arguments, result=result[:2000]
                )
                self._append(messages, {"role": "tool", "tool_call_id": call.id, "content": result})

            if used_in + used_out >= self.max_run_tokens:
                return RunResult("budget", "token budget exhausted", step, used_in, used_out)

        return RunResult("step_limit", "step limit reached", self.max_steps, used_in, used_out)

    def _append(self, messages: list[Message], msg: Message) -> None:
        messages.append(msg)
        if self.on_message:
            self.on_message(msg)
