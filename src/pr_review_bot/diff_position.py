"""Diff position mapping for GitHub PR reviews.

Maps file paths and line numbers to GitHub "position" values
required for posting inline review comments.

GitHub uses a position-based system where position is the line
number in the diff hunk (1-indexed from the @@ line).
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

from pr_review_bot.schemas import DiffResult, FileDiff, InlineComment


@dataclass
class PositionedComment:
    """An inline comment with GitHub position information."""

    path: str
    body: str
    position: int | None
    line: int | None
    side: str  # LEFT or RIGHT
    diff_hunk: str | None = None

    def to_github_comment(self) -> dict[str, Any]:
        """Convert to GitHub API comment format."""
        comment: dict[str, Any] = {
            "path": self.path,
            "body": self.body,
        }

        if self.position is not None:
            comment["position"] = self.position
        elif self.line is not None:
            comment["line"] = self.line
            comment["side"] = self.side

        return comment


@dataclass
class DiffLine:
    """A single line in a diff with position information."""

    content: str
    old_line: int | None  # Line number in old file (None for additions)
    new_line: int | None  # Line number in new file (None for deletions)
    position: int  # Position in diff (1-indexed from @@ line)
    line_type: str  # "context", "addition", "deletion"


def map_comments_to_positions(
    comments: list[InlineComment],
    diff: DiffResult | None,
    pr_info: dict[str, Any] | None = None,
) -> tuple[list[PositionedComment], list[InlineComment]]:
    """Map inline comments to GitHub diff positions.

    Args:
        comments: List of InlineComment objects
        diff: DiffResult from git tools
        pr_info: Optional PR info from GitHub API (contains files with patches)

    Returns:
        Tuple of (positioned_comments, unmapped_comments)
        positioned_comments: Comments with position info
        unmapped_comments: Comments that couldn't be mapped
    """
    positioned: list[PositionedComment] = []
    unmapped: list[InlineComment] = []

    if diff is None:
        return [], comments

    # Build position map from diff
    position_map = _build_position_map(diff)

    # Also try to use GitHub's file patches if available
    gh_position_map: dict[str, dict[int, int]] = {}
    if pr_info and "files" in pr_info:
        # pr_info might have files from get_pr_files call
        pass  # GitHub file patches would be processed here if needed

    for comment in comments:
        file_path = comment.file_path
        target_line = comment.line
        side = comment.side

        # Try to find position in our diff
        if file_path in position_map:
            file_positions = position_map[file_path]

            # Look for the exact line
            position = None

            # For RIGHT side (new file), look in new_line mappings
            if side == "RIGHT":
                for diff_line in file_positions:
                    if diff_line.new_line == target_line:
                        position = diff_line.position
                        break
            else:  # LEFT side (old file)
                for diff_line in file_positions:
                    if diff_line.old_line == target_line:
                        position = diff_line.position
                        break

            # If exact match not found, try to find closest line in hunk
            if position is None:
                position = _find_closest_position(file_positions, target_line, side)

            if position is not None:
                positioned.append(
                    PositionedComment(
                        path=file_path,
                        body=comment.body,
                        position=position,
                        line=target_line,
                        side=side,
                    )
                )
            else:
                # Could not map - will be included in summary
                unmapped.append(comment)
        else:
            # File not in diff
            unmapped.append(comment)

    return positioned, unmapped


def _build_position_map(diff: DiffResult) -> dict[str, list[DiffLine]]:
    """Build a map of file paths to diff lines with positions.

    Args:
        diff: DiffResult object

    Returns:
        Dict mapping file path to list of DiffLine objects
    """
    position_map: dict[str, list[DiffLine]] = {}

    for file_diff in diff.files:
        lines = _parse_file_diff(file_diff)
        if lines:
            position_map[file_diff.path] = lines

    return position_map


def _parse_file_diff(file_diff: FileDiff) -> list[DiffLine]:
    """Parse a file diff into DiffLine objects.

    Args:
        file_diff: FileDiff object

    Returns:
        List of DiffLine objects
    """
    result: list[DiffLine] = []
    position = 0  # Position starts at 1 after the @@ line

    for hunk in file_diff.hunks:
        position += 1  # The @@ line itself is position 1 for this hunk

        old_line = hunk.old_start
        new_line = hunk.new_start

        for line in hunk.lines:
            position += 1

            if line.startswith("+") and not line.startswith("+++"):
                # Addition - only has new line number
                result.append(
                    DiffLine(
                        content=line,
                        old_line=None,
                        new_line=new_line,
                        position=position,
                        line_type="addition",
                    )
                )
                new_line += 1

            elif line.startswith("-") and not line.startswith("---"):
                # Deletion - only has old line number
                result.append(
                    DiffLine(
                        content=line,
                        old_line=old_line,
                        new_line=None,
                        position=position,
                        line_type="deletion",
                    )
                )
                old_line += 1

            elif line.startswith(" ") or line == "":
                # Context line - has both line numbers
                result.append(
                    DiffLine(
                        content=line,
                        old_line=old_line,
                        new_line=new_line,
                        position=position,
                        line_type="context",
                    )
                )
                old_line += 1
                new_line += 1

            # Handle the case where line doesn't have a prefix (rare)
            elif not line.startswith("\\"):  # "\ No newline at end of file"
                result.append(
                    DiffLine(
                        content=line,
                        old_line=old_line,
                        new_line=new_line,
                        position=position,
                        line_type="context",
                    )
                )
                old_line += 1
                new_line += 1

    return result


def _find_closest_position(
    diff_lines: list[DiffLine],
    target_line: int,
    side: str,
) -> int | None:
    """Find the closest position to a target line.

    If exact line is not in diff, find the closest line that is.
    This handles cases where the comment targets a line not directly
    in the diff but within a hunk's range.

    Args:
        diff_lines: List of DiffLine objects for a file
        target_line: Target line number
        side: "LEFT" or "RIGHT"

    Returns:
        Best position or None if not in any hunk
    """
    best_position: int | None = None
    best_distance = float("inf")

    for diff_line in diff_lines:
        if side == "RIGHT":
            if diff_line.new_line is not None:
                distance = abs(diff_line.new_line - target_line)
                if distance < best_distance:
                    best_distance = distance
                    best_position = diff_line.position
        else:  # LEFT
            if diff_line.old_line is not None:
                distance = abs(diff_line.old_line - target_line)
                if distance < best_distance:
                    best_distance = distance
                    best_position = diff_line.position

    # Only return if within reasonable distance (10 lines)
    if best_distance <= 10:
        return best_position

    return None


def parse_github_diff_hunk(patch: str) -> list[DiffLine]:
    """Parse a GitHub-style patch string into DiffLine objects.

    This is useful when working with the GitHub API's file patches
    which come in a slightly different format.

    Args:
        patch: GitHub patch string for a file

    Returns:
        List of DiffLine objects
    """
    result: list[DiffLine] = []
    position = 0

    # Pattern to match hunk headers: @@ -old_start,old_count +new_start,new_count @@
    hunk_pattern = re.compile(r"@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@")

    lines = patch.split("\n")
    old_line = 0
    new_line = 0

    for line in lines:
        position += 1

        # Check for hunk header
        match = hunk_pattern.match(line)
        if match:
            old_line = int(match.group(1))
            new_line = int(match.group(3))
            continue

        if line.startswith("+"):
            result.append(
                DiffLine(
                    content=line,
                    old_line=None,
                    new_line=new_line,
                    position=position,
                    line_type="addition",
                )
            )
            new_line += 1

        elif line.startswith("-"):
            result.append(
                DiffLine(
                    content=line,
                    old_line=old_line,
                    new_line=None,
                    position=position,
                    line_type="deletion",
                )
            )
            old_line += 1

        elif line.startswith(" ") or (line and not line.startswith("\\")):
            result.append(
                DiffLine(
                    content=line,
                    old_line=old_line,
                    new_line=new_line,
                    position=position,
                    line_type="context",
                )
            )
            old_line += 1
            new_line += 1

    return result


def calculate_position_from_patch(
    patch: str,
    target_line: int,
    side: str = "RIGHT",
) -> int | None:
    """Calculate GitHub position from a patch string.

    Convenience function for mapping a line number to a position
    in a GitHub file patch.

    Args:
        patch: GitHub patch string
        target_line: Target line number
        side: "LEFT" for old file, "RIGHT" for new file

    Returns:
        Position in the patch or None if not found
    """
    diff_lines = parse_github_diff_hunk(patch)

    for diff_line in diff_lines:
        if side == "RIGHT" and diff_line.new_line == target_line:
            return diff_line.position
        elif side == "LEFT" and diff_line.old_line == target_line:
            return diff_line.position

    # Try to find closest
    return _find_closest_position(diff_lines, target_line, side)
