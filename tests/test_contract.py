from __future__ import annotations

import enum
import pickle

import pytest

from python_env_contract import (
    EnvContract,
    EnvError,
    boolean,
    custom,
    floating,
    integer,
    string,
    url,
    validator,
)
from python_env_contract import enum as enum_field

SECRET = "s3cr3t-Pa55w0rd-value"


class Level(enum.Enum):
    DEBUG = "debug"
    INFO = "info"


class Settings(EnvContract, prefix="APP_"):
    database_url: str = url(schemes=["postgresql"], secret=True, description="Primary DB")
    api_key: str = string(secret=True, min_length=8)
    port: int = integer(default=8000, min=1, max=65535)
    ratio: float = floating(default=0.5, min=0, max=1)
    debug: bool = boolean(default=False)
    level: Level = enum_field(Level, default=Level.INFO)
    region: str = enum_field(["eu", "us"], default="eu")
    name: str = string(env="SERVICE_NAME", default="svc", pattern=r"[a-z-]+")
    tags: list = custom(lambda s: [t for t in s.split(",") if t], default=())
    timeout = integer(required=False)

    @validator
    def _debug_only_local(self) -> list[str]:
        if self.debug and self.region == "us":
            return ["APP_DEBUG must be false in region us"]
        return []


GOOD = {
    "APP_DATABASE_URL": f"postgresql://u:{SECRET}@db/app",
    "APP_API_KEY": SECRET,
    "APP_PORT": " 9000 ",
    "APP_DEBUG": "YES",
    "APP_LEVEL": "DEBUG",
    "SERVICE_NAME": "orders",
    "APP_TAGS": "a,b",
}


def test_parse_success() -> None:
    s = Settings.parse(GOOD)
    assert s.port == 9000 and s.debug is True and s.level is Level.DEBUG
    assert s.ratio == 0.5 and s.region == "eu" and s.name == "orders"
    assert s.tags == ["a", "b"] and s.timeout is None
    assert s.api_key == SECRET


def test_aggregated_errors_without_secrets() -> None:
    env = {
        "APP_DATABASE_URL": f"mysql://u:{SECRET}@db/app",
        "APP_PORT": "70000",
        "APP_RATIO": "nan",
        "APP_DEBUG": "maybe",
        "APP_LEVEL": "trace",
        "SERVICE_NAME": "Bad Name",
        "APP_TIMEOUT": "1.5",
    }
    with pytest.raises(EnvError) as ei:
        Settings.parse(env)
    err = ei.value
    by = {i.env: i for i in err.issues}
    assert set(by) == {
        "APP_DATABASE_URL",
        "APP_API_KEY",
        "APP_PORT",
        "APP_RATIO",
        "APP_DEBUG",
        "APP_LEVEL",
        "SERVICE_NAME",
        "APP_TIMEOUT",
    }
    assert by["APP_API_KEY"].code == "missing"
    assert by["APP_DATABASE_URL"].message == "invalid url (value redacted)"
    assert "must be <= 65535" in by["APP_PORT"].message
    assert "must be one of debug, info" in by["APP_LEVEL"].message
    assert "Primary DB" not in by["APP_API_KEY"].message
    assert str(err).startswith("8 environment configuration error(s) in Settings:")
    assert SECRET not in str(err) and SECRET not in repr(err.issues)
    assert err.__cause__ is None and err.__suppress_context__


def test_secret_parser_message_redacted() -> None:
    class C(EnvContract):
        token: str = custom(lambda s: int(s), secret=True)

    with pytest.raises(EnvError) as ei:
        C.parse({"TOKEN": SECRET})
    assert SECRET not in str(ei.value)


def test_long_value_truncated_and_echo_replaced() -> None:
    class C(EnvContract):
        n: int = custom(lambda s: (_ for _ in ()).throw(ValueError(f"bad {s}")))

    with pytest.raises(EnvError) as ei:
        C.parse({"N": "x" * 100})
    msg = ei.value.issues[0].message
    assert "bad <value>" in msg and "x" * 41 not in msg


def test_cross_field_validators() -> None:
    with pytest.raises(EnvError) as ei:
        Settings.parse({**GOOD, "APP_REGION": "us"})
    assert [i.code for i in ei.value.issues] == ["cross_field"]

    class C(EnvContract):
        password: str = string(secret=True)

        @validator
        def check(self) -> None:
            raise ValueError(f"password {self.password} too weak")

    with pytest.raises(EnvError) as ei2:
        C.parse({"PASSWORD": SECRET})
    assert SECRET not in str(ei2.value) and "<redacted>" in str(ei2.value)


def test_repr_dict_describe_redact() -> None:
    s = Settings.parse(GOOD)
    for text in (repr(s), str(s), str(s.to_dict()), Settings.describe()):
        assert SECRET not in text
    assert "api_key=<redacted>" in repr(s)
    assert s.to_dict(redact=False)["api_key"] == SECRET
    d = Settings.describe()
    assert "| `APP_DATABASE_URL` | url (secret) | yes |  | Primary DB |" in d
    assert "| `SERVICE_NAME` | string | no | `'svc'` |" in d


def test_immutable_eq_hash_pickle_replace() -> None:
    s = Settings.parse(GOOD)
    with pytest.raises(AttributeError):
        s.port = 1  # type: ignore[misc]
    with pytest.raises(AttributeError):
        del s.port
    with pytest.raises(AttributeError):
        _ = s.nope
    t = s.replace(port=1)
    assert t.port == 1 and s.port == 9000 and t != s
    assert Settings.parse(GOOD) == s and hash(Settings.parse(GOOD)) == hash(s)
    assert pickle.loads(pickle.dumps(s)) == s
    with pytest.raises(AttributeError):
        s.replace(nope=1)
    assert dict(s)["port"] == 9000


def test_from_environ(monkeypatch: pytest.MonkeyPatch) -> None:
    class C(EnvContract, prefix="PEC_TEST_"):
        value: int = integer()

    monkeypatch.setenv("PEC_TEST_VALUE", "3")
    assert C.from_environ().value == 3


def test_inheritance_and_definition_errors() -> None:
    class Base(EnvContract, prefix="X_"):
        a: int = integer(default=1)

    class Child(Base):
        b: int = integer(default=2)

    c = Child.parse({"X_B": "5"})
    assert (c.a, c.b) == (1, 5)
    with pytest.raises(TypeError, match="both read"):

        class Dup(EnvContract):
            a: str = string(env="SAME")
            b: str = string(env="SAME")

    with pytest.raises(TypeError):
        string(required=True, default="x")
    with pytest.raises(TypeError):
        enum_field([])


@pytest.mark.parametrize(
    ("field", "raw", "ok"),
    [
        (integer(), "1_000", 1000),
        (integer(), "0x10", None),
        (integer(), "-3", -3),
        (floating(), "1e3", 1000.0),
        (floating(), "inf", None),
        (floating(allow_nan=True), "inf", float("inf")),
        (floating(), "abc", None),
        (boolean(), "off", False),
        (url(), "https://example.com:8080/x", "https://example.com:8080/x"),
        (url(), "https://example.com:99999", None),
        (url(), "example.com", None),
        (url(), "file:///etc/passwd", None),
        (url(schemes=None, require_host=False), "file:///tmp/x", "file:///tmp/x"),
        (string(max_length=3), "abcd", None),
        (enum_field(["A"], case_sensitive=True), "a", None),
        (enum_field(Level), "info", Level.INFO),
    ],
)
def test_field_parsers(field, raw, ok) -> None:  # type: ignore[no-untyped-def]
    if ok is None:
        with pytest.raises(ValueError):
            field.parser(raw)
    else:
        assert field.parser(raw) == ok


def test_empty_is_missing_and_strip_off() -> None:
    class C(EnvContract):
        a: str = string()
        b: str = string(strip=False, default="d")

    with pytest.raises(EnvError) as ei:
        C.parse({"A": "   ", "B": " x "})
    assert ei.value.issues[0].code == "missing"
    assert C.parse({"A": "v", "B": " x "}).b == " x "
    assert repr(string(secret=True, default="zz")) == "Field(string, default=<redacted>, secret=True)"
