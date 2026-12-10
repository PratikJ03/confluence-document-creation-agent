"""
tests/test_jira.py — Unit tests for Jira task creation and validation.
"""

from unittest.mock import MagicMock
import pytest
from document_generator import ConfluenceDocumentOrchestrator
from validators import validate_jira_input


def test_validate_jira_input_valid():
    errors = validate_jira_input(
        project_key="KAN",
        summary="Implement Redis session caching",
        issue_type="Task",
        description="Detailed description text",
    )
    assert errors == []


def test_validate_jira_input_invalid_project_key():
    errors = validate_jira_input(
        project_key="invalid_lowercase_key_123456789",
        summary="Implement caching",
        issue_type="Task",
    )
    assert len(errors) > 0
    assert any("Invalid project key" in e for e in errors)


def test_validate_jira_input_empty_summary():
    errors = validate_jira_input(
        project_key="KAN",
        summary="",
        issue_type="Task",
    )
    assert any("summary / title cannot be empty" in e for e in errors)


def test_validate_jira_input_invalid_issue_type():
    errors = validate_jira_input(
        project_key="KAN",
        summary="Valid summary",
        issue_type="SuperTask",
    )
    assert any("Invalid issue type" in e for e in errors)
