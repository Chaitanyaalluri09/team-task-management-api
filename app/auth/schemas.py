from pydantic import BaseModel, Field, SecretStr

from app.core.fields import Email, Name


class RegisterRequest(BaseModel):
    email: Email
    # The upper limit stops very large inputs from wasting hashing time.
    password: SecretStr = Field(min_length=12, max_length=128)
    full_name: Name


class LoginRequest(BaseModel):
    email: Email
    password: SecretStr = Field(max_length=128)


class RefreshTokenRequest(BaseModel):
    refresh_token: str = Field(max_length=200)


class TokenPair(BaseModel):
    access_token: str
    refresh_token: str
    token_type: str = "bearer"
