from typing import Annotated

from pydantic import AfterValidator, BaseModel, EmailStr, Field, SecretStr, StringConstraints

# Stored in lowercase, so one address cannot be registered twice with different capitals.
Email = Annotated[EmailStr, AfterValidator(str.lower)]
# PostgreSQL text cannot contain the NUL character.
FullName = Annotated[
    str,
    StringConstraints(strip_whitespace=True, min_length=1, max_length=100, pattern=r"^[^\x00]+$"),
]


class RegisterRequest(BaseModel):
    email: Email
    # The upper limit stops very large inputs from wasting hashing time.
    password: SecretStr = Field(min_length=12, max_length=128)
    full_name: FullName


class LoginRequest(BaseModel):
    email: Email
    password: SecretStr = Field(max_length=128)


class RefreshTokenRequest(BaseModel):
    refresh_token: str = Field(max_length=200)


class TokenPair(BaseModel):
    access_token: str
    refresh_token: str
    token_type: str = "bearer"
