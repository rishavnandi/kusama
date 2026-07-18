from __future__ import annotations

from typing import Annotated, Literal
from uuid import UUID

from pydantic import AfterValidator, BaseModel, Field, model_validator

from kusama.store import submit_run


def _uuid_string(value: str) -> str:
    UUID(value)
    return value


UUIDString = Annotated[str, AfterValidator(_uuid_string)]


class AnalysisSqlCommand(BaseModel):
    kind: Literal["analysis.sql"] = "analysis.sql"
    dataset_version_id: UUIDString
    name: str = Field(min_length=1, max_length=100)
    sql: str = Field(min_length=1, max_length=20_000)


class DatasetTransformCommand(BaseModel):
    kind: Literal["dataset.transform"] = "dataset.transform"
    dataset_version_id: UUIDString
    name: str = Field(min_length=1, max_length=100)
    sql: str = Field(min_length=1, max_length=20_000)
    confirmed: bool

    @model_validator(mode="after")
    def requires_confirmation(self) -> "DatasetTransformCommand":
        if not self.confirmed:
            raise ValueError("Dataset transformation requires confirmation")
        return self


class TrainingStartCommand(BaseModel):
    kind: Literal["training.start"] = "training.start"
    config: dict


RunCommand = Annotated[
    AnalysisSqlCommand | DatasetTransformCommand | TrainingStartCommand,
    Field(discriminator="kind"),
]


class RunSubmission(BaseModel):
    project_id: UUIDString
    idempotency_key: str = Field(min_length=16, max_length=128)
    command: RunCommand


def submit_command(submission: RunSubmission, user_id: str) -> dict:
    command = submission.command
    payload = command.model_dump(exclude={"kind"}, mode="json")
    return submit_run(
        user_id,
        submission.project_id,
        command.kind,
        payload,
        submission.idempotency_key,
    )
