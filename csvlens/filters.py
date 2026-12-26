"""Parse a conjunction of comparisons, never Python source."""

import operator
import re
from collections import deque

from .data import INTEGER, NUMBER, convert


COMPARISONS = {
    "==": operator.eq, "!=": operator.ne, "<": operator.lt,
    "<=": operator.le, ">": operator.gt, ">=": operator.ge,
}
ATOM = re.compile(r'''"(?:[^"\\]|\\.)*"|'(?:[^'\\]|\\.)*'|[\w.+@:%/-]+''')
TOKEN = re.compile(rf"{ATOM.pattern}|==|!=|<=|>=|\S")


class Parser:
    def __init__(self, expression):
        self.tokens = deque(TOKEN.findall(expression))

    def take(self, label):
        if not self.tokens:
            raise ValueError(f"expected {label} at end of filter")
        return self.tokens.popleft()

    def accept(self, token):
        if self.tokens and self.tokens[0].casefold() == token:
            self.tokens.popleft()
            return True
        return False

    def atom(self, label):
        token = self.take(label)
        if not ATOM.fullmatch(token):
            raise ValueError(f"expected {label}, got {token!r}")
        if token[0] in "'\"":
            return re.sub(r'''\\(["'\\])''', r"\1", token[1:-1])
        return token

    def literal(self, kind):
        text = self.atom("a value")
        if kind == "int" and NUMBER.fullmatch(text.strip()) and not INTEGER.fullmatch(text.strip()):
            kind = "float"
        return convert(text, kind)

    def choices(self, kind):
        closing = None
        if self.accept("("):
            closing = ")"
        elif self.accept("["):
            closing = "]"
        values = {self.literal(kind)}
        while self.accept(","):
            values.add(self.literal(kind))
        if closing and not self.accept(closing):
            raise ValueError(f"expected {closing!r} after in-list")
        return values

    def condition(self, types):
        name = self.atom("a column name")
        if name not in types:
            raise ValueError(f"unknown filter column {name!r}")
        kind = types[name]
        operation = self.take("an operator").casefold()
        if operation == "contains":
            if kind != "str":
                raise ValueError(f"contains requires a string column, got {name!r} ({kind})")
            target = self.atom("a substring")
        elif operation == "in":
            target = self.choices(kind)
        elif operation in COMPARISONS:
            target = self.literal(kind)
            if target is None and operation not in ("==", "!="):
                raise ValueError("use == or != to compare with null")
        else:
            raise ValueError(f"unknown filter operator {operation!r}")
        return name, operation, target


def matches(value, operation, target):
    if operation == "in":
        return value in target
    if value is None and operation not in ("==", "!="):
        return False
    if operation == "contains":
        return target in value
    return COMPARISONS[operation](value, target)


def compile_filter(expression, types):
    parser = Parser(expression)
    conditions = [parser.condition(types)]
    while parser.accept("and"):
        conditions.append(parser.condition(types))
    if parser.tokens:
        raise ValueError(f"expected 'and', got {parser.tokens[0]!r}")

    def predicate(row):
        return all(matches(convert(row[name], types[name]), operation, target)
                   for name, operation, target in conditions)

    return predicate
