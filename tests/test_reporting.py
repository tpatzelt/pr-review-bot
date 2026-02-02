"""Tests for reporting helpers."""

from __future__ import annotations

from datetime import datetime

import pytest

from pr_review_bot.reporting import render_text
from pr_review_bot.schemas import (
    Finding,
    FindingCategory,
    FindingSeverity,
    InlineComment,
    ReviewReport,
    ReviewStats,
    RiskLevel,
)


@pytest.fixture
def sample_report() -> ReviewReport:
    """Create a fully-populated report for text rendering tests."""

    finding = Finding(
        severity=FindingSeverity.blocker,
        category=FindingCategory.security,
        file_path="src/app.py",
        line_start=10,
        line_end=12,
        title="Leaky secret",
        description="API key is logged to stdout.",
        suggestion="Remove logging or mask the value.",
        code_snippet="print(API_KEY)",
    )

    inline_comment = InlineComment(
        file_path="src/app.py",
        line=11,
        body="Avoid printing secrets",
    )

    stats = ReviewStats(
        files_changed=2,
        files_analyzed=2,
        additions=25,
        deletions=5,
        findings_count=1,
        inline_comments_count=1,
        analysis_time_seconds=12.5,
        llm_calls=3,
        tokens_used=1024,
    )

    return ReviewReport(
        summary="Overall good, but secrets need masking.",
        change_overview="Adds logging around auth logic.",
        findings=[finding],
        inline_comments=[inline_comment],
        test_suggestions=["Add regression test for auth logging"],
        doc_suggestions=["Document new environment variables"],
        questions=["Is logging required in production?"],
        risk_level=RiskLevel.high,
        risk_explanation="Secrets exposed in logs increase risk.",
        stats=stats,
        generated_at=datetime(2024, 1, 1, 12, 0, 0),
    )


def test_render_text_contains_key_sections(sample_report: ReviewReport):
    output = render_text(sample_report)

    assert "PR REVIEW REPORT" in output
    assert "Summary" in output
    assert "BLOCKER (1)" in output
    assert "src/app.py:10-12" in output
    assert "Statistics" in output
    assert output.endswith("\n")


def test_render_text_redacts_secrets():
    redacted_report = ReviewReport(
        summary="API_KEY=my-secret-value-12345678",
        change_overview="Minor updates",
    )

    output = render_text(redacted_report)

    assert "[ENV_SECRET_REDACTED]" in output
    assert "my-secret-value-12345678" not in output
