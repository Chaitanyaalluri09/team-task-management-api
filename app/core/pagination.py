"""Cursor pagination: each page continues after the last row of the previous one."""

from base64 import urlsafe_b64decode, urlsafe_b64encode
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Annotated, Any, Literal

from fastapi import HTTPException, status
from pydantic import AfterValidator, AwareDatetime, BaseModel, Field, TypeAdapter
from pydantic_core import to_json
from sqlalchemy import ColumnElement, Row, Select, literal, tuple_
from sqlalchemy.ext.asyncio import AsyncSession

Cursor = Annotated[str, Field(max_length=500)]

# A cursor comes from the client, so its values must be ones that PostgreSQL accepts.
CURSOR_TYPES: dict[type, Any] = {
    int: Annotated[int, Field(ge=-(2**31), le=2**31 - 1)],
    datetime: Annotated[AwareDatetime, AfterValidator(lambda value: value.astimezone(UTC))],
}


class Page[Item](BaseModel):
    items: list[Item]
    # Pass this back as ?cursor= to get the next page. It is null on the last page.
    next_cursor: str | None


@dataclass(frozen=True)
class Sort:
    """Columns to sort by. The last one must be unique and none may be NULL."""

    name: str
    columns: tuple[ColumnElement[Any], ...]
    descending: bool = False


async def paginate(
    session: AsyncSession, query: Select[Any], sort: Sort, cursor: str | None, limit: int
) -> tuple[Sequence[Row[Any]], str | None]:
    """Return one page of rows and the cursor for the next page."""
    if cursor is not None:
        query = query.where(is_after(sort, decode_cursor(sort, cursor)))
    order = [column.desc() if sort.descending else column.asc() for column in sort.columns]
    # The extra row only shows whether another page exists. The sort values build the cursor.
    query = query.add_columns(*sort.columns).order_by(*order).limit(limit + 1)
    rows = (await session.execute(query)).all()

    if len(rows) <= limit:
        return rows, None
    page = rows[:limit]
    return page, encode_cursor(sort, page[-1][-len(sort.columns) :])


def is_after(sort: Sort, values: Sequence[Any]) -> ColumnElement[bool]:
    """Compare all sort columns at once, as in (due_date, id) > (:last_date, :last_id)."""
    row = tuple_(*sort.columns)
    last = tuple_(
        *(literal(value, column.type) for value, column in zip(values, sort.columns, strict=True))
    )
    return row < last if sort.descending else row > last


def encode_cursor(sort: Sort, values: Sequence[Any]) -> str:
    return urlsafe_b64encode(to_json([sort.name, *values])).decode().rstrip("=")


def decode_cursor(sort: Sort, cursor: str) -> Sequence[Any]:
    """Read the values back. A damaged cursor, or one from another sort order, gives 422."""
    python_types = [column.type.python_type for column in sort.columns]
    types = [CURSOR_TYPES.get(python_type, python_type) for python_type in python_types]
    expected = tuple[(Literal[sort.name], *types)]
    try:
        content = urlsafe_b64decode(cursor + "=" * (-len(cursor) % 4))
        return TypeAdapter(expected).validate_json(content)[1:]
    except (ValueError, OverflowError):
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "Invalid cursor") from None
