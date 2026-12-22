from __future__ import annotations

import os
from dataclasses import dataclass
from typing import Any, Callable, ClassVar, Iterator, Mapping, TypeVar

from ._fields import MISSING, Field

__all__ = ["EnvContract", "EnvError", "Issue", "validator"]

T = TypeVar("T", bound="EnvContract")
REDACTED = "<redacted>"
_MAX_SHOWN = 40


@dataclass(frozen=True)
class Issue:
    """One validation problem. ``message`` never contains secret values."""

    env: str | None
    field: str | None
    code: str  # "missing", "invalid" or "cross_field"
    message: str

    def __str__(self) -> str:
        where = self.env or self.field or "config"
        return f"{where}: {self.message}"


class EnvError(ValueError):
    """Raised with *all* problems found, not just the first."""

    def __init__(self, issues: list[Issue], contract: str = "") -> None:
        self.issues = issues
        self.contract = contract
        head = f"{len(issues)} environment configuration error(s)"
        if contract:
            head += f" in {contract}"
        super().__init__(head + ":\n" + "\n".join(f"  - {i}" for i in issues))


def validator(fn: Callable[[Any], Any]) -> Callable[[Any], Any]:
    """Mark a method as a cross-field validator.

    It runs after all fields parsed successfully and receives the (frozen)
    instance. Raise ``ValueError`` to report one problem, or return an
    iterable of messages to report several. Messages must not contain secrets.
    """
    fn.__env_validator__ = True  # type: ignore[attr-defined]
    return fn


def _show(raw: str) -> str:
    return repr(raw if len(raw) <= _MAX_SHOWN else raw[:_MAX_SHOWN] + "...")


class EnvContract:
    """Base class for declarative, immutable environment configuration.

    >>> class Settings(EnvContract, prefix="APP_"):
    ...     port: int = integer(default=8000)
    >>> Settings.parse({"APP_PORT": "9000"}).port
    9000
    """

    __env_fields__: ClassVar[dict[str, Field]] = {}
    __env_prefix__: ClassVar[str] = ""
    __env_validators__: ClassVar[tuple[Callable[[Any], Any], ...]] = ()
    __slots__ = ("_values",)
    _values: dict[str, Any]

    def __init_subclass__(cls, prefix: str | None = None, **kwargs: Any) -> None:
        super().__init_subclass__(**kwargs)
        fields: dict[str, Field] = {}
        validators: list[Callable[[Any], Any]] = []
        for base in reversed(cls.__mro__[1:]):
            fields.update(getattr(base, "__env_fields__", {}))
            validators.extend(getattr(base, "__env_validators__", ()))
        if prefix is not None:
            cls.__env_prefix__ = prefix
        for name, value in list(vars(cls).items()):
            if isinstance(value, Field):
                value.name = name
                fields[name] = value
                delattr(cls, name)
            elif getattr(value, "__env_validator__", False):
                validators.append(value)
        cls.__env_fields__ = fields
        cls.__env_validators__ = tuple(validators)
        seen: dict[str, str] = {}
        for name in fields:
            var = cls.env_name(name)
            if var in seen:
                raise TypeError(f"{cls.__name__}: {name} and {seen[var]} both read {var}")
            seen[var] = name

    @classmethod
    def env_name(cls, field_name: str) -> str:
        f = cls.__env_fields__[field_name]
        return f.env if f.env else cls.__env_prefix__ + field_name.upper()

    @classmethod
    def parse(cls: type[T], environ: Mapping[str, str]) -> T:
        """Build the configuration from ``environ``. Raises :class:`EnvError`
        listing every missing or invalid variable."""
        values: dict[str, Any] = {}
        issues: list[Issue] = []
        for name, f in cls.__env_fields__.items():
            var = cls.env_name(name)
            raw = environ.get(var)
            if raw is not None and f.strip:
                raw = raw.strip()
            if raw is None or raw == "":
                if f.required:
                    hint = f" ({f.description})" if f.description else ""
                    issues.append(Issue(var, name, "missing", f"required {f.kind} is not set{hint}"))
                else:
                    values[name] = None if f.default is MISSING else f.default
                continue
            try:
                values[name] = f.parser(raw)
            except (ValueError, TypeError) as exc:
                if f.secret:
                    msg = f"invalid {f.kind} (value redacted)"
                else:
                    detail = str(exc).replace(raw, "<value>") if raw else str(exc)
                    msg = f"invalid {f.kind} {_show(raw)}: {detail or type(exc).__name__}"
                issues.append(Issue(var, name, "invalid", msg))
        if issues:
            raise EnvError(issues, cls.__name__) from None
        inst = cls._build(values)
        secrets = [
            str(values[n]) for n, f in cls.__env_fields__.items() if f.secret and values[n] is not None
        ]
        for v in cls.__env_validators__:
            try:
                result = v(inst)
            except ValueError as exc:
                result = [str(exc)]
            for msg in result or ():
                text = str(msg)
                for s in secrets:
                    if s:
                        text = text.replace(s, REDACTED)
                issues.append(Issue(None, None, "cross_field", text))
        if issues:
            raise EnvError(issues, cls.__name__) from None
        return inst

    @classmethod
    def from_environ(cls: type[T]) -> T:
        """Convenience wrapper: ``parse(os.environ)``. This is the only place
        the package reads the process environment."""
        return cls.parse(os.environ)

    @classmethod
    def describe(cls) -> str:
        """Markdown table of the variables, for READMEs and ``--help``."""
        rows = ["| Variable | Type | Required | Default | Description |", "| --- | --- | --- | --- | --- |"]
        for name, f in cls.__env_fields__.items():
            if f.default is MISSING:
                default = ""
            elif f.secret:
                default = REDACTED
            else:
                default = f"`{f.default!r}`"
            req = "yes" if f.required else "no"
            kind = f.kind + (" (secret)" if f.secret else "")
            rows.append(f"| `{cls.env_name(name)}` | {kind} | {req} | {default} | {f.description} |")
        return "\n".join(rows)

    @classmethod
    def _build(cls: type[T], values: dict[str, Any]) -> T:
        inst = object.__new__(cls)
        object.__setattr__(inst, "_values", dict(values))
        return inst

    def __getattr__(self, name: str) -> Any:
        values = object.__getattribute__(self, "_values")
        try:
            return values[name]
        except KeyError:
            raise AttributeError(f"{type(self).__name__!s} has no field {name!r}") from None

    def __setattr__(self, name: str, value: Any) -> None:
        raise AttributeError(f"{type(self).__name__} is immutable")

    def __delattr__(self, name: str) -> None:
        raise AttributeError(f"{type(self).__name__} is immutable")

    def __iter__(self) -> Iterator[tuple[str, Any]]:
        return iter(self._values.items())

    def to_dict(self, *, redact: bool = True) -> dict[str, Any]:
        """Field values by name; secrets are replaced unless ``redact=False``."""
        fields = type(self).__env_fields__
        return {
            k: (REDACTED if redact and fields[k].secret and v is not None else v)
            for k, v in self._values.items()
        }

    def replace(self: T, **changes: Any) -> T:
        """Return a copy with some fields changed (no re-validation)."""
        unknown = set(changes) - set(type(self).__env_fields__)
        if unknown:
            raise AttributeError(f"unknown field(s): {', '.join(sorted(unknown))}")
        return type(self)._build({**self._values, **changes})

    def __eq__(self, other: object) -> bool:
        return type(other) is type(self) and other._values == self._values

    def __hash__(self) -> int:
        return hash((type(self), tuple(sorted((k, repr(v)) for k, v in self._values.items()))))

    def __repr__(self) -> str:
        body = ", ".join(
            f"{k}={v!r}" if v != REDACTED else f"{k}={REDACTED}" for k, v in self.to_dict().items()
        )
        return f"{type(self).__name__}({body})"

    def __reduce__(self) -> Any:
        return (type(self)._build, (self._values,))
