import pytest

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
            command=commands.TrainingStartCommand(config={"target": "churned"}),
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
