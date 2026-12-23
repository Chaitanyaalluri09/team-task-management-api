"""Input types shared by several features."""

from typing import Annotated

from fastapi import Path, Query
from pydantic import AfterValidator, EmailStr, StringConstraints

# Stored in lowercase, so one address cannot be registered twice with different capitals.
Email = Annotated[EmailStr, AfterValidator(str.lower)]
# PostgreSQL text cannot contain the NUL character.
Name = Annotated[
    str,
    StringConstraints(strip_whitespace=True, min_length=1, max_length=100, pattern=r"^[^\x00]+$"),
]

# The upper limit is PostgreSQL's largest integer. A bigger ID would cause a database error.
ResourceId = Annotated[int, Path(ge=1, le=2**31 - 1)]
Limit = Annotated[int, Query(ge=1, le=100)]
Offset = Annotated[int, Query(ge=0, le=2**31 - 1)]
Description = Annotated[
    str, StringConstraints(strip_whitespace=True, max_length=2000, pattern=r"^[^\x00]*$")
]
