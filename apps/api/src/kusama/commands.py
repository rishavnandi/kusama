from __future__ import annotations

import json
from typing import Annotated, Literal
from uuid import UUID

from pydantic import AfterValidator, BaseModel, ConfigDict, Field, model_validator

from kusama.store import submit_run


def _uuid_string(value: str) -> str:
    return str(UUID(value))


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


TrainingColumn = Annotated[str, Field(min_length=1, max_length=255)]


class TrainingSearchConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    max_trials: int = Field(default=20, ge=1, le=100)
    timeout_seconds: int = Field(default=600, ge=30, le=3600)


class TrainingConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    target: TrainingColumn
    task: Literal["auto", "classification", "regression"] = "auto"
    feature_columns: list[TrainingColumn] = Field(default_factory=list, max_length=500)
    search: TrainingSearchConfig = Field(default_factory=TrainingSearchConfig)


class TrainingStartCommand(BaseModel):
    kind: Literal["training.start"] = "training.start"
    config: TrainingConfig


RunCommand = Annotated[
    AnalysisSqlCommand | DatasetTransformCommand | TrainingStartCommand,
    Field(discriminator="kind"),
]


class RunSubmission(BaseModel):
    project_id: UUIDString
    idempotency_key: str = Field(min_length=16, max_length=128)
    command: RunCommand


MAX_TRAINING_CONFIG_BYTES = 32 * 1024


def submit_command(submission: RunSubmission, user_id: str) -> dict:
    command = submission.command
    payload = command.model_dump(exclude={"kind"}, mode="json")
    if command.kind == "training.start":
        config_size = len(json.dumps(payload["config"], separators=(",", ":")).encode())
        if config_size > MAX_TRAINING_CONFIG_BYTES:
            raise ValueError("Training configuration is too large")
    return submit_run(
        user_id,
        submission.project_id,
        command.kind,
        payload,
        submission.idempotency_key,
    )
