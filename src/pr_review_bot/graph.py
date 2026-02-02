"""LangGraph workflow for PR review.

Implements a multi-step agentic workflow:
1. load_config_node - Load and validate configuration
2. collect_repo_context_node - Scan repository for context
3. collect_diff_node - Get diff between refs
4. plan_review_node - LLM plans prioritized review
5. analyze_files_node - Map-reduce analysis of files
6. consolidate_findings_node - Dedupe and normalize findings
7. generate_report_node - Create final report
8. github_post_node - (Optional) Post to GitHub

Uses conditional edges for:
- Large diff summarization
- Compliance mode handling
"""

from __future__ import annotations

import fnmatch
import time
from datetime import datetime
from typing import Any, Callable

from langgraph.graph import END, StateGraph

from pr_review_bot.config import BotConfig
from pr_review_bot.git_tools import get_diff_result
from pr_review_bot.llm import LLMError, LLMSession, OllamaUnavailableError
from pr_review_bot.prompts import (
    get_consolidation_prompt,
    get_file_analysis_prompt,
    get_final_report_prompt,
    get_repo_context_prompt,
    get_review_plan_prompt,
)
from pr_review_bot.redaction import redact_secrets_simple
from pr_review_bot.repo_context import collect_repo_context, summarize_repo_context
from pr_review_bot.schemas import (
    DiffResult,
    Finding,
    FindingCategory,
    FindingSeverity,
    GraphState,
    InlineComment,
    RepoContext,
    ReviewPlan,
    ReviewReport,
    ReviewStats,
    RiskLevel,
    TelemetryData,
)


def create_review_graph(config: BotConfig) -> StateGraph:
    """Create the LangGraph workflow for PR review.

    Args:
        config: Bot configuration

    Returns:
        Compiled StateGraph
    """
    # Create the graph with GraphState as the state type
    workflow = StateGraph(GraphState)

    # Add nodes
    workflow.add_node("load_config", load_config_node)
    workflow.add_node("collect_repo_context", collect_repo_context_node)
    workflow.add_node("collect_diff", collect_diff_node)
    workflow.add_node("plan_review", plan_review_node)
    workflow.add_node("analyze_files", analyze_files_node)
    workflow.add_node("consolidate_findings", consolidate_findings_node)
    workflow.add_node("generate_report", generate_report_node)

    # Define edges
    workflow.set_entry_point("load_config")
    workflow.add_edge("load_config", "collect_repo_context")
    workflow.add_edge("collect_repo_context", "collect_diff")
    workflow.add_edge("collect_diff", "plan_review")
    workflow.add_edge("plan_review", "analyze_files")
    workflow.add_edge("analyze_files", "consolidate_findings")
    workflow.add_edge("consolidate_findings", "generate_report")
    workflow.add_edge("generate_report", END)

    return workflow.compile()


def run_review(
    graph: StateGraph,
    initial_state: GraphState,
    progress_callback: Callable[..., None] | None = None,
) -> GraphState:
    """Run the review workflow.

    Args:
        graph: Compiled StateGraph
        initial_state: Initial state with config and refs
        progress_callback: Optional callback for progress updates

    Returns:
        Final GraphState with review results
    """
    # Initialize telemetry
    initial_state.telemetry = TelemetryData(start_time=datetime.utcnow())

    def _update_progress(message: str) -> None:
        if not progress_callback:
            return
        try:
            progress_callback(message)
        except TypeError:
            try:
                progress_callback(description=message)
            except Exception:
                return

    node_messages = {
        "load_config": "Loading configuration...",
        "collect_repo_context": "Collecting repository context...",
        "collect_diff": "Collecting diff...",
        "plan_review": "Planning review...",
        "analyze_files": "Analyzing files...",
        "consolidate_findings": "Consolidating findings...",
        "generate_report": "Generating report...",
    }

    # Run the graph
    try:
        result: GraphState | dict[str, Any] | None = None

        if progress_callback:
            state_dict = initial_state.model_dump()
            try:
                for event in graph.stream(initial_state, stream_mode="updates"):
                    if not isinstance(event, dict) or not event:
                        continue

                    node_name, update = next(iter(event.items()))
                    message = node_messages.get(
                        node_name, f"Running {node_name.replace('_', ' ')}..."
                    )
                    _update_progress(message)

                    if isinstance(update, GraphState):
                        result = update
                        state_dict = update.model_dump()
                    elif isinstance(update, dict):
                        state_dict.update(update)
                        result = GraphState(**state_dict)

                if result is None:
                    result = graph.invoke(initial_state)
            except TypeError:
                # Fallback if stream_mode is not supported
                result = graph.invoke(initial_state)
        else:
            result = graph.invoke(initial_state)

        # Update telemetry
        if isinstance(result, dict):
            result = GraphState(**result)
        if isinstance(result, GraphState):
            result.telemetry.end_time = datetime.utcnow()

        return result

    except Exception as e:
        initial_state.errors.append(str(e))
        initial_state.telemetry.end_time = datetime.utcnow()
        raise


# =============================================================================
# Graph Nodes
# =============================================================================


def load_config_node(state: GraphState) -> dict[str, Any]:
    """Load and validate configuration."""
    start_time = time.time()

    # Config is already loaded in state, just validate
    config = state.config

    # Check if compliance mode should disable persistent memory
    if config.safety.compliance_mode:
        return {
            "persistent_memory_enabled": False,
            "telemetry": _update_telemetry(state.telemetry, "load_config", start_time),
        }

    return {
        "persistent_memory_enabled": config.safety.persistent_memory,
        "telemetry": _update_telemetry(state.telemetry, "load_config", start_time),
    }


def collect_repo_context_node(state: GraphState) -> dict[str, Any]:
    """Collect repository context information."""
    start_time = time.time()

    try:
        repo_context = collect_repo_context(state.repo_path)

        return {
            "repo_context": repo_context,
            "telemetry": _update_telemetry(
                state.telemetry, "collect_repo_context", start_time
            ),
        }

    except Exception as e:
        return {
            "repo_context": RepoContext(),
            "errors": state.errors + [f"Failed to collect repo context: {e}"],
            "telemetry": _update_telemetry(
                state.telemetry, "collect_repo_context", start_time
            ),
        }


def collect_diff_node(state: GraphState) -> dict[str, Any]:
    """Collect diff between base and head refs."""
    start_time = time.time()

    try:
        diff = get_diff_result(
            state.repo_path,
            state.base_ref,
            state.head_ref,
            context_lines=state.config.review.context_lines,
        )

        return {
            "diff": diff,
            "telemetry": _update_telemetry(state.telemetry, "collect_diff", start_time),
        }

    except Exception as e:
        return {
            "errors": state.errors + [f"Failed to collect diff: {e}"],
            "telemetry": _update_telemetry(state.telemetry, "collect_diff", start_time),
        }


def plan_review_node(state: GraphState) -> dict[str, Any]:
    """Use LLM to plan the review - prioritize files and identify focus areas."""
    start_time = time.time()

    if state.diff is None:
        return {
            "review_plan": ReviewPlan(),
            "errors": state.errors + ["No diff available for planning"],
            "telemetry": _update_telemetry(state.telemetry, "plan_review", start_time),
        }

    try:
        # Create LLM session
        llm = LLMSession(state.config.llm)

        # Build repo summary for context
        repo_summary = ""
        if state.repo_context:
            repo_summary = summarize_repo_context(state.repo_context)

        # Prepare file list
        files = [
            {
                "path": f.path,
                "status": f.status,
                "additions": f.additions,
                "deletions": f.deletions,
            }
            for f in state.diff.files
        ]

        # Get prompts
        system_prompt, user_prompt = get_review_plan_prompt(
            repo_summary=repo_summary,
            files=files,
            commits=state.diff.commits,
            total_additions=state.diff.total_additions,
            total_deletions=state.diff.total_deletions,
        )

        # Invoke LLM
        result = llm.invoke_json(system_prompt, user_prompt, schema=ReviewPlan)

        # Update telemetry
        telemetry = _update_telemetry(state.telemetry, "plan_review", start_time)
        telemetry.llm_call_count += llm.call_count
        telemetry.llm_total_tokens += llm.total_input_tokens + llm.total_output_tokens

        return {
            "review_plan": result,
            "telemetry": telemetry,
        }

    except OllamaUnavailableError as e:
        return {
            "review_plan": _create_default_plan(state.diff),
            "errors": state.errors + [f"Ollama unavailable, using default plan: {e}"],
            "telemetry": _update_telemetry(state.telemetry, "plan_review", start_time),
        }
    except LLMError as e:
        return {
            "review_plan": _create_default_plan(state.diff),
            "errors": state.errors + [f"LLM error in planning: {e}"],
            "telemetry": _update_telemetry(state.telemetry, "plan_review", start_time),
        }


def analyze_files_node(state: GraphState) -> dict[str, Any]:
    """Analyze each file's changes using LLM."""
    start_time = time.time()

    if state.diff is None:
        return {
            "findings": [],
            "errors": state.errors + ["No diff available for analysis"],
            "telemetry": _update_telemetry(
                state.telemetry, "analyze_files", start_time
            ),
        }

    findings: list[Finding] = []
    errors: list[str] = []

    try:
        llm = LLMSession(state.config.llm)
        repo_summary = (
            summarize_repo_context(state.repo_context) if state.repo_context else ""
        )

        # Get files to analyze (respecting plan and ignore patterns)
        files_to_analyze = _get_files_to_analyze(state)

        for file_diff in files_to_analyze:
            try:
                file_findings = _analyze_single_file(
                    file_diff,
                    repo_summary,
                    llm,
                    state.config,
                )
                findings.extend(file_findings)
            except LLMError as e:
                errors.append(f"Error analyzing {file_diff.path}: {e}")

        # Update telemetry
        telemetry = _update_telemetry(state.telemetry, "analyze_files", start_time)
        telemetry.llm_call_count += llm.call_count
        telemetry.llm_total_tokens += llm.total_input_tokens + llm.total_output_tokens

        return {
            "findings": findings,
            "errors": state.errors + errors,
            "telemetry": telemetry,
        }

    except OllamaUnavailableError as e:
        return {
            "findings": [],
            "errors": state.errors + [f"Ollama unavailable: {e}"],
            "telemetry": _update_telemetry(
                state.telemetry, "analyze_files", start_time
            ),
        }


def consolidate_findings_node(state: GraphState) -> dict[str, Any]:
    """Consolidate, dedupe, and prioritize findings."""
    start_time = time.time()

    if not state.findings:
        return {
            "inline_comments": [],
            "telemetry": _update_telemetry(
                state.telemetry, "consolidate_findings", start_time
            ),
        }

    try:
        llm = LLMSession(state.config.llm)

        # Prepare file list for validation
        files = [
            {
                "path": f.path,
                "status": f.status,
                "additions": f.additions,
                "deletions": f.deletions,
            }
            for f in (state.diff.files if state.diff else [])
        ]

        # Get prompts
        system_prompt, user_prompt = get_consolidation_prompt(
            findings=state.findings,
            files=files,
            max_inline_comments=state.config.review.max_inline_comments,
            severity_threshold=state.config.output.severity_threshold,
        )

        # Invoke LLM
        result = llm.invoke_json(system_prompt, user_prompt)

        # Parse consolidated findings
        consolidated_findings = _parse_findings(result.get("findings", []))
        inline_comments = _parse_inline_comments(
            result.get("inline_comments", []),
            state.config.review.max_inline_comments,
        )

        # Store additional data in session memory
        session_memory = state.session_memory.copy()
        session_memory["test_suggestions"] = result.get("test_suggestions", [])
        session_memory["doc_suggestions"] = result.get("doc_suggestions", [])
        session_memory["questions"] = result.get("questions", [])
        session_memory["risk_level"] = result.get("risk_level", "medium")
        session_memory["risk_explanation"] = result.get("risk_explanation", "")

        # Update telemetry
        telemetry = _update_telemetry(
            state.telemetry, "consolidate_findings", start_time
        )
        telemetry.llm_call_count += llm.call_count
        telemetry.llm_total_tokens += llm.total_input_tokens + llm.total_output_tokens

        return {
            "findings": consolidated_findings,
            "inline_comments": inline_comments,
            "session_memory": session_memory,
            "telemetry": telemetry,
        }

    except (OllamaUnavailableError, LLMError) as e:
        # Fall back to simple deduplication
        deduped = _simple_dedupe_findings(state.findings)
        inline_comments = [
            f.to_inline_comment()
            for f in deduped[: state.config.review.max_inline_comments]
        ]

        return {
            "findings": deduped,
            "inline_comments": inline_comments,
            "errors": state.errors
            + [f"LLM error in consolidation, using simple dedupe: {e}"],
            "telemetry": _update_telemetry(
                state.telemetry, "consolidate_findings", start_time
            ),
        }


def generate_report_node(state: GraphState) -> dict[str, Any]:
    """Generate the final review report."""
    start_time = time.time()

    try:
        llm = LLMSession(state.config.llm)
        repo_summary = (
            summarize_repo_context(state.repo_context) if state.repo_context else ""
        )

        # Get risk info from session memory
        risk_level = state.session_memory.get("risk_level", "medium")
        risk_explanation = state.session_memory.get("risk_explanation", "")

        # Get prompts for summary generation
        system_prompt, user_prompt = get_final_report_prompt(
            total_files=state.diff.total_files if state.diff else 0,
            additions=state.diff.total_additions if state.diff else 0,
            deletions=state.diff.total_deletions if state.diff else 0,
            commit_count=len(state.diff.commits) if state.diff else 0,
            repo_summary=repo_summary,
            findings=state.findings,
            risk_level=risk_level,
            risk_explanation=risk_explanation,
        )

        # Generate summary
        summary = llm.invoke(system_prompt, user_prompt)
        summary = redact_secrets_simple(summary)

        # Build change overview
        change_overview = _build_change_overview(state.diff)

        # Calculate stats
        end_time = datetime.utcnow()
        duration = (end_time - state.telemetry.start_time).total_seconds()

        stats = ReviewStats(
            files_changed=state.diff.total_files if state.diff else 0,
            files_analyzed=len(_get_files_to_analyze(state)),
            additions=state.diff.total_additions if state.diff else 0,
            deletions=state.diff.total_deletions if state.diff else 0,
            findings_count=len(state.findings),
            inline_comments_count=len(state.inline_comments),
            analysis_time_seconds=duration,
            llm_calls=state.telemetry.llm_call_count + llm.call_count,
            tokens_used=state.telemetry.llm_total_tokens
            + llm.total_input_tokens
            + llm.total_output_tokens,
        )

        # Create report
        report = ReviewReport(
            summary=summary,
            change_overview=change_overview,
            findings=state.findings,
            inline_comments=state.inline_comments,
            test_suggestions=state.session_memory.get("test_suggestions", []),
            doc_suggestions=state.session_memory.get("doc_suggestions", []),
            questions=state.session_memory.get("questions", []),
            risk_level=RiskLevel(risk_level)
            if risk_level in RiskLevel.__members__
            else RiskLevel.medium,
            risk_explanation=risk_explanation,
            stats=stats,
        )

        # Update telemetry
        telemetry = _update_telemetry(state.telemetry, "generate_report", start_time)
        telemetry.llm_call_count += llm.call_count
        telemetry.llm_total_tokens += llm.total_input_tokens + llm.total_output_tokens
        telemetry.end_time = end_time

        return {
            "report": report,
            "telemetry": telemetry,
        }

    except (OllamaUnavailableError, LLMError) as e:
        print(e)
        # Create minimal report
        report = ReviewReport(
            summary=f"Review completed with errors. {len(state.findings)} findings identified.",
            change_overview=_build_change_overview(state.diff),
            findings=state.findings,
            inline_comments=state.inline_comments,
            risk_level=RiskLevel.medium,
            risk_explanation="Unable to generate full assessment due to LLM error",
        )

        return {
            "report": report,
            "errors": state.errors + [f"LLM error in report generation: {e}"],
            "telemetry": _update_telemetry(
                state.telemetry, "generate_report", start_time
            ),
        }


# =============================================================================
# Helper Functions
# =============================================================================


def _update_telemetry(
    telemetry: TelemetryData, node_name: str, start_time: float
) -> TelemetryData:
    """Update telemetry with node timing."""
    duration = time.time() - start_time
    telemetry.node_timings[node_name] = duration
    return telemetry


def _create_default_plan(diff: DiffResult) -> ReviewPlan:
    """Create a default review plan when LLM is unavailable."""
    # Prioritize by file type and size
    priority_extensions = {".py", ".ts", ".js", ".go", ".rs", ".java", ".rb"}

    prioritized = []
    skip = []

    for f in diff.files:
        ext = "." + f.path.rsplit(".", 1)[-1] if "." in f.path else ""

        # Skip generated/lock files
        if any(pattern in f.path.lower() for pattern in ["lock", "generated", ".min."]):
            skip.append(f.path)
        elif ext in priority_extensions:
            prioritized.append(f.path)

    # Add remaining files
    for f in diff.files:
        if f.path not in prioritized and f.path not in skip:
            prioritized.append(f.path)

    return ReviewPlan(
        prioritized_files=prioritized,
        focus_areas=["security", "error handling", "test coverage"],
        risk_assessment="Default assessment - LLM unavailable",
        skip_files=skip,
        estimated_complexity="medium",
    )


def _get_files_to_analyze(state: GraphState) -> list:
    """Get list of files to analyze, respecting plan and ignore patterns."""
    if state.diff is None:
        return []

    files = state.diff.files
    ignore_patterns = state.config.review.ignore_patterns

    # Filter out ignored files
    filtered = []
    for f in files:
        should_skip = False
        for pattern in ignore_patterns:
            if fnmatch.fnmatch(f.path, pattern) or fnmatch.fnmatch(
                f.path.split("/")[-1], pattern
            ):
                should_skip = True
                break
        if not should_skip and not f.is_binary:
            filtered.append(f)

    # If we have a plan with skip_files, also skip those
    if state.review_plan and state.review_plan.skip_files:
        filtered = [f for f in filtered if f.path not in state.review_plan.skip_files]

    # Respect file size limits
    max_size = state.config.review.max_file_size_kb * 1024
    filtered = [
        f
        for f in filtered
        if sum(len(h.header) + len("\n".join(h.lines)) for h in f.hunks) < max_size
    ]

    return filtered


def _analyze_single_file(
    file_diff, repo_summary: str, llm: LLMSession, config: BotConfig
) -> list[Finding]:
    """Analyze a single file and return findings."""
    # Build diff content
    diff_lines = []
    for hunk in file_diff.hunks:
        diff_lines.append(hunk.header)
        diff_lines.extend(hunk.lines)
    diff_content = "\n".join(diff_lines)

    # Get prompts
    system_prompt, user_prompt = get_file_analysis_prompt(
        file_path=file_diff.path,
        language=file_diff.language,
        status=file_diff.status,
        additions=file_diff.additions,
        deletions=file_diff.deletions,
        diff_content=diff_content,
        repo_summary=repo_summary,
    )

    # Invoke LLM
    result = llm.invoke_json(system_prompt, user_prompt)

    # Parse findings
    return _parse_findings(result.get("findings", []))


def _parse_findings(findings_data: list) -> list[Finding]:
    """Parse raw findings data into Finding objects."""
    findings = []
    for f in findings_data:
        try:
            # Handle severity
            severity = f.get("severity", "minor")
            if isinstance(severity, str):
                severity = FindingSeverity(severity.lower())

            # Handle category
            category = f.get("category", "other")
            if isinstance(category, str):
                try:
                    category = FindingCategory(
                        category.lower().replace("-", "_").replace(" ", "_")
                    )
                except ValueError:
                    category = FindingCategory.other

            finding = Finding(
                severity=severity,
                category=category,
                file_path=f.get("file_path", "unknown"),
                line_start=f.get("line_start", 1),
                line_end=f.get("line_end"),
                title=f.get("title", "Issue found"),
                description=f.get("description", ""),
                suggestion=f.get("suggestion"),
                code_snippet=f.get("code_snippet"),
                confidence=f.get("confidence", 0.8),
            )
            findings.append(finding)
        except (ValueError, KeyError) as e:
            # Skip invalid findings
            continue

    return findings


def _parse_inline_comments(
    comments_data: list, max_comments: int
) -> list[InlineComment]:
    """Parse raw inline comment data into InlineComment objects."""
    comments = []
    for c in comments_data[:max_comments]:
        try:
            severity = c.get("severity", "minor")
            if isinstance(severity, str):
                severity = FindingSeverity(severity.lower())

            comment = InlineComment(
                file_path=c.get("file_path", "unknown"),
                line=c.get("line", 1),
                body=c.get("body", ""),
                severity=severity,
            )
            comments.append(comment)
        except (ValueError, KeyError):
            continue

    return comments


def _simple_dedupe_findings(findings: list[Finding]) -> list[Finding]:
    """Simple deduplication of findings based on file/line/title."""
    seen = set()
    deduped = []

    for f in findings:
        key = (f.file_path, f.line_start, f.title.lower()[:50])
        if key not in seen:
            seen.add(key)
            deduped.append(f)

    # Sort by severity
    severity_order = {"blocker": 0, "major": 1, "minor": 2, "nit": 3, "question": 4}
    deduped.sort(key=lambda x: severity_order.get(x.severity.value, 5))

    return deduped


def _build_change_overview(diff: DiffResult | None) -> str:
    """Build a change overview string."""
    if diff is None:
        return "No diff information available."

    lines = [
        f"**Files Changed**: {diff.total_files}",
        f"**Additions**: +{diff.total_additions}",
        f"**Deletions**: -{diff.total_deletions}",
        "",
        "**Changed Files**:",
    ]

    for f in diff.files[:20]:  # Limit to 20 files
        status_emoji = {"A": "➕", "M": "📝", "D": "➖", "R": "📛"}.get(f.status, "📄")
        lines.append(f"- {status_emoji} `{f.path}` (+{f.additions}/-{f.deletions})")

    if len(diff.files) > 20:
        lines.append(f"- ... and {len(diff.files) - 20} more files")

    return "\n".join(lines)
