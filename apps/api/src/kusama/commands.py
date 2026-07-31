from __future__ import annotations

import json
from typing import Annotated, Literal
from uuid import UUID

from pydantic import AfterValidator, BaseModel, ConfigDict, Field, model_validator

from kusama.store import get_dataset, submit_run


def _uuid_string(value: str) -> str:
    return str(UUID(value))


UUIDString = Annotated[str, AfterValidator(_uuid_string)]


class ExecutionComputeConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    cpu: float = Field(default=1, ge=0.25, le=16)
    memory_mb: int = Field(default=2048, ge=512, le=65_536)
    gpu: Literal[
        "none",
        "T4",
        "L4",
        "A10",
        "L40S",
        "A100-40GB",
        "A100-80GB",
        "H100",
        "H200",
        "B200",
        "B300",
        "RTX-PRO-6000",
    ] = "none"
    gpu_count: int = Field(default=1, ge=1, le=8)
    timeout_seconds: int = Field(default=120, ge=30, le=3600)


class AnalysisSqlCommand(BaseModel):
    kind: Literal["analysis.sql"] = "analysis.sql"
    dataset_version_id: UUIDString
    name: str = Field(min_length=1, max_length=100)
    sql: str = Field(min_length=1, max_length=20_000)


class AnalysisPythonCommand(BaseModel):
    kind: Literal["analysis.python"] = "analysis.python"
    dataset_version_id: UUIDString
    name: str = Field(min_length=1, max_length=100)
    code: str = Field(min_length=1, max_length=50_000)
    expected_outputs: list[Literal["markdown", "table", "plotly", "file"]] = Field(
        default_factory=lambda: ["markdown"], min_length=1, max_length=8
    )
    compute: ExecutionComputeConfig = Field(default_factory=ExecutionComputeConfig)
    approved: bool = False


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
    timeout_seconds: int = Field(default=120, ge=30, le=3600)


class TrainingSplitConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    strategy: Literal["random", "stratified", "time"] = "random"
    validation_fraction: float = Field(default=0.2, gt=0, lt=0.5)
    random_seed: int = Field(default=42, ge=0, le=2_147_483_647)
    time_column: TrainingColumn | None = None

    @model_validator(mode="after")
    def time_split_requires_column(self) -> "TrainingSplitConfig":
        if self.strategy == "time" and not self.time_column:
            raise ValueError("Time split requires a time column")
        return self


TrainingComputeConfig = ExecutionComputeConfig

TrainingTask = Literal[
    "auto", "binary_classification", "multiclass_classification", "regression"
]
TrainingMetric = Literal[
    "accuracy",
    "balanced_accuracy",
    "f1",
    "roc_auc",
    "log_loss",
    "rmse",
    "mae",
    "r2",
]


class TrainingConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    target: TrainingColumn
    task: TrainingTask = "auto"
    feature_columns: list[TrainingColumn] = Field(default_factory=list, max_length=500)
    excluded_columns: list[TrainingColumn] = Field(default_factory=list, max_length=500)
    primary_metric: TrainingMetric = "accuracy"
    probability_outputs: bool = True
    split: TrainingSplitConfig = Field(default_factory=TrainingSplitConfig)
    search: TrainingSearchConfig = Field(default_factory=TrainingSearchConfig)
    compute: TrainingComputeConfig = Field(default_factory=TrainingComputeConfig)

    @model_validator(mode="after")
    def columns_do_not_overlap(self) -> "TrainingConfig":
        if self.target in self.feature_columns or self.target in self.excluded_columns:
            raise ValueError("Target cannot be a feature or excluded column")
        if set(self.feature_columns) & set(self.excluded_columns):
            raise ValueError("Feature and excluded columns cannot overlap")
        if self.search.timeout_seconds > self.compute.timeout_seconds:
            raise ValueError("Training search timeout cannot exceed run timeout")
        return self


class TrainingStartCommand(BaseModel):
    kind: Literal["training.start"] = "training.start"
    dataset_version_id: UUIDString
    name: str = Field(min_length=1, max_length=100)
    config: TrainingConfig
    approved: bool = False


class ModelRegisterCommand(BaseModel):
    kind: Literal["model.register"] = "model.register"
    experiment_id: UUIDString
    candidate_id: UUIDString
    name: str = Field(min_length=1, max_length=100)
    approved: bool


class DeploymentPromoteCommand(BaseModel):
    kind: Literal["deployment.promote"] = "deployment.promote"
    model_version_id: UUIDString
    deployment_id: UUIDString | None = None
    name: str = Field(default="production", min_length=1, max_length=100)
    action: Literal["promoted", "rolled_back"] = "promoted"
    approved: bool


class BatchPredictionCommand(BaseModel):
    kind: Literal["prediction.batch"] = "prediction.batch"
    deployment_id: UUIDString
    dataset_version_id: UUIDString
    name: str = Field(min_length=1, max_length=100)
    approved: bool


class ConnectorImportCommand(BaseModel):
    kind: Literal["connector.import"] = "connector.import"
    connection_id: UUIDString
    resource: str = Field(min_length=1, max_length=500)
    name: str = Field(min_length=1, max_length=100)
    approved: bool


class ConnectorActionCommand(BaseModel):
    kind: Literal["connector.action"] = "connector.action"
    connection_id: UUIDString
    action: Literal["email_analysis", "email_model_metrics"]
    recipient_email: str = Field(
        min_length=3,
        max_length=320,
        pattern=r"^[^@\s]+@[^@\s]+\.[^@\s]+$",
    )
    subject: str | None = Field(default=None, max_length=200)
    body: str | None = Field(default=None, max_length=20_000)
    approved: bool

    @model_validator(mode="after")
    def validate_email_payload(self) -> "ConnectorActionCommand":
        if self.action == "email_analysis" and (not self.subject or not self.body):
            raise ValueError("An analysis email requires a subject and body")
        return self


RunCommand = Annotated[
    AnalysisSqlCommand
    | AnalysisPythonCommand
    | DatasetTransformCommand
    | TrainingStartCommand
    | ModelRegisterCommand
    | DeploymentPromoteCommand
    | BatchPredictionCommand
    | ConnectorImportCommand
    | ConnectorActionCommand,
    Field(discriminator="kind"),
]


class RunSubmission(BaseModel):
    project_id: UUIDString
    idempotency_key: str = Field(min_length=16, max_length=128)
    command: RunCommand


MAX_TRAINING_CONFIG_BYTES = 32 * 1024


def _validated_training_payload(command: TrainingStartCommand, user_id: str) -> dict:
    dataset = get_dataset(command.dataset_version_id, user_id)
    if dataset["status"] != "ready":
        raise ValueError("Training dataset is not ready")
    columns = {column["name"]: column for column in dataset["dataset_columns"]}
    if command.config.target not in columns:
        raise ValueError("Training target is not present in the dataset")
    configured = {
        *command.config.feature_columns,
        *command.config.excluded_columns,
    }
    if missing := configured - columns.keys():
        raise ValueError(
            f"Training columns are not present: {', '.join(sorted(missing))}"
        )
    target = columns[command.config.target]
    numeric = any(
        marker in str(target["data_type"]).upper()
        for marker in ("INT", "DECIMAL", "DOUBLE", "FLOAT", "REAL", "NUMERIC")
    )
    unique_count = int(target["unique_count"])
    task = command.config.task
    if task == "auto":
        task = (
            "binary_classification"
            if unique_count == 2
            else "regression"
            if numeric and unique_count > 20
            else "multiclass_classification"
        )
    primary_metric = command.config.primary_metric
    if (
        command.config.task == "auto"
        and task == "regression"
        and primary_metric == "accuracy"
    ):
        primary_metric = "rmse"
    if task == "binary_classification" and unique_count != 2:
        raise ValueError("Binary classification requires exactly two target classes")
    if task == "multiclass_classification" and not 3 <= unique_count <= 100:
        raise ValueError("Multiclass classification requires 3 to 100 target classes")
    if task == "regression" and not numeric:
        raise ValueError("Regression requires a numeric target")
    regression_metrics = {"rmse", "mae", "r2"}
    metric_is_regression = primary_metric in regression_metrics
    if (task == "regression" and not metric_is_regression) or (
        task != "regression" and metric_is_regression
    ):
        raise ValueError("Primary metric is incompatible with the training task")
    config = command.config.model_copy(
        update={"task": task, "primary_metric": primary_metric}
    )
    warnings = []
    if float(dataset["completeness"]) < 95:
        warnings.append("Dataset completeness is below 95%")
    return {
        "dataset_version_id": command.dataset_version_id,
        "name": command.name,
        "config": config.model_dump(mode="json"),
        "approved": command.approved,
        "warnings": warnings,
    }


def submit_command(submission: RunSubmission, user_id: str) -> dict:
    command = submission.command
    payload = (
        _validated_training_payload(command, user_id)
        if isinstance(command, TrainingStartCommand)
        else command.model_dump(exclude={"kind"}, mode="json")
    )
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
