"""Shared Pydantic schemas for status messages and standard API responses."""

from pydantic import BaseModel


class MessageResponse(BaseModel):
    """Simple confirmation message response."""

    message: str


class ErrorDetail(BaseModel):
    """Structured error body returned by global exception handlers."""

    code: str
    message: str


class ErrorResponse(BaseModel):
    """Consistent error wrapper for OpenAPI documentation."""

    error: ErrorDetail
