from pydantic import BaseModel, ConfigDict


class Record(BaseModel):
    """Base for every value object and record: immutable, and unknown fields are an error."""

    model_config = ConfigDict(extra="forbid", frozen=True)
