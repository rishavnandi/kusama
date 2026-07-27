import pytest
from pydantic import ValidationError

from kusama import commands

PROJECT_ID = "30000000-0000-0000-0000-000000000001"
VERSION_ID = "50000000-0000-0000-0000-000000000001"


def test_analysis_and_training_commands_share_idempotent_submission(monkeypatch):
    calls = []
    monkeypatch.setattr(
        commands,
        "submit_run",
        lambda user_id, project_id, command_type, payload, key: (
            calls.append((user_id, project_id, command_type, payload, key))
            or {"id": "run-id", "status": "queued", "created": True}
        ),
    )
    monkeypatch.setattr(
        commands,
        "get_dataset",
        lambda *_args: {
            "status": "ready",
            "completeness": 100,
            "dataset_columns": [
                {"name": "churned", "data_type": "BOOLEAN", "unique_count": 2}
            ],
        },
    )

    analysis = commands.submit_command(
        commands.RunSubmission(
            project_id=PROJECT_ID,
            idempotency_key="analysis-key-123456",
            command=commands.AnalysisSqlCommand(
                dataset_version_id=VERSION_ID,
                name="Churn summary",
                sql="SELECT count(*) FROM dataset",
            ),
        ),
        "user-id",
    )
    training = commands.submit_command(
        commands.RunSubmission(
            project_id=PROJECT_ID,
            idempotency_key="training-key-123456",
            command=commands.TrainingStartCommand(
                dataset_version_id=VERSION_ID,
                name="Churn model",
                config={"target": "churned"},
            ),
        ),
        "user-id",
    )

    assert analysis["status"] == training["status"] == "queued"
    assert calls[0][2] == "analysis.sql"
    assert calls[1][2] == "training.start"


def test_dataset_transform_requires_explicit_confirmation():
    with pytest.raises(ValueError, match="confirmation"):
        commands.DatasetTransformCommand(
            dataset_version_id=VERSION_ID,
            name="Filtered customers",
            sql="SELECT * FROM dataset WHERE churned",
            confirmed=False,
        )


def test_uuid_strings_are_canonicalized():
    submission = commands.RunSubmission(
        project_id="30000000000000000000000000000001",
        idempotency_key="canonical-key-1234",
        command=commands.AnalysisSqlCommand(
            dataset_version_id="50000000000000000000000000000001",
            name="Canonical IDs",
            sql="SELECT 1",
        ),
    )

    assert submission.project_id == PROJECT_ID
    assert submission.command.dataset_version_id == VERSION_ID


def test_training_configuration_is_typed_and_bounded(monkeypatch):
    with pytest.raises(ValidationError, match="extra_forbidden"):
        commands.TrainingStartCommand(
            dataset_version_id=VERSION_ID,
            name="Invalid model",
            config={"target": "churned", "arbitrary": {"nested": True}},
        )

    command = commands.TrainingStartCommand(
        dataset_version_id=VERSION_ID,
        name="Bounded model",
        config={"target": "churned"},
    )
    monkeypatch.setattr(
        commands,
        "get_dataset",
        lambda *_args: {
            "status": "ready",
            "completeness": 100,
            "dataset_columns": [
                {"name": "churned", "data_type": "BOOLEAN", "unique_count": 2}
            ],
        },
    )
    monkeypatch.setattr(commands, "MAX_TRAINING_CONFIG_BYTES", 8)

    with pytest.raises(ValueError, match="configuration is too large"):
        commands.submit_command(
            commands.RunSubmission(
                project_id=PROJECT_ID,
                idempotency_key="training-size-1234",
                command=command,
            ),
            "user-id",
        )


def test_training_config_rejects_ambiguous_columns_and_time_split():
    with pytest.raises(ValidationError, match="Target cannot"):
        commands.TrainingConfig(target="churned", feature_columns=["churned"])

    with pytest.raises(ValidationError, match="time column"):
        commands.TrainingConfig(
            target="revenue",
            task="regression",
            primary_metric="rmse",
            split={"strategy": "time"},
        )


def test_product_commands_are_discriminated_and_require_approval():
    command = commands.RunSubmission.model_validate(
        {
            "project_id": PROJECT_ID,
            "idempotency_key": "register-model-1234",
            "command": {
                "kind": "model.register",
                "experiment_id": "60000000-0000-0000-0000-000000000001",
                "candidate_id": "70000000-0000-0000-0000-000000000001",
                "name": "Churn champion",
                "approved": True,
            },
        }
    )

    assert isinstance(command.command, commands.ModelRegisterCommand)
    with pytest.raises(ValidationError):
        commands.RunSubmission.model_validate(
            {
                "project_id": PROJECT_ID,
                "idempotency_key": "unknown-command-123",
                "command": {"kind": "shell.exec", "command": "rm -rf /"},
            }
        )


def test_training_submission_infers_task_and_rejects_incompatible_metric(monkeypatch):
    calls = []
    monkeypatch.setattr(
        commands,
        "get_dataset",
        lambda *_args: {
            "status": "ready",
            "completeness": 92,
            "dataset_columns": [
                {"name": "revenue", "data_type": "DOUBLE", "unique_count": 500}
            ],
        },
    )
    monkeypatch.setattr(
        commands,
        "submit_run",
        lambda *_args: calls.append(_args) or {"status": "queued"},
    )
    submission = commands.RunSubmission(
        project_id=PROJECT_ID,
        idempotency_key="regression-model-1234",
        command={
            "kind": "training.start",
            "dataset_version_id": VERSION_ID,
            "name": "Revenue model",
            "config": {"target": "revenue"},
        },
    )

    commands.submit_command(submission, "user-id")

    assert calls[0][3]["config"]["task"] == "regression"
    assert calls[0][3]["config"]["primary_metric"] == "rmse"
    assert calls[0][3]["warnings"] == ["Dataset completeness is below 95%"]

    submission.command.config.task = "regression"
    submission.command.config.primary_metric = "accuracy"
    with pytest.raises(ValueError, match="incompatible"):
        commands.submit_command(submission, "user-id")
