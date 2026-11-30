from __future__ import annotations

import enum as _enum
import math
import re
from typing import Any, Callable, Iterable, Sequence
from urllib.parse import urlsplit

__all__ = [
    "MISSING",
    "Field",
    "boolean",
    "custom",
    "enum",
    "floating",
    "integer",
    "string",
    "url",
]


class _Missing:
    _instance: _Missing | None = None

    def __new__(cls) -> _Missing:
        if cls._instance is None:
            cls._instance = super().__new__(cls)
        return cls._instance

    def __repr__(self) -> str:
        return "MISSING"

    def __bool__(self) -> bool:
        return False


MISSING: Any = _Missing()

Parser = Callable[[str], Any]


class Field:
    """Declarative specification of one environment variable.

    Create fields with the helper functions (:func:`string`, :func:`integer`,
    ...) rather than instantiating this class directly.
    """

    __slots__ = (
        "default",
        "description",
        "env",
        "kind",
        "name",
        "parser",
        "required",
        "secret",
        "strip",
    )

    def __init__(
        self,
        parser: Parser,
        kind: str,
        *,
        default: Any = MISSING,
        required: bool | None = None,
        secret: bool = False,
        env: str | None = None,
        description: str = "",
        strip: bool = True,
    ) -> None:
        self.parser = parser
        self.kind = kind
        self.default = default
        self.required = (default is MISSING) if required is None else required
        self.secret = secret
        self.env = env
        self.description = description
        self.name = ""
        self.strip = strip
        if self.required and default is not MISSING:
            raise TypeError("a field cannot be both required and have a default")

    def __set_name__(self, owner: type, name: str) -> None:
        self.name = name

    def __repr__(self) -> str:
        parts = [self.kind]
        if self.env:
            parts.append(f"env={self.env!r}")
        if self.default is not MISSING:
            parts.append("default=<redacted>" if self.secret else f"default={self.default!r}")
        if self.secret:
            parts.append("secret=True")
        return f"Field({', '.join(parts)})"


def _common(
    parser: Parser,
    kind: str,
    default: Any,
    required: bool | None,
    secret: bool,
    env: str | None,
    description: str,
    strip: bool = True,
) -> Any:
    return Field(
        parser,
        kind,
        default=default,
        required=required,
        secret=secret,
        env=env,
        description=description,
        strip=strip,
    )


def string(
    *,
    default: Any = MISSING,
    required: bool | None = None,
    secret: bool = False,
    env: str | None = None,
    description: str = "",
    min_length: int | None = None,
    max_length: int | None = None,
    pattern: str | None = None,
    strip: bool = True,
) -> Any:
    """A text value, optionally length- or regex-constrained."""
    rx = re.compile(pattern) if pattern is not None else None

    def parse(raw: str) -> str:
        if min_length is not None and len(raw) < min_length:
            raise ValueError(f"must be at least {min_length} characters")
        if max_length is not None and len(raw) > max_length:
            raise ValueError(f"must be at most {max_length} characters")
        if rx is not None and not rx.fullmatch(raw):
            raise ValueError(f"must match pattern {pattern!r}")
        return raw

    return _common(parse, "string", default, required, secret, env, description, strip)


def _bounded(value: float, minimum: float | None, maximum: float | None) -> None:
    if minimum is not None and value < minimum:
        raise ValueError(f"must be >= {minimum}")
    if maximum is not None and value > maximum:
        raise ValueError(f"must be <= {maximum}")


def integer(
    *,
    default: Any = MISSING,
    required: bool | None = None,
    secret: bool = False,
    env: str | None = None,
    description: str = "",
    min: int | None = None,
    max: int | None = None,
) -> Any:
    """A base-10 integer (underscores allowed, e.g. ``10_000``)."""

    def parse(raw: str) -> int:
        if not re.fullmatch(r"[+-]?\d+(_\d+)*", raw):
            raise ValueError("must be an integer")
        value = int(raw)
        _bounded(value, min, max)
        return value

    return _common(parse, "integer", default, required, secret, env, description)


def floating(
    *,
    default: Any = MISSING,
    required: bool | None = None,
    secret: bool = False,
    env: str | None = None,
    description: str = "",
    min: float | None = None,
    max: float | None = None,
    allow_nan: bool = False,
) -> Any:
    """A float. NaN and infinities are rejected unless ``allow_nan``."""

    def parse(raw: str) -> float:
        try:
            value = float(raw)
        except ValueError:
            raise ValueError("must be a number") from None
        if not allow_nan and not math.isfinite(value):
            raise ValueError("must be a finite number")
        _bounded(value, min, max)
        return value

    return _common(parse, "float", default, required, secret, env, description)


_TRUE = frozenset({"1", "true", "yes", "on", "y", "t"})
_FALSE = frozenset({"0", "false", "no", "off", "n", "f"})


def boolean(
    *,
    default: Any = MISSING,
    required: bool | None = None,
    env: str | None = None,
    description: str = "",
) -> Any:
    """``1/true/yes/on`` or ``0/false/no/off`` (case-insensitive)."""

    def parse(raw: str) -> bool:
        low = raw.lower()
        if low in _TRUE:
            return True
        if low in _FALSE:
            return False
        raise ValueError("must be one of true/false, 1/0, yes/no, on/off")

    return _common(parse, "boolean", default, required, False, env, description)


def enum(
    choices: type[_enum.Enum] | Iterable[str],
    *,
    default: Any = MISSING,
    required: bool | None = None,
    secret: bool = False,
    env: str | None = None,
    description: str = "",
    case_sensitive: bool = False,
) -> Any:
    """One of a fixed set of strings, or a member of an :class:`enum.Enum`
    (matched by value, then by name)."""
    if isinstance(choices, type) and issubclass(choices, _enum.Enum):
        enum_cls: type[_enum.Enum] | None = choices
        options: Sequence[str] = [str(m.value) for m in choices]
    else:
        enum_cls = None
        options = list(choices)
    if not options:
        raise TypeError("enum() needs at least one choice")

    def norm(s: str) -> str:
        return s if case_sensitive else s.lower()

    def parse(raw: str) -> Any:
        if enum_cls is not None:
            for m in enum_cls:
                if norm(str(m.value)) == norm(raw) or norm(m.name) == norm(raw):
                    return m
        else:
            for o in options:
                if norm(o) == norm(raw):
                    return o
        raise ValueError("must be one of " + ", ".join(options))

    return _common(parse, "enum", default, required, secret, env, description)


def url(
    *,
    default: Any = MISSING,
    required: bool | None = None,
    secret: bool = False,
    env: str | None = None,
    description: str = "",
    schemes: Iterable[str] | None = ("http", "https"),
    require_host: bool = True,
) -> Any:
    """An absolute URL, returned as a string. ``schemes=None`` allows any."""
    allowed = None if schemes is None else frozenset(s.lower() for s in schemes)

    def parse(raw: str) -> str:
        try:
            parts = urlsplit(raw)
            _ = parts.port
        except ValueError:
            raise ValueError("must be a valid URL") from None
        if not parts.scheme:
            raise ValueError("must be an absolute URL with a scheme")
        if allowed is not None and parts.scheme.lower() not in allowed:
            raise ValueError("scheme must be one of " + ", ".join(sorted(allowed)))
        if require_host and not parts.hostname:
            raise ValueError("must include a host")
        return raw

    return _common(parse, "url", default, required, secret, env, description)


def custom(
    parser: Parser,
    *,
    default: Any = MISSING,
    required: bool | None = None,
    secret: bool = False,
    env: str | None = None,
    description: str = "",
    kind: str = "custom",
    strip: bool = True,
) -> Any:
    """Any value produced by ``parser(raw)``. Raise ``ValueError`` (or
    ``TypeError``) to reject; the message is shown unless the field is secret."""
    return _common(parser, kind, default, required, secret, env, description, strip)
