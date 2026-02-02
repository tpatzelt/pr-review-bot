"""Report generation for PR Review Bot.

Renders review results as:
- Markdown (for human reading and GitHub comments)
- JSON (for machine consumption and integrations)
- Plain text (for logs and lightweight terminals)
"""

from __future__ import annotations

import json
from datetime import datetime
from typing import Any

from pr_review_bot.redaction import redact_secrets_simple
from pr_review_bot.schemas import (
    Finding,
    FindingSeverity,
    InlineComment,
    ReviewReport,
    RiskLevel,
)


def render_markdown(report: ReviewReport, summary_only: bool = False) -> str:
    """Render a ReviewReport as Markdown.

    Args:
        report: The review report to render
        summary_only: If True, only render summary section (for GitHub comments)

    Returns:
        Markdown string
    """
    sections: list[str] = []

    # Header
    sections.append("# 🔍 PR Review Report")
    sections.append("")
    sections.append(
        f"*Generated at {report.generated_at.strftime('%Y-%m-%d %H:%M:%S UTC')}*"
    )
    sections.append("")

    # Risk badge
    risk_badge = _get_risk_badge(report.risk_level)
    sections.append(f"**Risk Level**: {risk_badge}")
    sections.append("")

    # Summary
    sections.append("## 📋 Summary")
    sections.append("")
    sections.append(redact_secrets_simple(report.summary))
    sections.append("")

    if summary_only:
        # Add quick stats
        sections.append("---")
        sections.append("")
        sections.append(_format_quick_stats(report))
        return "\n".join(sections)

    # Change Overview
    sections.append("## 📊 Change Overview")
    sections.append("")
    sections.append(redact_secrets_simple(report.change_overview))
    sections.append("")

    # Findings by severity
    if report.findings:
        sections.append("## 🔎 Findings")
        sections.append("")

        # Group by severity
        by_severity: dict[FindingSeverity, list[Finding]] = {}
        for finding in report.findings:
            by_severity.setdefault(finding.severity, []).append(finding)

        severity_order = [
            FindingSeverity.blocker,
            FindingSeverity.major,
            FindingSeverity.minor,
            FindingSeverity.nit,
            FindingSeverity.question,
        ]

        for severity in severity_order:
            findings = by_severity.get(severity, [])
            if findings:
                emoji = _get_severity_emoji(severity)
                sections.append(
                    f"### {emoji} {severity.value.title()} ({len(findings)})"
                )
                sections.append("")

                for finding in findings:
                    sections.append(_format_finding(finding))
                    sections.append("")

    # Inline Comments section
    if report.inline_comments:
        sections.append("## 💬 Inline Comments")
        sections.append("")
        sections.append(
            f"*{len(report.inline_comments)} inline comments will be posted to specific lines.*"
        )
        sections.append("")

        for comment in report.inline_comments[:10]:  # Show first 10
            sections.append(
                f"- `{comment.file_path}:{comment.line}` - {comment.body[:100]}..."
            )

        if len(report.inline_comments) > 10:
            sections.append(f"- ... and {len(report.inline_comments) - 10} more")
        sections.append("")

    # Test Suggestions
    if report.test_suggestions:
        sections.append("## 🧪 Test Suggestions")
        sections.append("")
        for suggestion in report.test_suggestions:
            sections.append(f"- {redact_secrets_simple(suggestion)}")
        sections.append("")

    # Documentation Suggestions
    if report.doc_suggestions:
        sections.append("## 📝 Documentation Suggestions")
        sections.append("")
        for suggestion in report.doc_suggestions:
            sections.append(f"- {redact_secrets_simple(suggestion)}")
        sections.append("")

    # Questions
    if report.questions:
        sections.append("## ❓ Questions")
        sections.append("")
        for question in report.questions:
            sections.append(f"- {redact_secrets_simple(question)}")
        sections.append("")

    # Risk Assessment
    sections.append("## ⚠️ Risk Assessment")
    sections.append("")
    sections.append(f"**Level**: {risk_badge}")
    sections.append("")
    if report.risk_explanation:
        sections.append(redact_secrets_simple(report.risk_explanation))
        sections.append("")

    # Stats footer
    sections.append("---")
    sections.append("")
    sections.append(_format_stats(report))

    return "\n".join(sections)


def render_json(report: ReviewReport) -> str:
    """Render a ReviewReport as JSON.

    Args:
        report: The review report to render

    Returns:
        JSON string
    """
    data = _report_to_dict(report)

    # Redact any secrets from string values
    data = _redact_dict(data)

    return json.dumps(data, indent=2, default=str)


def render_text(report: ReviewReport) -> str:
    """Render a ReviewReport as plain text without markdown or emoji."""

    def _section(title: str) -> list[str]:
        return [title, "-" * len(title)]

    lines: list[str] = []
    timestamp = report.generated_at.strftime("%Y-%m-%d %H:%M:%S UTC")

    lines.extend(["PR REVIEW REPORT", "================", f"Generated: {timestamp}"])
    lines.append(f"Risk Level: {report.risk_level.value.upper()}")
    lines.append("")

    lines.extend(_section("Summary"))
    lines.append(redact_secrets_simple(report.summary))
    lines.append("")

    lines.extend(_section("Change Overview"))
    lines.append(redact_secrets_simple(report.change_overview))
    lines.append("")

    if report.findings:
        lines.extend(_section("Findings"))
        severity_order = [
            FindingSeverity.blocker,
            FindingSeverity.major,
            FindingSeverity.minor,
            FindingSeverity.nit,
            FindingSeverity.question,
        ]

        for severity in severity_order:
            by_severity = [f for f in report.findings if f.severity == severity]
            if not by_severity:
                continue

            lines.append(f"{severity.value.upper()} ({len(by_severity)})")
            for finding in by_severity:
                location = f"{finding.file_path}:{finding.line_start}"
                if finding.line_end and finding.line_end != finding.line_start:
                    location += f"-{finding.line_end}"

                lines.append(f"  - {finding.title} [{location}]")
                lines.append(f"    Category: {finding.category.value}")
                lines.append(
                    f"    Details: {redact_secrets_simple(finding.description)}"
                )

                if finding.suggestion:
                    lines.append(
                        f"    Suggestion: {redact_secrets_simple(finding.suggestion)}"
                    )

                if finding.code_snippet:
                    lines.append("    Code Snippet:")
                    for snippet_line in redact_secrets_simple(
                        finding.code_snippet
                    ).splitlines():
                        lines.append(f"      {snippet_line}")

            lines.append("")
    else:
        lines.extend(_section("Findings"))
        lines.append("No findings recorded.")
        lines.append("")

    if report.inline_comments:
        lines.extend(_section("Inline Comments"))
        preview = report.inline_comments[:10]
        for comment in preview:
            lines.append(
                f"- {comment.file_path}:{comment.line} | {redact_secrets_simple(comment.body)}"
            )
        if len(report.inline_comments) > len(preview):
            remaining = len(report.inline_comments) - len(preview)
            lines.append(f"- ...and {remaining} more inline comments")
        lines.append("")

    if report.test_suggestions:
        lines.extend(_section("Test Suggestions"))
        for suggestion in report.test_suggestions:
            lines.append(f"- {redact_secrets_simple(suggestion)}")
        lines.append("")

    if report.doc_suggestions:
        lines.extend(_section("Documentation Suggestions"))
        for suggestion in report.doc_suggestions:
            lines.append(f"- {redact_secrets_simple(suggestion)}")
        lines.append("")

    if report.questions:
        lines.extend(_section("Questions"))
        for question in report.questions:
            lines.append(f"- {redact_secrets_simple(question)}")
        lines.append("")

    lines.extend(_section("Risk Assessment"))
    lines.append(f"Level: {report.risk_level.value}")
    if report.risk_explanation:
        lines.append(redact_secrets_simple(report.risk_explanation))
    else:
        lines.append("No additional risk explanation provided.")
    lines.append("")

    lines.extend(_section("Statistics"))
    lines.append(f"Files changed: {report.stats.files_changed}")
    lines.append(f"Files analyzed: {report.stats.files_analyzed}")
    lines.append(f"Lines delta: +{report.stats.additions}/-{report.stats.deletions}")
    lines.append(f"Findings: {report.stats.findings_count}")
    lines.append(f"Inline comments: {report.stats.inline_comments_count}")
    lines.append(f"Analysis time (s): {report.stats.analysis_time_seconds:.1f}")
    lines.append(f"LLM calls: {report.stats.llm_calls}")
    lines.append(f"Tokens used (approx): {report.stats.tokens_used}")

    return "\n".join(lines).strip() + "\n"


def _report_to_dict(report: ReviewReport) -> dict[str, Any]:
    """Convert ReviewReport to dictionary."""
    return {
        "summary": report.summary,
        "change_overview": report.change_overview,
        "findings": [
            {
                "severity": f.severity.value,
                "category": f.category.value,
                "file_path": f.file_path,
                "line_start": f.line_start,
                "line_end": f.line_end,
                "title": f.title,
                "description": f.description,
                "suggestion": f.suggestion,
                "confidence": f.confidence,
            }
            for f in report.findings
        ],
        "inline_comments": [
            {
                "file_path": c.file_path,
                "line": c.line,
                "body": c.body,
                "severity": c.severity.value,
            }
            for c in report.inline_comments
        ],
        "test_suggestions": report.test_suggestions,
        "doc_suggestions": report.doc_suggestions,
        "questions": report.questions,
        "risk_level": report.risk_level.value,
        "risk_explanation": report.risk_explanation,
        "stats": {
            "files_changed": report.stats.files_changed,
            "files_analyzed": report.stats.files_analyzed,
            "additions": report.stats.additions,
            "deletions": report.stats.deletions,
            "findings_count": report.stats.findings_count,
            "inline_comments_count": report.stats.inline_comments_count,
            "analysis_time_seconds": report.stats.analysis_time_seconds,
            "llm_calls": report.stats.llm_calls,
            "tokens_used": report.stats.tokens_used,
        },
        "generated_at": report.generated_at.isoformat(),
    }


def _redact_dict(data: dict | list | Any) -> dict | list | Any:
    """Recursively redact secrets from dict/list."""
    if isinstance(data, dict):
        return {k: _redact_dict(v) for k, v in data.items()}
    elif isinstance(data, list):
        return [_redact_dict(item) for item in data]
    elif isinstance(data, str):
        return redact_secrets_simple(data)
    return data


def _get_severity_emoji(severity: FindingSeverity) -> str:
    """Get emoji for severity level."""
    return {
        FindingSeverity.blocker: "🔴",
        FindingSeverity.major: "🟠",
        FindingSeverity.minor: "🟡",
        FindingSeverity.nit: "🔵",
        FindingSeverity.question: "❓",
    }.get(severity, "•")


def _get_risk_badge(risk_level: RiskLevel) -> str:
    """Get badge text for risk level."""
    badges = {
        RiskLevel.low: "🟢 Low",
        RiskLevel.medium: "🟡 Medium",
        RiskLevel.high: "🟠 High",
        RiskLevel.critical: "🔴 Critical",
    }
    return badges.get(risk_level, "⚪ Unknown")


def _format_finding(finding: Finding) -> str:
    """Format a single finding as markdown."""
    lines = []

    # Title with location
    location = f"`{finding.file_path}:{finding.line_start}"
    if finding.line_end and finding.line_end != finding.line_start:
        location += f"-{finding.line_end}"
    location += "`"

    lines.append(f"**{finding.title}**")
    lines.append(f"📍 {location} | 🏷️ {finding.category.value}")
    lines.append("")
    lines.append(redact_secrets_simple(finding.description))

    if finding.suggestion:
        lines.append("")
        lines.append(f"💡 **Suggestion**: {redact_secrets_simple(finding.suggestion)}")

    if finding.code_snippet:
        lines.append("")
        lines.append("```")
        lines.append(redact_secrets_simple(finding.code_snippet))
        lines.append("```")

    return "\n".join(lines)


def _format_quick_stats(report: ReviewReport) -> str:
    """Format quick stats for summary-only view."""
    severity_counts = {}
    for f in report.findings:
        sev = f.severity.value
        severity_counts[sev] = severity_counts.get(sev, 0) + 1

    parts = []
    for sev in ["blocker", "major", "minor", "nit", "question"]:
        if sev in severity_counts:
            emoji = _get_severity_emoji(FindingSeverity(sev))
            parts.append(f"{emoji} {severity_counts[sev]} {sev}")

    stats_line = " | ".join(parts) if parts else "No issues found"

    return f"""📊 **Stats**: {report.stats.files_changed} files changed | +{report.stats.additions}/-{report.stats.deletions} lines
🔎 **Findings**: {stats_line}"""


def _format_stats(report: ReviewReport) -> str:
    """Format stats footer."""
    return f"""📊 **Review Statistics**
- Files changed: {report.stats.files_changed}
- Files analyzed: {report.stats.files_analyzed}
- Lines: +{report.stats.additions}/-{report.stats.deletions}
- Findings: {report.stats.findings_count}
- Inline comments: {report.stats.inline_comments_count}
- Analysis time: {report.stats.analysis_time_seconds:.1f}s
- LLM calls: {report.stats.llm_calls}
- Tokens used: ~{report.stats.tokens_used}"""


def format_inline_comment_body(
    finding: Finding | InlineComment,
    include_severity: bool = True,
) -> str:
    """Format the body of an inline comment for GitHub.

    Args:
        finding: Finding or InlineComment to format
        include_severity: Whether to include severity badge

    Returns:
        Formatted comment body
    """
    lines = []

    if include_severity:
        severity = (
            finding.severity if hasattr(finding, "severity") else FindingSeverity.minor
        )
        emoji = _get_severity_emoji(severity)
        lines.append(f"{emoji} **{severity.value.upper()}**")
        lines.append("")

    if isinstance(finding, Finding):
        lines.append(f"**{finding.title}**")
        lines.append("")
        lines.append(redact_secrets_simple(finding.description))

        if finding.suggestion:
            lines.append("")
            lines.append(f"💡 {redact_secrets_simple(finding.suggestion)}")
    else:
        lines.append(redact_secrets_simple(finding.body))

    return "\n".join(lines)


def create_github_review_body(
    report: ReviewReport,
    unmapped_comments: list[InlineComment] | None = None,
) -> str:
    """Create the body for a GitHub PR review.

    Args:
        report: Review report
        unmapped_comments: Comments that couldn't be mapped to diff positions

    Returns:
        Markdown body for GitHub review
    """
    sections = []

    # Summary header
    risk_badge = _get_risk_badge(report.risk_level)
    sections.append(f"## 🔍 PR Review - {risk_badge}")
    sections.append("")
    sections.append(redact_secrets_simple(report.summary))
    sections.append("")

    # Quick stats
    sections.append("---")
    sections.append(_format_quick_stats(report))
    sections.append("")

    # Unmapped comments (if any)
    if unmapped_comments:
        sections.append("### Additional Comments")
        sections.append("")
        sections.append("*These comments couldn't be mapped to specific diff lines:*")
        sections.append("")
        for comment in unmapped_comments:
            sections.append(
                f"- **{comment.file_path}:{comment.line}** - {comment.body[:200]}"
            )
        sections.append("")

    # Risk explanation
    if report.risk_explanation:
        sections.append("### Risk Assessment")
        sections.append("")
        sections.append(redact_secrets_simple(report.risk_explanation))
        sections.append("")

    # Questions
    if report.questions:
        sections.append("### Questions")
        sections.append("")
        for q in report.questions:
            sections.append(f"- {redact_secrets_simple(q)}")
        sections.append("")

    return "\n".join(sections)
