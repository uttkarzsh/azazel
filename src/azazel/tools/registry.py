import json
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any


class ToolError(Exception):
    """An expected failure the model should see and recover from."""


@dataclass(slots=True)
class Tool:
    name: str
    description: str
    parameters: dict[str, Any]  # JSON Schema for the arguments
    fn: Callable[..., str]

    def schema(self) -> dict[str, Any]:
        return {
            "type": "function",
            "function": {
                "name": self.name,
                "description": self.description,
                "parameters": self.parameters,
            },
        }


def truncate(text: str, limit: int) -> str:
    """Keep the head and the tail."""
    if len(text) <= limit:
        return text
    half = limit // 2
    return f"{text[:half]}\n... [{len(text) - limit} chars truncated] ...\n{text[-half:]}"


class Registry:
    """Every tool in v1 is read-only. The only writes happen in plain code after the run."""

    def __init__(self, tools: list[Tool] | None = None) -> None:
        self._tools: dict[str, Tool] = {}
        for t in tools or []:
            if t.name in self._tools:
                raise ValueError(f"duplicate tool {t.name}")
            self._tools[t.name] = t

    def schemas(self) -> list[dict[str, Any]]:
        return [t.schema() for t in self._tools.values()]

    def run(self, name: str, arguments: str, limit: int) -> str:
        """Every failure becomes text for the model. Only real bugs raise."""
        tool = self._tools.get(name)
        if tool is None:
            return f"error: unknown tool {name!r}. Available: {', '.join(self._tools)}"
        try:
            args = json.loads(arguments or "{}")
        except json.JSONDecodeError as e:
            return f"error: arguments were not valid JSON ({e}). Send a JSON object."
        if not isinstance(args, dict):
            return "error: arguments must be a JSON object"
        try:
            out = tool.fn(**args)
        except ToolError as e:
            return f"error: {e}"
        except TypeError as e:  # wrong or missing argument names
            return f"error: bad arguments for {name}: {e}"
        except (OSError, ValueError) as e:  # e.g. a null byte in a path, or a name that is too long
            return f"error: {name} failed: {e}"
        return truncate(out, limit)
