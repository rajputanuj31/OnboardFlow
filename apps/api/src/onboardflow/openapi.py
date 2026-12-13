"""Print the API's OpenAPI schema (`make web-types`); the web app's types are generated from it.

Needs no database or network: building the schema doesn't start the app.
"""

from __future__ import annotations

import json
from typing import Any

from pydantic import SecretStr

from onboardflow.main import create_app
from onboardflow.settings import DatabaseSettings, Settings

PLACEHOLDER_DB = "postgresql+asyncpg://openapi@localhost/openapi"


def schema() -> dict[str, Any]:
    settings = Settings(database=DatabaseSettings(url=SecretStr(PLACEHOLDER_DB)))
    return create_app(settings).openapi()


def render() -> str:
    return json.dumps(schema(), indent=2, sort_keys=True) + "\n"


if __name__ == "__main__":
    print(render(), end="")
