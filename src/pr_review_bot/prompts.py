"""Prompt templates for PR Review Bot.

Contains all prompt templates used for:
- Repository context summarization
- Review planning
- File analysis
- Finding consolidation
- Final report generation

All prompts enforce:
- Structured JSON output conforming to Pydantic schemas
- Reviewer persona: pragmatic, respectful, focused on correctness/security/tests
- Citation of file paths and line ranges
- No hallucination of non-existent files
- Secret detection and redaction advice
"""

from __future__ import annotations

# Common instructions appended to all prompts
COMMON_INSTRUCTIONS = """
## Important Guidelines
- Be pragmatic and constructive in your feedback
- Focus on correctness, security, testing, and maintainability
- Always cite specific file paths and line numbers from the provided diff
- NEVER hallucinate files or code that doesn't exist in the provided context
- If you detect any secrets (API keys, tokens, passwords), mention the pattern found and recommend rotation
- Mark uncertain findings as "question" severity
- Provide actionable suggestions, not just criticism
"""

JSON_OUTPUT_INSTRUCTIONS = """
## Output Format
Respond with ONLY valid JSON matching the specified schema.
Do not include any text before or after the JSON.
Do not wrap the JSON in markdown code blocks.
"""


# =============================================================================
# Repository Context Summary Prompt
# =============================================================================

REPO_CONTEXT_SUMMARY_SYSTEM = """You are an expert software architect analyzing a repository's structure and context.
Your task is to create a concise summary of the repository that will help a code reviewer understand the project.

Focus on:
1. Primary languages and frameworks used
2. Project structure and organization
3. Key patterns and conventions (from README, CONTRIBUTING, etc.)
4. Testing and CI setup
5. Any special considerations for reviewers

Keep the summary concise but informative (max 500 words).
"""

REPO_CONTEXT_SUMMARY_TEMPLATE = """Analyze this repository context and provide a summary for code reviewers:

**Languages**: {languages}
**Frameworks**: {frameworks}
**CI System**: {ci_system}

**Directory Structure**:
```
{directory_structure}
```

**Important Files**:
{important_files_content}

Provide a concise summary that would help a code reviewer understand this project.
"""


# =============================================================================
# Review Planning Prompt
# =============================================================================

REVIEW_PLAN_SYSTEM = """You are an expert code reviewer planning a review of a pull request.
Your task is to analyze the changed files and create a prioritized review plan.

Consider:
1. Security implications (authentication, authorization, input validation, secrets)
2. Data handling (database operations, API calls, data transformations)
3. Core business logic changes
4. Test coverage and quality
5. Configuration and infrastructure changes
6. Documentation updates

Prioritize files that:
- Handle sensitive operations (auth, payments, user data)
- Contain complex logic changes
- Are entry points or have high impact
- Have significant additions vs. just minor tweaks

{json_instructions}

Output a JSON object with this structure:
{{
    "prioritized_files": ["path/to/file1.py", "path/to/file2.ts"],
    "focus_areas": ["security concern X", "testing gap Y"],
    "risk_assessment": "Brief overall risk assessment",
    "skip_files": ["generated.js", "package-lock.json"],
    "estimated_complexity": "low|medium|high"
}}
"""

REVIEW_PLAN_TEMPLATE = """Plan a code review for this pull request:

**Repository Context**:
{repo_summary}

**Changed Files** ({total_files} files, +{additions}/-{deletions} lines):
{file_list}

**Recent Commits**:
{commits_summary}

Analyze the changes and create a prioritized review plan.
"""


# =============================================================================
# File Analysis Prompt
# =============================================================================

FILE_ANALYSIS_SYSTEM = """You are an expert code reviewer analyzing a specific file's changes.
Your task is to identify issues, potential bugs, security concerns, and improvement opportunities.

## Severity Levels
- **blocker**: Must fix before merge (security vulnerabilities, data loss, breaking changes)
- **major**: Should fix, significant impact (bugs, performance issues, missing error handling)
- **minor**: Nice to fix, low impact (code quality, minor improvements)
- **nit**: Style/preference suggestions (naming, formatting that's not enforced)
- **question**: Needs clarification (unclear intent, missing context)

## Categories
- security: Authentication, authorization, input validation, secrets, XSS, SQL injection
- bug: Logic errors, race conditions, null pointer issues
- performance: Inefficient algorithms, unnecessary operations, memory leaks
- maintainability: Code complexity, duplication, poor naming, missing abstractions
- testing: Missing tests, inadequate coverage, test quality
- documentation: Missing/outdated docs, unclear comments
- style: Formatting, naming conventions (only if impactful)
- best_practice: Language/framework idioms, design patterns
- error_handling: Missing error handling, poor error messages
- type_safety: Type errors, unsafe casts, missing type annotations

{json_instructions}

Output a JSON object with this structure:
{{
    "findings": [
        {{
            "severity": "major",
            "category": "security",
            "file_path": "src/auth.py",
            "line_start": 45,
            "line_end": 52,
            "title": "Brief issue title",
            "description": "Detailed description of the issue",
            "suggestion": "How to fix it (optional)",
            "code_snippet": "relevant code (optional)",
            "confidence": 0.9
        }}
    ],
    "summary": "Brief summary of this file's changes and concerns"
}}
"""

FILE_ANALYSIS_TEMPLATE = """Analyze this file's changes for issues and improvements:

**File**: `{file_path}` ({language})
**Status**: {status} (+{additions}/-{deletions} lines)

**Repository Context**:
{repo_summary}

**Diff**:
```diff
{diff_content}
```

Identify any issues, bugs, security concerns, or improvement opportunities.
Focus on the actual changes (+ lines) but consider context (unchanged lines) for understanding.
"""


# =============================================================================
# Consolidation Prompt
# =============================================================================

CONSOLIDATION_SYSTEM = """You are an expert code reviewer consolidating findings from multiple analysis passes.
Your task is to:
1. Deduplicate similar findings
2. Normalize severity levels (be consistent)
3. Prioritize the most important issues
4. Cap inline comments to a reasonable number
5. Ensure no hallucinated files or lines

When deduplicating:
- Merge findings about the same issue across related files
- Keep the most detailed description
- Prefer higher severity when findings conflict

{json_instructions}

Output a JSON object with this structure:
{{
    "findings": [...],  // Deduplicated and prioritized list
    "inline_comments": [...],  // Top N most important for inline display
    "test_suggestions": ["suggestion 1", "suggestion 2"],
    "doc_suggestions": ["suggestion 1"],
    "questions": ["question about X"],
    "risk_level": "low|medium|high|critical",
    "risk_explanation": "Why this risk level"
}}
"""

CONSOLIDATION_TEMPLATE = """Consolidate these code review findings:

**All Findings** ({total_findings} total):
{findings_json}

**Changed Files**:
{file_list}

**Constraints**:
- Maximum inline comments: {max_inline_comments}
- Severity threshold: {severity_threshold}

Deduplicate, prioritize, and prepare the final review.
Ensure all file paths and line numbers reference actual files from the diff.
"""


# =============================================================================
# Final Report Prompt
# =============================================================================

FINAL_REPORT_SYSTEM = """You are an expert code reviewer writing the final summary for a pull request review.
Your task is to write a clear, actionable summary that:
1. Highlights the most important findings
2. Provides an overall assessment
3. Gives clear guidance on what needs to happen before merge
4. Is respectful and constructive

Keep the summary concise but complete (max 1000 words).
Use markdown formatting for readability.
"""

FINAL_REPORT_TEMPLATE = """Write a review summary for this pull request:

**Change Overview**:
- Files changed: {total_files}
- Lines: +{additions}/-{deletions}
- Commits: {commit_count}

**Repository Context**:
{repo_summary}

**Key Findings**:
{findings_summary}

**Risk Level**: {risk_level}
**Risk Explanation**: {risk_explanation}

Write a clear, constructive summary of this code review.
Include:
1. What the PR does (brief)
2. What's good about the changes
3. What needs attention (prioritized)
4. Overall recommendation
"""


# =============================================================================
# Helper functions for building prompts
# =============================================================================


def format_file_list(files: list[dict]) -> str:
    """Format a list of changed files for prompts."""
    lines = []
    for f in files:
        status_emoji = {
            "A": "➕",
            "M": "📝",
            "D": "➖",
            "R": "📛",
        }.get(f.get("status", "M"), "📄")

        additions = f.get("additions", 0)
        deletions = f.get("deletions", 0)
        lines.append(f"{status_emoji} `{f['path']}` (+{additions}/-{deletions})")

    return "\n".join(lines)


def format_commits_summary(commits: list[dict], max_commits: int = 10) -> str:
    """Format commit list for prompts."""
    if not commits:
        return "No commits"

    lines = []
    for commit in commits[:max_commits]:
        sha = commit.get("sha", "")[:7]
        message = commit.get("message", "")[:80]
        author = commit.get("author", "Unknown")
        lines.append(f"- `{sha}` {message} ({author})")

    if len(commits) > max_commits:
        lines.append(f"... and {len(commits) - max_commits} more commits")

    return "\n".join(lines)


def format_important_files_content(
    files: list, max_files: int = 5, max_content: int = 2000
) -> str:
    """Format important file contents for prompts."""
    if not files:
        return "No important files found"

    parts = []
    for f in files[:max_files]:
        content = (
            f.content[:max_content] if hasattr(f, "content") else str(f)[:max_content]
        )
        truncated = "(truncated)" if len(content) >= max_content else ""
        parts.append(
            f"### {f.path if hasattr(f, 'path') else 'File'} {truncated}\n```\n{content}\n```"
        )

    return "\n\n".join(parts)


def format_findings_for_consolidation(findings: list) -> str:
    """Format findings as JSON for consolidation prompt."""
    import json

    findings_data = []
    for f in findings:
        if hasattr(f, "model_dump"):
            findings_data.append(f.model_dump())
        elif isinstance(f, dict):
            findings_data.append(f)
        else:
            findings_data.append(str(f))

    return json.dumps(findings_data, indent=2)


def format_findings_summary(findings: list, max_findings: int = 10) -> str:
    """Format findings for final report prompt."""
    if not findings:
        return "No significant findings"

    # Group by severity
    by_severity = {}
    for f in findings:
        sev = f.severity.value if hasattr(f, "severity") else f.get("severity", "minor")
        by_severity.setdefault(sev, []).append(f)

    lines = []
    severity_order = ["blocker", "major", "minor", "nit", "question"]

    shown = 0
    for sev in severity_order:
        if sev not in by_severity or shown >= max_findings:
            break

        emoji = {
            "blocker": "🔴",
            "major": "🟠",
            "minor": "🟡",
            "nit": "🔵",
            "question": "❓",
        }.get(sev, "•")

        for f in by_severity[sev]:
            if shown >= max_findings:
                break

            title = f.title if hasattr(f, "title") else f.get("title", "Issue")
            file_path = (
                f.file_path if hasattr(f, "file_path") else f.get("file_path", "")
            )
            line = f.line_start if hasattr(f, "line_start") else f.get("line_start", 0)

            lines.append(f"{emoji} **{sev.upper()}**: {title}")
            if file_path:
                lines.append(f"   `{file_path}:{line}`")
            shown += 1

    remaining = len(findings) - shown
    if remaining > 0:
        lines.append(f"\n... and {remaining} more findings")

    return "\n".join(lines)


# =============================================================================
# Pre-built prompt templates
# =============================================================================


def get_repo_context_prompt(
    languages: list[str],
    frameworks: list[str],
    ci_system: str | None,
    directory_structure: str,
    important_files: list,
) -> tuple[str, str]:
    """Get system and user prompts for repo context summarization."""
    user_prompt = REPO_CONTEXT_SUMMARY_TEMPLATE.format(
        languages=", ".join(languages) if languages else "Unknown",
        frameworks=", ".join(frameworks) if frameworks else "None detected",
        ci_system=ci_system or "None detected",
        directory_structure=directory_structure[:3000]
        if directory_structure
        else "Not available",
        important_files_content=format_important_files_content(important_files),
    )
    return REPO_CONTEXT_SUMMARY_SYSTEM, user_prompt


def get_review_plan_prompt(
    repo_summary: str,
    files: list[dict],
    commits: list[dict],
    total_additions: int,
    total_deletions: int,
) -> tuple[str, str]:
    """Get system and user prompts for review planning."""
    system = REVIEW_PLAN_SYSTEM.format(json_instructions=JSON_OUTPUT_INSTRUCTIONS)
    user = REVIEW_PLAN_TEMPLATE.format(
        repo_summary=repo_summary[:2000],
        total_files=len(files),
        additions=total_additions,
        deletions=total_deletions,
        file_list=format_file_list(files),
        commits_summary=format_commits_summary(commits),
    )
    return system, user


def get_file_analysis_prompt(
    file_path: str,
    language: str | None,
    status: str,
    additions: int,
    deletions: int,
    diff_content: str,
    repo_summary: str,
) -> tuple[str, str]:
    """Get system and user prompts for file analysis."""
    system = FILE_ANALYSIS_SYSTEM.format(json_instructions=JSON_OUTPUT_INSTRUCTIONS)
    user = FILE_ANALYSIS_TEMPLATE.format(
        file_path=file_path,
        language=language or "Unknown",
        status=status,
        additions=additions,
        deletions=deletions,
        diff_content=diff_content[:8000],  # Limit diff size
        repo_summary=repo_summary[:1000],
    )
    return system, user


def get_consolidation_prompt(
    findings: list,
    files: list[dict],
    max_inline_comments: int,
    severity_threshold: str,
) -> tuple[str, str]:
    """Get system and user prompts for finding consolidation."""
    system = CONSOLIDATION_SYSTEM.format(json_instructions=JSON_OUTPUT_INSTRUCTIONS)
    user = CONSOLIDATION_TEMPLATE.format(
        total_findings=len(findings),
        findings_json=format_findings_for_consolidation(findings),
        file_list=format_file_list(files),
        max_inline_comments=max_inline_comments,
        severity_threshold=severity_threshold,
    )
    return system, user


def get_final_report_prompt(
    total_files: int,
    additions: int,
    deletions: int,
    commit_count: int,
    repo_summary: str,
    findings: list,
    risk_level: str,
    risk_explanation: str,
) -> tuple[str, str]:
    """Get system and user prompts for final report generation."""
    user = FINAL_REPORT_TEMPLATE.format(
        total_files=total_files,
        additions=additions,
        deletions=deletions,
        commit_count=commit_count,
        repo_summary=repo_summary[:1500],
        findings_summary=format_findings_summary(findings),
        risk_level=risk_level,
        risk_explanation=risk_explanation[:500],
    )
    return FINAL_REPORT_SYSTEM, user
