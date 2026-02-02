"""Tests for diff_position module."""

from __future__ import annotations

import pytest

from pr_review_bot.diff_position import (
    DiffLine,
    PositionedComment,
    _build_position_map,
    _find_closest_position,
    _parse_file_diff,
    calculate_position_from_patch,
    map_comments_to_positions,
    parse_github_diff_hunk,
)
from pr_review_bot.schemas import (
    DiffHunk,
    DiffResult,
    FileDiff,
    FindingSeverity,
    InlineComment,
)


class TestDiffLine:
    """Tests for DiffLine dataclass."""

    def test_diff_line_creation(self):
        line = DiffLine(
            content="+new line",
            old_line=None,
            new_line=10,
            position=5,
            line_type="addition",
        )

        assert line.content == "+new line"
        assert line.old_line is None
        assert line.new_line == 10
        assert line.position == 5
        assert line.line_type == "addition"


class TestPositionedComment:
    """Tests for PositionedComment dataclass."""

    def test_to_github_comment_with_position(self):
        comment = PositionedComment(
            path="test.py",
            body="Test comment",
            position=10,
            line=5,
            side="RIGHT",
        )

        result = comment.to_github_comment()

        assert result["path"] == "test.py"
        assert result["body"] == "Test comment"
        assert result["position"] == 10
        assert "line" not in result  # position takes precedence

    def test_to_github_comment_with_line(self):
        comment = PositionedComment(
            path="test.py",
            body="Test comment",
            position=None,
            line=5,
            side="RIGHT",
        )

        result = comment.to_github_comment()

        assert result["path"] == "test.py"
        assert result["body"] == "Test comment"
        assert result["line"] == 5
        assert result["side"] == "RIGHT"


class TestParseFileDiff:
    """Tests for _parse_file_diff function."""

    def test_parse_simple_addition(self):
        file_diff = FileDiff(
            path="test.py",
            status="M",
            hunks=[
                DiffHunk(
                    old_start=1,
                    old_count=3,
                    new_start=1,
                    new_count=4,
                    header="@@ -1,3 +1,4 @@",
                    lines=[
                        " import os",
                        "+import sys",
                        " ",
                        " def main():",
                    ],
                )
            ],
        )

        result = _parse_file_diff(file_diff)

        # Position 1 is the @@ line, then content lines follow
        assert len(result) == 4

        # First line is context (import os)
        assert result[0].line_type == "context"
        assert result[0].old_line == 1
        assert result[0].new_line == 1

        # Second line is addition (import sys)
        assert result[1].line_type == "addition"
        assert result[1].old_line is None
        assert result[1].new_line == 2

    def test_parse_deletion(self):
        file_diff = FileDiff(
            path="test.py",
            status="M",
            hunks=[
                DiffHunk(
                    old_start=1,
                    old_count=3,
                    new_start=1,
                    new_count=2,
                    header="@@ -1,3 +1,2 @@",
                    lines=[
                        " line1",
                        "-removed",
                        " line2",
                    ],
                )
            ],
        )

        result = _parse_file_diff(file_diff)

        # Find the deletion line
        deletion = [l for l in result if l.line_type == "deletion"][0]
        assert deletion.old_line == 2
        assert deletion.new_line is None

    def test_parse_multiple_hunks(self):
        file_diff = FileDiff(
            path="test.py",
            status="M",
            hunks=[
                DiffHunk(
                    old_start=1,
                    old_count=2,
                    new_start=1,
                    new_count=3,
                    header="@@ -1,2 +1,3 @@",
                    lines=[" line1", "+added", " line2"],
                ),
                DiffHunk(
                    old_start=10,
                    old_count=2,
                    new_start=11,
                    new_count=3,
                    header="@@ -10,2 +11,3 @@",
                    lines=[" line10", "+added2", " line11"],
                ),
            ],
        )

        result = _parse_file_diff(file_diff)

        # Should have lines from both hunks
        additions = [l for l in result if l.line_type == "addition"]
        assert len(additions) == 2


class TestParseGitHubDiffHunk:
    """Tests for parse_github_diff_hunk function."""

    def test_parse_github_patch(self):
        patch = """@@ -1,3 +1,4 @@
 import os
+import sys
 
 def main():"""

        result = parse_github_diff_hunk(patch)

        assert len(result) >= 4

        # Find addition
        additions = [l for l in result if l.line_type == "addition"]
        assert len(additions) == 1
        assert additions[0].new_line == 2

    def test_parse_github_patch_with_deletions(self):
        patch = """@@ -1,4 +1,3 @@
 import os
-import sys
 
 def main():"""

        result = parse_github_diff_hunk(patch)

        deletions = [l for l in result if l.line_type == "deletion"]
        assert len(deletions) == 1
        assert deletions[0].old_line == 2


class TestCalculatePositionFromPatch:
    """Tests for calculate_position_from_patch function."""

    def test_calculate_position_addition(self):
        patch = """@@ -1,3 +1,4 @@
 import os
+import sys
 
 def main():"""

        # Line 2 in new file is the addition
        position = calculate_position_from_patch(patch, 2, "RIGHT")

        assert position is not None
        assert position == 3  # Position after @@ and first context line

    def test_calculate_position_deletion(self):
        patch = """@@ -1,4 +1,3 @@
 import os
-import sys
 
 def main():"""

        # Line 2 in old file is the deletion
        position = calculate_position_from_patch(patch, 2, "LEFT")

        assert position is not None

    def test_calculate_position_not_found(self):
        patch = """@@ -1,3 +1,4 @@
 import os
+import sys
 
 def main():"""

        # Line 100 doesn't exist in the patch
        position = calculate_position_from_patch(patch, 100, "RIGHT")

        assert position is None


class TestFindClosestPosition:
    """Tests for _find_closest_position function."""

    def test_find_exact_match(self):
        diff_lines = [
            DiffLine("+add", None, 1, 2, "addition"),
            DiffLine("+add2", None, 2, 3, "addition"),
            DiffLine("+add3", None, 3, 4, "addition"),
        ]

        position = _find_closest_position(diff_lines, 2, "RIGHT")

        assert position == 3

    def test_find_closest_when_no_exact_match(self):
        diff_lines = [
            DiffLine("+add", None, 1, 2, "addition"),
            DiffLine("+add2", None, 5, 3, "addition"),
            DiffLine("+add3", None, 10, 4, "addition"),
        ]

        # Target line 3 is closest to line 5 (distance 2)
        position = _find_closest_position(diff_lines, 3, "RIGHT")

        assert position == 3  # Position of the line 5 entry

    def test_find_closest_returns_none_when_too_far(self):
        diff_lines = [
            DiffLine("+add", None, 1, 2, "addition"),
        ]

        # Line 100 is too far from line 1
        position = _find_closest_position(diff_lines, 100, "RIGHT")

        assert position is None


class TestMapCommentsToPositions:
    """Tests for map_comments_to_positions function."""

    def test_map_comments_success(self):
        comments = [
            InlineComment(
                file_path="test.py",
                line=2,
                body="Test comment",
                severity=FindingSeverity.minor,
            )
        ]

        diff = DiffResult(
            base_ref="main",
            head_ref="feature",
            merge_base="abc123",
            files=[
                FileDiff(
                    path="test.py",
                    status="M",
                    hunks=[
                        DiffHunk(
                            old_start=1,
                            old_count=3,
                            new_start=1,
                            new_count=4,
                            header="@@ -1,3 +1,4 @@",
                            lines=[" line1", "+added", " line2", " line3"],
                        )
                    ],
                )
            ],
        )

        positioned, unmapped = map_comments_to_positions(comments, diff)

        assert len(positioned) == 1
        assert len(unmapped) == 0
        assert positioned[0].path == "test.py"
        assert positioned[0].position is not None

    def test_map_comments_file_not_in_diff(self):
        comments = [
            InlineComment(
                file_path="other.py",
                line=10,
                body="Test comment",
                severity=FindingSeverity.minor,
            )
        ]

        diff = DiffResult(
            base_ref="main",
            head_ref="feature",
            merge_base="abc123",
            files=[FileDiff(path="test.py", status="M", hunks=[])],
        )

        positioned, unmapped = map_comments_to_positions(comments, diff)

        assert len(positioned) == 0
        assert len(unmapped) == 1

    def test_map_comments_no_diff(self):
        comments = [
            InlineComment(
                file_path="test.py",
                line=10,
                body="Test comment",
                severity=FindingSeverity.minor,
            )
        ]

        positioned, unmapped = map_comments_to_positions(comments, None)

        assert len(positioned) == 0
        assert len(unmapped) == 1

    def test_map_comments_line_not_in_hunk(self):
        comments = [
            InlineComment(
                file_path="test.py",
                line=100,  # Not in the hunk
                body="Test comment",
                severity=FindingSeverity.minor,
            )
        ]

        diff = DiffResult(
            base_ref="main",
            head_ref="feature",
            merge_base="abc123",
            files=[
                FileDiff(
                    path="test.py",
                    status="M",
                    hunks=[
                        DiffHunk(
                            old_start=1,
                            old_count=3,
                            new_start=1,
                            new_count=4,
                            header="@@ -1,3 +1,4 @@",
                            lines=[" line1", "+added", " line2", " line3"],
                        )
                    ],
                )
            ],
        )

        positioned, unmapped = map_comments_to_positions(comments, diff)

        # Should be unmapped since line 100 is far from the hunk
        assert len(unmapped) == 1


class TestBuildPositionMap:
    """Tests for _build_position_map function."""

    def test_build_position_map_single_file(self):
        diff = DiffResult(
            base_ref="main",
            head_ref="feature",
            merge_base="abc123",
            files=[
                FileDiff(
                    path="test.py",
                    status="M",
                    hunks=[
                        DiffHunk(
                            old_start=1,
                            old_count=3,
                            new_start=1,
                            new_count=4,
                            header="@@ -1,3 +1,4 @@",
                            lines=[" line1", "+added", " line2", " line3"],
                        )
                    ],
                )
            ],
        )

        result = _build_position_map(diff)

        assert "test.py" in result
        assert len(result["test.py"]) == 4

    def test_build_position_map_multiple_files(self):
        diff = DiffResult(
            base_ref="main",
            head_ref="feature",
            merge_base="abc123",
            files=[
                FileDiff(
                    path="file1.py",
                    status="M",
                    hunks=[
                        DiffHunk(
                            old_start=1,
                            old_count=1,
                            new_start=1,
                            new_count=2,
                            header="@@ -1,1 +1,2 @@",
                            lines=[" line1", "+added"],
                        )
                    ],
                ),
                FileDiff(
                    path="file2.py",
                    status="A",
                    hunks=[
                        DiffHunk(
                            old_start=0,
                            old_count=0,
                            new_start=1,
                            new_count=2,
                            header="@@ -0,0 +1,2 @@",
                            lines=["+new1", "+new2"],
                        )
                    ],
                ),
            ],
        )

        result = _build_position_map(diff)

        assert "file1.py" in result
        assert "file2.py" in result
