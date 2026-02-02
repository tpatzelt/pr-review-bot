"""Typer CLI application for PR Review Bot.

Commands:
- review: Analyze a local git repository
- github: Review and optionally post to GitHub PR
- memory: Show or clear persistent memory
"""

from __future__ import annotations

import json
from enum import Enum
from pathlib import Path
from typing import Annotated, Optional

import typer
from rich.console import Console
from rich.panel import Panel
from rich.progress import Progress, SpinnerColumn, TextColumn

from pr_review_bot import __version__
from pr_review_bot.config import BotConfig, ConfigError
from pr_review_bot.graph import create_review_graph, run_review
from pr_review_bot.memory_store import MemoryStore
from pr_review_bot.reporting import render_json, render_markdown
from pr_review_bot.schemas import GraphState

app = typer.Typer(
    name="pr-review-bot",
    help="Production-grade git PR review bot using LangGraph and Ollama",
    no_args_is_help=True,
    rich_markup_mode="rich",
)

console = Console()
err_console = Console(stderr=True)

# Module-level verbose flag, set by the main callback
_verbose = False


class OutputFormat(str, Enum):
    """Output format options."""

    md = "md"
    json = "json"


class PostMode(str, Enum):
    """GitHub posting mode."""

    none = "none"
    summary = "summary"
    review = "review"


class ReviewEvent(str, Enum):
    """GitHub review event type."""

    COMMENT = "COMMENT"
    REQUEST_CHANGES = "REQUEST_CHANGES"
    APPROVE = "APPROVE"


def version_callback(value: bool) -> None:
    """Print version and exit."""
    if value:
        console.print(f"pr-review-bot version {__version__}")
        raise typer.Exit()


@app.callback()
def main(
    version: Annotated[
        Optional[bool],
        typer.Option(
            "--version",
            "-v",
            help="Show version and exit.",
            callback=version_callback,
            is_eager=True,
        ),
    ] = None,
    verbose: Annotated[
        bool,
        typer.Option(
            "--verbose",
            help="Show full tracebacks on errors.",
        ),
    ] = False,
) -> None:
    """PR Review Bot - AI-powered code review using local LLMs."""
    global _verbose
    _verbose = verbose


@app.command()
def review(
    repo: Annotated[
        Path,
        typer.Option(
            "--repo",
            "-r",
            help="Path to the git repository",
            exists=True,
            file_okay=False,
            dir_okay=True,
            resolve_path=True,
        ),
    ],
    base: Annotated[
        str,
        typer.Option(
            "--base",
            "-b",
            help="Base branch/ref for comparison",
        ),
    ],
    head: Annotated[
        str,
        typer.Option(
            "--head",
            "-h",
            help="Head branch/ref for comparison",
        ),
    ] = "HEAD",
    format: Annotated[
        OutputFormat,
        typer.Option(
            "--format",
            "-f",
            help="Output format",
        ),
    ] = OutputFormat.md,
    out: Annotated[
        Optional[Path],
        typer.Option(
            "--out",
            "-o",
            help="Output file path (stdout if not specified)",
        ),
    ] = None,
    config: Annotated[
        Optional[Path],
        typer.Option(
            "--config",
            "-c",
            help="Path to config file",
            exists=True,
            file_okay=True,
            dir_okay=False,
        ),
    ] = None,
) -> None:
    """Review changes between base and head branches in a local repository.

    Examples:
        pr-review-bot review --repo . --base main --head feature-branch
        pr-review-bot review --repo /path/to/repo --base main --head HEAD --format json
    """
    try:
        # Load configuration
        bot_config = BotConfig.load(config_path=config)

        with Progress(
            SpinnerColumn(),
            TextColumn("[progress.description]{task.description}"),
            console=console,
            transient=True,
        ) as progress:
            task = progress.add_task("Initializing review...", total=None)

            # Create and run the review graph
            graph = create_review_graph(bot_config)

            initial_state = GraphState(
                config=bot_config,
                repo_path=repo,
                base_ref=base,
                head_ref=head,
            )

            progress.update(task, description="Running review analysis...")
            final_state = run_review(
                graph,
                initial_state,
                progress_callback=lambda message: progress.update(
                    task, description=message
                ),
            )

        # Generate output
        if final_state.report is None:
            err_console.print("[red]Error:[/red] Review failed to generate report")
            raise typer.Exit(1)

        if format == OutputFormat.md:
            output = render_markdown(final_state.report)
        else:
            output = render_json(final_state.report)

        # Write output
        if out:
            out.write_text(output, encoding="utf-8")
            console.print(f"[green]✓[/green] Review written to {out}")
        else:
            console.print(output)

        # Summary stats
        if final_state.report.findings:
            severity_counts = {}
            for finding in final_state.report.findings:
                sev = finding.severity.value
                severity_counts[sev] = severity_counts.get(sev, 0) + 1

            stats_parts = [
                f"{count} {sev}" for sev, count in sorted(severity_counts.items())
            ]
            console.print(
                Panel(
                    f"Found {len(final_state.report.findings)} issues: {', '.join(stats_parts)}",
                    title="Review Complete",
                    border_style="green",
                )
            )

    except ConfigError as e:
        err_console.print(f"[red]Configuration error:[/red] {e}")
        raise typer.Exit(1)
    except Exception as e:
        err_console.print(f"[red]Error:[/red] {e}")
        if _verbose:
            import traceback

            err_console.print(traceback.format_exc())
        raise typer.Exit(1)


@app.command()
def github(
    repo: Annotated[
        Path,
        typer.Option(
            "--repo",
            "-r",
            help="Path to the git repository",
            exists=True,
            file_okay=False,
            dir_okay=True,
            resolve_path=True,
        ),
    ],
    pr: Annotated[
        int,
        typer.Option(
            "--pr",
            "-p",
            help="Pull request number",
        ),
    ],
    post: Annotated[
        PostMode,
        typer.Option(
            "--post",
            help="What to post to GitHub",
        ),
    ] = PostMode.none,
    dry_run: Annotated[
        bool,
        typer.Option(
            "--dry-run",
            help="Show what would be posted without actually posting",
        ),
    ] = False,
    review_event: Annotated[
        ReviewEvent,
        typer.Option(
            "--review-event",
            help="Review event type (only for --post review)",
        ),
    ] = ReviewEvent.COMMENT,
    config: Annotated[
        Optional[Path],
        typer.Option(
            "--config",
            "-c",
            help="Path to config file",
            exists=True,
            file_okay=True,
            dir_okay=False,
        ),
    ] = None,
) -> None:
    """Review a GitHub Pull Request and optionally post comments.

    Requires GITHUB_TOKEN environment variable to be set.

    Examples:
        pr-review-bot github --repo . --pr 123 --post none
        pr-review-bot github --repo . --pr 123 --post summary
        pr-review-bot github --repo . --pr 123 --post review --review-event REQUEST_CHANGES
    """
    import os

    from pr_review_bot.github_api import GitHubClient, GitHubError

    try:
        # Check for GitHub token
        github_token = os.environ.get("GITHUB_TOKEN")
        if not github_token and post != PostMode.none:
            err_console.print(
                "[red]Error:[/red] GITHUB_TOKEN environment variable is required for posting"
            )
            raise typer.Exit(1)

        # Load configuration
        bot_config = BotConfig.load(config_path=config)

        with Progress(
            SpinnerColumn(),
            TextColumn("[progress.description]{task.description}"),
            console=console,
            transient=True,
        ) as progress:
            task = progress.add_task("Fetching PR information...", total=None)

            # Initialize GitHub client
            gh_client = GitHubClient(
                token=github_token or "",
                api_url=bot_config.github.api_url,
            )

            # Get PR info to determine base/head
            pr_info = gh_client.get_pr_info(repo, pr)
            base_ref = pr_info["base"]["sha"]
            head_ref = pr_info["head"]["sha"]

            progress.update(task, description="Running review analysis...")

            # Create and run the review graph
            graph = create_review_graph(bot_config)

            initial_state = GraphState(
                config=bot_config,
                repo_path=repo,
                base_ref=base_ref,
                head_ref=head_ref,
                github_pr_number=pr,
                github_pr_info=pr_info,
            )

            final_state = run_review(
                graph,
                initial_state,
                progress_callback=lambda message: progress.update(
                    task, description=message
                ),
            )

        if final_state.report is None:
            err_console.print("[red]Error:[/red] Review failed to generate report")
            raise typer.Exit(1)

        # Handle posting
        if post == PostMode.none or dry_run:
            # Just print the review
            output = render_markdown(final_state.report)
            console.print(output)

            if dry_run and post != PostMode.none:
                console.print(
                    Panel(
                        f"[yellow]Dry run:[/yellow] Would post {post.value} to PR #{pr}",
                        border_style="yellow",
                    )
                )
        elif post == PostMode.summary:
            progress.update(task, description="Posting summary comment...")
            summary = render_markdown(final_state.report, summary_only=True)
            gh_client.post_comment(repo, pr, summary)
            console.print(f"[green]✓[/green] Posted summary comment to PR #{pr}")

        elif post == PostMode.review:
            from pr_review_bot.diff_position import map_comments_to_positions

            progress.update(task, description="Posting review...")

            # Map inline comments to positions
            positioned_comments, unmapped = map_comments_to_positions(
                final_state.inline_comments,
                final_state.diff,
                pr_info,
            )

            # Create review body
            review_body = render_markdown(final_state.report, summary_only=True)
            if unmapped:
                review_body += "\n\n### Additional Comments\n\n"
                for comment in unmapped:
                    review_body += (
                        f"- **{comment.file_path}:{comment.line}** - {comment.body}\n"
                    )

            # Post review
            gh_client.create_review(
                repo=repo,
                pr_number=pr,
                body=review_body,
                event=review_event.value,
                comments=positioned_comments,
            )
            console.print(f"[green]✓[/green] Posted review to PR #{pr}")

        # Summary stats
        if final_state.report.findings:
            severity_counts = {}
            for finding in final_state.report.findings:
                sev = finding.severity.value
                severity_counts[sev] = severity_counts.get(sev, 0) + 1

            stats_parts = [
                f"{count} {sev}" for sev, count in sorted(severity_counts.items())
            ]
            console.print(
                Panel(
                    f"Found {len(final_state.report.findings)} issues: {', '.join(stats_parts)}",
                    title="Review Complete",
                    border_style="green",
                )
            )

    except GitHubError as e:
        err_console.print(f"[red]GitHub API error:[/red] {e}")
        raise typer.Exit(1)
    except ConfigError as e:
        err_console.print(f"[red]Configuration error:[/red] {e}")
        raise typer.Exit(1)
    except Exception as e:
        err_console.print(f"[red]Error:[/red] {e}")
        if _verbose:
            import traceback

            err_console.print(traceback.format_exc())
        raise typer.Exit(1)


@app.command()
def memory(
    action: Annotated[
        str,
        typer.Argument(help="Action: 'show' or 'clear'"),
    ],
    repo: Annotated[
        Optional[Path],
        typer.Option(
            "--repo",
            "-r",
            help="Repository path (uses current directory if not specified)",
            exists=True,
            file_okay=False,
            dir_okay=True,
            resolve_path=True,
        ),
    ] = None,
) -> None:
    """Manage persistent memory stored in .pr-review-bot/ directory.

    Examples:
        pr-review-bot memory show
        pr-review-bot memory clear --repo /path/to/repo
    """
    if action not in ("show", "clear"):
        err_console.print(
            f"[red]Error:[/red] Unknown action '{action}'. Use 'show' or 'clear'."
        )
        raise typer.Exit(1)

    repo_path = repo or Path.cwd()
    store = MemoryStore(repo_path)

    if action == "show":
        memories = store.get_all()
        if not memories:
            console.print("[dim]No persistent memory stored.[/dim]")
            return

        console.print(Panel("Stored Memory", border_style="blue"))
        for mem in memories:
            console.print(f"\n[bold]{mem['key']}[/bold] ({mem['created_at']})")
            console.print(f"  {mem['summary'][:200]}...")

    elif action == "clear":
        if typer.confirm("Are you sure you want to clear all stored memory?"):
            store.clear()
            console.print("[green]✓[/green] Memory cleared")
        else:
            console.print("[yellow]Cancelled[/yellow]")


if __name__ == "__main__":
    app()
