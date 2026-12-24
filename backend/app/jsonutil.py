import json
from datetime import date, datetime
from decimal import Decimal
from uuid import UUID

from fastapi.responses import JSONResponse
from psycopg.types.json import Jsonb


def _default(value):
    # Money travels as a string: a float would change paise.
    if isinstance(value, (Decimal, UUID)):
        return str(value)
    if isinstance(value, (date, datetime)):
        return value.isoformat()
    raise TypeError(f"cannot serialise {type(value).__name__}")


def dumps(value) -> str:
    return json.dumps(value, default=_default, ensure_ascii=False)


def plain(value):
    return json.loads(dumps(value))


def jsonb(value):
    return None if value is None else Jsonb(value, dumps=dumps)


class ApiResponse(JSONResponse):
    def render(self, content) -> bytes:
        return dumps(content).encode()


def ok(content, status: int = 200) -> ApiResponse:
    return ApiResponse(content, status_code=status)
