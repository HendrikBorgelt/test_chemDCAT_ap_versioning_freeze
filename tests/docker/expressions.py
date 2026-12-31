"""Evaluates the expressions in ${{ }} and `if:` of a workflow with the rules of GitHub.

https://docs.github.com/en/actions/reference/workflows-and-actions/expressions
"""

from __future__ import annotations

import math
import re
from collections.abc import Callable
from typing import Any

TOKEN = re.compile(
    r"\s*(?:(?P<text>'(?:[^']|'')*')|(?P<number>\d+(?:\.\d+)?)|(?P<name>[A-Za-z_][\w-]*)|(?P<sign>&&|\|\||==|!=|[!().,]))"
)
STATUS_FUNCTIONS = ("success", "failure", "always", "cancelled")


class ExpressionError(Exception):
    pass


def is_true(value: Any) -> bool:
    return value not in (None, False, 0, "")


def to_number(value: Any) -> float:
    if value is None or value == "":
        return 0
    try:
        return float(value)
    except (TypeError, ValueError):
        return math.nan


def to_text(value: Any) -> str:
    if value is None:
        return ""
    return str(value).lower() if isinstance(value, bool) else str(value)


def equal(left: Any, right: Any) -> bool:
    """Texts are compared without regard to case. Different types are compared as numbers, so null equals '0'."""
    if isinstance(left, str) and isinstance(right, str):
        return left.lower() == right.lower()
    if type(left) is type(right):
        return left == right
    return to_number(left) == to_number(right)


class Expression:
    """Reads an expression from left to right and calculates its value on the way."""

    def __init__(
        self, text: str, contexts: dict[str, Any], functions: dict[str, Callable]
    ):
        self.text, self.contexts, self.functions = text, contexts, functions
        self.tokens: list[tuple[str, str]] = []
        position = 0
        while text[position:].strip():
            match = TOKEN.match(text, position)
            if not match:
                raise ExpressionError(f"cannot read {text!r} from {text[position:]!r}")
            self.tokens.append((match.lastgroup, match[match.lastgroup]))
            position = match.end()

    def value(self) -> Any:
        result = self.any_of()
        if self.tokens:
            raise ExpressionError(
                f"cannot read {self.text!r} from {self.tokens[0][1]!r}"
            )
        return result

    def next_is(self, *signs: str) -> str | None:
        if self.tokens and self.tokens[0][0] == "sign" and self.tokens[0][1] in signs:
            return self.tokens.pop(0)[1]
        return None

    def expect(self, sign: str) -> None:
        if not self.next_is(sign):
            raise ExpressionError(f"{sign!r} is missing in {self.text!r}")

    def any_of(self) -> Any:
        left = self.all_of()
        while self.next_is("||"):
            right = self.all_of()
            left = left if is_true(left) else right
        return left

    def all_of(self) -> Any:
        left = self.comparison()
        while self.next_is("&&"):
            right = self.comparison()
            left = right if is_true(left) else left
        return left

    def comparison(self) -> Any:
        left = self.single()
        while sign := self.next_is("==", "!="):
            left = equal(left, self.single()) == (sign == "==")
        return left

    def single(self) -> Any:
        if self.next_is("!"):
            return not is_true(self.single())
        if self.next_is("("):
            result = self.any_of()
            self.expect(")")
            return result
        if not self.tokens:
            raise ExpressionError(f"{self.text!r} ends too early")
        kind, token = self.tokens.pop(0)
        if kind == "text":
            return token[1:-1].replace("''", "'")
        if kind == "number":
            return float(token)
        if token in ("true", "false", "null"):
            return {"true": True, "false": False, "null": None}[token]
        if self.next_is("("):
            return self.call(token)
        return self.look_up(token)

    def call(self, name: str) -> Any:
        if name not in self.functions:
            raise ExpressionError(f"the function {name}() is not simulated")
        arguments = []
        while not self.next_is(")"):
            arguments.append(self.any_of())
            self.next_is(",")
        return self.functions[name](*arguments)

    def look_up(self, name: str) -> Any:
        """Unknown names are empty on GitHub. Here the first two parts must exist, to notice typing errors."""
        path = [name]
        while self.next_is("."):
            path.append(self.tokens.pop(0)[1])
        value: Any = self.contexts
        for depth, part in enumerate(path):
            if depth < 2 and (not isinstance(value, dict) or part not in value):
                raise ExpressionError(f"{'.'.join(path)} does not exist")
            value = value.get(part) if isinstance(value, dict) else None
        return value


def fill_in(text: str, contexts: dict[str, Any], functions: dict[str, Callable]) -> str:
    """Replace every ${{ expression }} in a text by its value."""
    return re.sub(
        r"\$\{\{(.*?)\}\}",
        lambda m: to_text(Expression(m[1], contexts, functions).value()),
        text,
        flags=re.S,
    )


def holds(
    condition: str | None, contexts: dict[str, Any], functions: dict[str, Callable]
) -> bool:
    """Evaluate `if:`. Without one of the status functions, everything before must have been successful."""
    condition = re.sub(
        r"^\s*\$\{\{(.*)\}\}\s*$", r"\1", condition or "success()", flags=re.S
    )
    result = is_true(Expression(condition, contexts, functions).value())
    if not re.search(rf"\b({'|'.join(STATUS_FUNCTIONS)})\(", condition):
        result = result and functions["success"]()
    return result
