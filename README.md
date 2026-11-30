# python-env-contract

[![CI](https://github.com/winplaybox-npm/python-env-contract/actions/workflows/ci.yml/badge.svg)](https://github.com/winplaybox-npm/python-env-contract/actions/workflows/ci.yml)
[![PyPI](https://img.shields.io/pypi/v/python-env-contract)](https://pypi.org/project/python-env-contract/)

Typed, declarative environment configuration for Python services. Startup fails **once**, with **every** missing or malformed variable listed, and secret values never show up in errors, `repr` or logs.

- Zero dependencies, Python 3.10+, fully typed (`py.typed`, `mypy --strict` clean).
- Fields: `string`, `integer`, `floating`, `boolean`, `enum`, `url`, `custom(parser)`.
- Required/optional, defaults, prefixes, per-field env names, cross-field validators.
- Reads from any mapping you pass in; `os.environ` is only touched by `from_environ()`.
- Immutable, hashable, picklable config objects.

## Install

```sh
pip install python-env-contract
```

## Usage

```python
from python_env_contract import EnvContract, boolean, enum, integer, string, url, validator


class Settings(EnvContract, prefix="APP_"):
    database_url: str = url(schemes=["postgresql"], secret=True, description="Primary DB")
    api_key: str = string(secret=True, min_length=32)
    port: int = integer(default=8000, min=1, max=65535)
    debug: bool = boolean(default=False)
    env: str = enum(["dev", "staging", "prod"], default="dev")
    sentry_dsn: str | None = url(required=False)

    @validator
    def no_debug_in_prod(self):
        if self.debug and self.env == "prod":
            raise ValueError("APP_DEBUG must be false when APP_ENV=prod")


settings = Settings.from_environ()  # or Settings.parse(mapping) in tests
```

Bad environment:

```text
python_env_contract.EnvError: 3 environment configuration error(s) in Settings:
  - APP_DATABASE_URL: invalid url (value redacted)
  - APP_API_KEY: required string is not set
  - APP_PORT: invalid integer '80a': must be an integer
```

`print(settings)` → `Settings(database_url=<redacted>, api_key=<redacted>, port=8000, ...)`.
`Settings.describe()` returns a Markdown table of all variables for your docs.

| Field | Options |
| --- | --- |
| `string()` | `min_length`, `max_length`, `pattern`, `strip` |
| `integer()` / `floating()` | `min`, `max`; `floating(allow_nan=False)` |
| `boolean()` | `1/0`, `true/false`, `yes/no`, `on/off` |
| `enum(choices)` | list of strings or an `enum.Enum` class; `case_sensitive` |
| `url()` | `schemes=("http","https")` (`None` = any), `require_host` |
| `custom(parser)` | any `str -> T`; raise `ValueError` to reject |

Every field accepts `default`, `required`, `secret`, `env` (exact variable name) and `description`. Empty values count as missing. Messages from secret fields are replaced, and validator messages have secret values scrubbed.

## Examples

**FastAPI** (no dependency on FastAPI):

```python
from functools import lru_cache


@lru_cache
def get_settings() -> Settings:
    return Settings.from_environ()


app = FastAPI()


@app.get("/health")
def health(settings: Settings = Depends(get_settings)):
    return {"env": settings.env}
```

**Worker** (fail before connecting to anything):

```python
def main() -> None:
    try:
        settings = Settings.from_environ()
    except EnvError as e:
        logging.critical("%s", e)  # safe: no secrets
        raise SystemExit(78)  # EX_CONFIG
    run_worker(settings)
```

**CLI help**:

```python
parser = argparse.ArgumentParser(
    epilog="Environment:\n" + Settings.describe(), formatter_class=argparse.RawDescriptionHelpFormatter
)
```

**Tests**: `Settings.parse({"APP_DATABASE_URL": "postgresql://localhost/test", ...})`. No monkeypatching.

## API notes

- `EnvError(ValueError)` has `.issues: list[Issue]` with `env`, `field`, `code` (`missing`, `invalid`, `cross_field`) and `message`.
- Instances are immutable; use `settings.replace(port=1)` for a modified copy. `to_dict(redact=True)`.
- `.env` files are out of scope. Load them with any tool, then call `parse()`.

## License

MIT
