from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, field_validator

MAX_TIMESTAMP_US = 2**53 - 1
Timestamp = Annotated[int, Field(strict=True, ge=0, le=MAX_TIMESTAMP_US)]
Duration = Annotated[int, Field(strict=True, gt=0, le=MAX_TIMESTAMP_US)]
Colour = Annotated[str, StringConstraints(pattern=r"^#[0-9A-Fa-f]{6}$")]


class SchemaV1(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    schema_version: Literal[1] = 1

    @field_validator("schema_version", mode="before")
    @classmethod
    def version_is_integer(cls, value: object) -> object:
        if type(value) is not int:
            raise ValueError("schema_version must be an integer")
        return value
