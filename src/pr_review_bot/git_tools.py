"""Git operations using subprocess.

Provides functions for:
- Computing merge-base between refs
- Getting changed files (name-status)
- Getting unified diff for each file
- Getting commit list between refs

All operations use subprocess to call git directly.
Windows compatible by using shell=False and proper path handling.
"""

from __future__ import annotations

import re
import subprocess
from pathlib import Path
from typing import Any

from pr_review_bot.schemas import DiffHunk, DiffResult, FileDiff


class GitError(Exception):
    """Error during git operation."""

    def __init__(
        self, message: str, command: str | None = None, returncode: int | None = None
    ):
        super().__init__(message)
        self.command = command
        self.returncode = returncode


def _run_git(
    args: list[str],
    repo_path: Path,
    check: bool = True,
    capture_output: bool = True,
) -> subprocess.CompletedProcess[str]:
    """Run a git command in the specified repository.

    Args:
        args: Git command arguments (without 'git' prefix)
        repo_path: Path to the repository
        check: Raise GitError on non-zero exit
        capture_output: Capture stdout/stderr

    Returns:
        CompletedProcess result

    Raises:
        GitError: If command fails and check=True
    """
    cmd = ["git", "-C", str(repo_path)] + args

    try:
        result = subprocess.run(
            cmd,
            capture_output=capture_output,
            text=True,
            shell=False,  # Never use shell for security
            timeout=60,  # Reasonable timeout
        )

        if check and result.returncode != 0:
            raise GitError(
                f"Git command failed: {result.stderr.strip()}",
                command=" ".join(cmd),
                returncode=result.returncode,
            )

        return result

    except subprocess.TimeoutExpired as e:
        raise GitError(
            f"Git command timed out: {' '.join(cmd)}", command=" ".join(cmd)
        ) from e
    except FileNotFoundError as e:
        raise GitError("Git is not installed or not in PATH") from e


def get_merge_base(repo_path: Path, base_ref: str, head_ref: str) -> str:
    """Get the merge-base commit between two refs.

    This is the common ancestor used for 3-dot diff.

    Args:
        repo_path: Path to the repository
        base_ref: Base branch/ref
        head_ref: Head branch/ref

    Returns:
        Merge-base commit SHA
    """
    result = _run_git(["merge-base", base_ref, head_ref], repo_path)
    return result.stdout.strip()


def get_changed_files(
    repo_path: Path,
    base_ref: str,
    head_ref: str,
    merge_base: str | None = None,
) -> list[tuple[str, str, str | None]]:
    """Get list of changed files between refs.

    Args:
        repo_path: Path to the repository
        base_ref: Base branch/ref
        head_ref: Head branch/ref
        merge_base: Pre-computed merge-base (optional)

    Returns:
        List of (status, path, old_path) tuples.
        Status is one of: A (added), M (modified), D (deleted), R (renamed), C (copied)
        old_path is only set for renames/copies.
    """
    if merge_base is None:
        merge_base = get_merge_base(repo_path, base_ref, head_ref)

    # Use --name-status with -M for rename detection
    result = _run_git(
        ["diff", "--name-status", "-M", f"{merge_base}...{head_ref}"],
        repo_path,
    )

    files: list[tuple[str, str, str | None]] = []
    for line in result.stdout.strip().split("\n"):
        if not line:
            continue

        parts = line.split("\t")
        status = parts[0]

        # Handle renames (R100, R095, etc.) and copies
        if status.startswith("R") or status.startswith("C"):
            status_char = status[0]
            old_path = parts[1] if len(parts) > 1 else None
            new_path = parts[2] if len(parts) > 2 else parts[1]
            files.append((status_char, new_path, old_path))
        else:
            # Normal status (A, M, D, T, U, X)
            path = parts[1] if len(parts) > 1 else ""
            files.append((status[0], path, None))

    return files


def get_unified_diff(
    repo_path: Path,
    base_ref: str,
    head_ref: str,
    file_path: str | None = None,
    context_lines: int = 3,
    merge_base: str | None = None,
) -> str:
    """Get unified diff between refs.

    Args:
        repo_path: Path to the repository
        base_ref: Base branch/ref
        head_ref: Head branch/ref
        file_path: Optional specific file to diff
        context_lines: Number of context lines around changes
        merge_base: Pre-computed merge-base (optional)

    Returns:
        Unified diff string
    """
    if merge_base is None:
        merge_base = get_merge_base(repo_path, base_ref, head_ref)

    args = [
        "diff",
        f"-U{context_lines}",
        "--no-color",
        "-M",  # Detect renames
        f"{merge_base}...{head_ref}",
    ]

    if file_path:
        args.extend(["--", file_path])

    result = _run_git(args, repo_path)
    return result.stdout


def parse_unified_diff(diff_text: str) -> list[FileDiff]:
    """Parse unified diff text into structured FileDiff objects.

    Args:
        diff_text: Raw unified diff output from git

    Returns:
        List of FileDiff objects
    """
    files: list[FileDiff] = []
    current_file: FileDiff | None = None
    current_hunk: DiffHunk | None = None

    # Regex patterns
    file_header_pattern = re.compile(r"^diff --git a/(.*) b/(.*)$")
    old_file_pattern = re.compile(r"^--- a/(.*)$|^--- /dev/null$")
    new_file_pattern = re.compile(r"^\+\+\+ b/(.*)$|^\+\+\+ /dev/null$")
    hunk_header_pattern = re.compile(
        r"^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@(.*)$"
    )
    binary_pattern = re.compile(r"^Binary files .* differ$")

    lines = diff_text.split("\n")
    i = 0

    while i < len(lines):
        line = lines[i]

        # New file diff
        match = file_header_pattern.match(line)
        if match:
            # Save previous file if exists
            if current_file:
                if current_hunk:
                    current_file.hunks.append(current_hunk)
                files.append(current_file)

            old_path, new_path = match.groups()
            current_file = FileDiff(
                path=new_path,
                old_path=old_path if old_path != new_path else None,
                status="M",  # Will be updated based on --- and +++ lines
            )
            current_hunk = None
            i += 1
            continue

        # Old file line (--- a/file or --- /dev/null)
        match = old_file_pattern.match(line)
        if match and current_file:
            if line == "--- /dev/null":
                current_file.status = "A"  # Added
            i += 1
            continue

        # New file line (+++ b/file or +++ /dev/null)
        match = new_file_pattern.match(line)
        if match and current_file:
            if line == "+++ /dev/null":
                current_file.status = "D"  # Deleted
            i += 1
            continue

        # Binary file
        if binary_pattern.match(line) and current_file:
            current_file.is_binary = True
            i += 1
            continue

        # Hunk header
        match = hunk_header_pattern.match(line)
        if match and current_file:
            # Save previous hunk
            if current_hunk:
                current_file.hunks.append(current_hunk)

            old_start = int(match.group(1))
            old_count = int(match.group(2)) if match.group(2) else 1
            new_start = int(match.group(3))
            new_count = int(match.group(4)) if match.group(4) else 1
            context = match.group(5).strip()

            current_hunk = DiffHunk(
                old_start=old_start,
                old_count=old_count,
                new_start=new_start,
                new_count=new_count,
                header=line,
                lines=[],
                context=context,
            )
            i += 1
            continue

        # Diff content lines
        if current_hunk and (
            line.startswith("+")
            or line.startswith("-")
            or line.startswith(" ")
            or line == ""
        ):
            current_hunk.lines.append(line)

            # Count additions and deletions
            if current_file:
                if line.startswith("+") and not line.startswith("+++"):
                    current_file.additions += 1
                elif line.startswith("-") and not line.startswith("---"):
                    current_file.deletions += 1

        i += 1

    # Save last file and hunk
    if current_file:
        if current_hunk:
            current_file.hunks.append(current_hunk)
        files.append(current_file)

    return files


def get_commits(
    repo_path: Path,
    base_ref: str,
    head_ref: str,
    max_commits: int = 100,
) -> list[dict[str, Any]]:
    """Get list of commits between refs.

    Args:
        repo_path: Path to the repository
        base_ref: Base branch/ref
        head_ref: Head branch/ref
        max_commits: Maximum number of commits to return

    Returns:
        List of commit dictionaries with sha, author, date, message
    """
    # Format: SHA|Author|Date|Subject
    format_str = "%H|%an|%aI|%s"

    result = _run_git(
        [
            "log",
            f"--max-count={max_commits}",
            f"--format={format_str}",
            f"{base_ref}..{head_ref}",
        ],
        repo_path,
    )

    commits: list[dict[str, Any]] = []
    for line in result.stdout.strip().split("\n"):
        if not line:
            continue

        parts = line.split("|", 3)
        if len(parts) >= 4:
            commits.append(
                {
                    "sha": parts[0],
                    "author": parts[1],
                    "date": parts[2],
                    "message": parts[3],
                }
            )

    return commits


def get_diff_result(
    repo_path: Path,
    base_ref: str,
    head_ref: str,
    context_lines: int = 3,
    include_commits: bool = True,
) -> DiffResult:
    """Get complete diff result between two refs.

    This is the main entry point for diff collection.

    Args:
        repo_path: Path to the repository
        base_ref: Base branch/ref
        head_ref: Head branch/ref
        context_lines: Number of context lines
        include_commits: Whether to include commit list

    Returns:
        DiffResult with all diff information
    """
    # Get merge base
    merge_base = get_merge_base(repo_path, base_ref, head_ref)

    # Get unified diff
    diff_text = get_unified_diff(
        repo_path,
        base_ref,
        head_ref,
        context_lines=context_lines,
        merge_base=merge_base,
    )

    # Parse diff
    files = parse_unified_diff(diff_text)

    # Detect languages for files
    for file_diff in files:
        file_diff.language = _detect_language(file_diff.path)

    # Calculate totals
    total_additions = sum(f.additions for f in files)
    total_deletions = sum(f.deletions for f in files)

    # Get commits if requested
    commits: list[dict[str, Any]] = []
    if include_commits:
        commits = get_commits(repo_path, base_ref, head_ref)

    return DiffResult(
        base_ref=base_ref,
        head_ref=head_ref,
        merge_base=merge_base,
        files=files,
        total_additions=total_additions,
        total_deletions=total_deletions,
        total_files=len(files),
        commits=commits,
    )


def _detect_language(file_path: str) -> str | None:
    """Detect programming language from file extension."""
    extension_map = {
        ".py": "python",
        ".pyi": "python",
        ".pyx": "python",
        ".js": "javascript",
        ".jsx": "javascript",
        ".ts": "typescript",
        ".tsx": "typescript",
        ".go": "go",
        ".rs": "rust",
        ".java": "java",
        ".kt": "kotlin",
        ".kts": "kotlin",
        ".scala": "scala",
        ".rb": "ruby",
        ".php": "php",
        ".c": "c",
        ".h": "c",
        ".cpp": "cpp",
        ".cc": "cpp",
        ".cxx": "cpp",
        ".hpp": "cpp",
        ".cs": "csharp",
        ".swift": "swift",
        ".m": "objective-c",
        ".mm": "objective-c",
        ".r": "r",
        ".R": "r",
        ".jl": "julia",
        ".lua": "lua",
        ".pl": "perl",
        ".pm": "perl",
        ".sh": "shell",
        ".bash": "shell",
        ".zsh": "shell",
        ".fish": "shell",
        ".ps1": "powershell",
        ".sql": "sql",
        ".html": "html",
        ".htm": "html",
        ".css": "css",
        ".scss": "scss",
        ".sass": "sass",
        ".less": "less",
        ".vue": "vue",
        ".svelte": "svelte",
        ".yaml": "yaml",
        ".yml": "yaml",
        ".json": "json",
        ".xml": "xml",
        ".md": "markdown",
        ".mdx": "markdown",
        ".rst": "restructuredtext",
        ".tf": "terraform",
        ".hcl": "hcl",
        ".dockerfile": "dockerfile",
        ".proto": "protobuf",
        ".graphql": "graphql",
        ".gql": "graphql",
    }

    path = Path(file_path)
    ext = path.suffix.lower()

    # Check extension
    if ext in extension_map:
        return extension_map[ext]

    # Check filename for special cases
    filename = path.name.lower()
    if filename == "dockerfile":
        return "dockerfile"
    if filename == "makefile":
        return "makefile"
    if filename in ("cmakelists.txt",):
        return "cmake"

    return None


def is_git_repo(path: Path) -> bool:
    """Check if a path is inside a git repository."""
    try:
        result = _run_git(["rev-parse", "--git-dir"], path, check=False)
        return result.returncode == 0
    except GitError:
        return False


def get_current_branch(repo_path: Path) -> str:
    """Get the current branch name."""
    result = _run_git(["rev-parse", "--abbrev-ref", "HEAD"], repo_path)
    return result.stdout.strip()


def resolve_ref(repo_path: Path, ref: str) -> str:
    """Resolve a ref to its full SHA."""
    result = _run_git(["rev-parse", ref], repo_path)
    return result.stdout.strip()


def get_remote_url(repo_path: Path, remote: str = "origin") -> str | None:
    """Get the URL for a remote."""
    try:
        result = _run_git(["remote", "get-url", remote], repo_path, check=False)
        if result.returncode == 0:
            return result.stdout.strip()
    except GitError:
        pass
    return None


def parse_github_remote(remote_url: str) -> tuple[str, str] | None:
    """Parse GitHub owner/repo from a remote URL.

    Supports:
    - https://github.com/owner/repo.git
    - git@github.com:owner/repo.git
    - https://github.com/owner/repo

    Returns:
        Tuple of (owner, repo) or None if not a GitHub URL
    """
    # HTTPS format
    https_match = re.match(
        r"https://github\.com/([^/]+)/([^/]+?)(?:\.git)?$",
        remote_url,
    )
    if https_match:
        return https_match.group(1), https_match.group(2)

    # SSH format
    ssh_match = re.match(
        r"git@github\.com:([^/]+)/([^/]+?)(?:\.git)?$",
        remote_url,
    )
    if ssh_match:
        return ssh_match.group(1), ssh_match.group(2)

    return None
