"""Tests for git_tools module."""

from __future__ import annotations

import subprocess
import tempfile
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from pr_review_bot.git_tools import (
    GitError,
    _detect_language,
    get_changed_files,
    get_commits,
    get_diff_result,
    get_merge_base,
    get_unified_diff,
    is_git_repo,
    parse_github_remote,
    parse_unified_diff,
)


class TestGitError:
    """Tests for GitError exception."""

    def test_git_error_message(self):
        error = GitError("Test error")
        assert str(error) == "Test error"

    def test_git_error_with_command(self):
        error = GitError("Test error", command="git status", returncode=1)
        assert error.command == "git status"
        assert error.returncode == 1


class TestParseGitHubRemote:
    """Tests for parse_github_remote function."""

    def test_https_url(self):
        result = parse_github_remote("https://github.com/owner/repo.git")
        assert result == ("owner", "repo")

    def test_https_url_no_git_suffix(self):
        result = parse_github_remote("https://github.com/owner/repo")
        assert result == ("owner", "repo")

    def test_ssh_url(self):
        result = parse_github_remote("git@github.com:owner/repo.git")
        assert result == ("owner", "repo")

    def test_ssh_url_no_git_suffix(self):
        result = parse_github_remote("git@github.com:owner/repo")
        assert result == ("owner", "repo")

    def test_non_github_url(self):
        result = parse_github_remote("https://gitlab.com/owner/repo.git")
        assert result is None

    def test_invalid_url(self):
        result = parse_github_remote("not-a-url")
        assert result is None


class TestDetectLanguage:
    """Tests for _detect_language function."""

    @pytest.mark.parametrize(
        "filename,expected",
        [
            ("test.py", "python"),
            ("test.pyi", "python"),
            ("test.js", "javascript"),
            ("test.jsx", "javascript"),
            ("test.ts", "typescript"),
            ("test.tsx", "typescript"),
            ("test.go", "go"),
            ("test.rs", "rust"),
            ("test.java", "java"),
            ("test.rb", "ruby"),
            ("test.php", "php"),
            ("test.c", "c"),
            ("test.cpp", "cpp"),
            ("test.cs", "csharp"),
            ("test.swift", "swift"),
            ("test.sh", "shell"),
            ("test.yaml", "yaml"),
            ("test.yml", "yaml"),
            ("test.json", "json"),
            ("test.md", "markdown"),
            ("Dockerfile", "dockerfile"),
            ("Makefile", "makefile"),
            ("test.unknown", None),
        ],
    )
    def test_detect_language(self, filename, expected):
        assert _detect_language(filename) == expected


class TestParseUnifiedDiff:
    """Tests for parse_unified_diff function."""

    def test_parse_simple_diff(self):
        diff_text = """diff --git a/test.py b/test.py
--- a/test.py
+++ b/test.py
@@ -1,3 +1,4 @@
 import os
+import sys
 
 def main():
"""
        result = parse_unified_diff(diff_text)

        assert len(result) == 1
        assert result[0].path == "test.py"
        assert result[0].status == "M"
        assert result[0].additions == 1
        assert result[0].deletions == 0
        assert len(result[0].hunks) == 1

    def test_parse_new_file(self):
        diff_text = """diff --git a/new.py b/new.py
--- /dev/null
+++ b/new.py
@@ -0,0 +1,3 @@
+def hello():
+    print("Hello")
+    return True
"""
        result = parse_unified_diff(diff_text)

        assert len(result) == 1
        assert result[0].path == "new.py"
        assert result[0].status == "A"
        assert result[0].additions == 3

    def test_parse_deleted_file(self):
        diff_text = """diff --git a/old.py b/old.py
--- a/old.py
+++ /dev/null
@@ -1,2 +0,0 @@
-def old():
-    pass
"""
        result = parse_unified_diff(diff_text)

        assert len(result) == 1
        assert result[0].path == "old.py"
        assert result[0].status == "D"
        assert result[0].deletions == 2

    def test_parse_binary_file(self):
        diff_text = """diff --git a/image.png b/image.png
Binary files a/image.png and b/image.png differ
"""
        result = parse_unified_diff(diff_text)

        assert len(result) == 1
        assert result[0].path == "image.png"
        assert result[0].is_binary is True

    def test_parse_multiple_hunks(self):
        diff_text = """diff --git a/test.py b/test.py
--- a/test.py
+++ b/test.py
@@ -1,3 +1,4 @@
 import os
+import sys
 
 def main():
@@ -10,3 +11,4 @@
 def helper():
     pass
+    return True
"""
        result = parse_unified_diff(diff_text)

        assert len(result) == 1
        assert len(result[0].hunks) == 2
        assert result[0].hunks[0].old_start == 1
        assert result[0].hunks[1].old_start == 10

    def test_parse_empty_diff(self):
        result = parse_unified_diff("")
        assert result == []


class TestGitOperations:
    """Tests for git operations with mocked subprocess."""

    @patch("pr_review_bot.git_tools._run_git")
    def test_get_merge_base(self, mock_run):
        mock_run.return_value = MagicMock(stdout="abc123\n", returncode=0)

        result = get_merge_base(Path("/repo"), "main", "feature")

        assert result == "abc123"
        mock_run.assert_called_once()

    @patch("pr_review_bot.git_tools._run_git")
    def test_get_changed_files(self, mock_run):
        mock_run.side_effect = [
            MagicMock(stdout="def456\n", returncode=0),  # merge-base
            MagicMock(stdout="M\tfile1.py\nA\tfile2.py\nD\tfile3.py\n", returncode=0),
        ]

        result = get_changed_files(Path("/repo"), "main", "feature")

        assert len(result) == 3
        assert result[0] == ("M", "file1.py", None)
        assert result[1] == ("A", "file2.py", None)
        assert result[2] == ("D", "file3.py", None)

    @patch("pr_review_bot.git_tools._run_git")
    def test_get_changed_files_with_rename(self, mock_run):
        mock_run.side_effect = [
            MagicMock(stdout="def456\n", returncode=0),  # merge-base
            MagicMock(stdout="R100\told.py\tnew.py\n", returncode=0),
        ]

        result = get_changed_files(Path("/repo"), "main", "feature")

        assert len(result) == 1
        assert result[0] == ("R", "new.py", "old.py")

    @patch("pr_review_bot.git_tools._run_git")
    def test_get_commits(self, mock_run):
        mock_run.return_value = MagicMock(
            stdout="abc123|John Doe|2024-01-01T10:00:00Z|First commit\ndef456|Jane Doe|2024-01-02T10:00:00Z|Second commit\n",
            returncode=0,
        )

        result = get_commits(Path("/repo"), "main", "feature")

        assert len(result) == 2
        assert result[0]["sha"] == "abc123"
        assert result[0]["author"] == "John Doe"
        assert result[1]["sha"] == "def456"

    @patch("pr_review_bot.git_tools._run_git")
    def test_is_git_repo_true(self, mock_run):
        mock_run.return_value = MagicMock(returncode=0)

        assert is_git_repo(Path("/repo")) is True

    @patch("pr_review_bot.git_tools._run_git")
    def test_is_git_repo_false(self, mock_run):
        mock_run.return_value = MagicMock(returncode=128)

        assert is_git_repo(Path("/not-a-repo")) is False


class TestIntegration:
    """Integration tests with a real temporary git repository."""

    @pytest.fixture
    def temp_git_repo(self):
        """Create a temporary git repository for testing."""
        with tempfile.TemporaryDirectory() as tmpdir:
            repo_path = Path(tmpdir)

            # Initialize git repo
            subprocess.run(
                ["git", "init"], cwd=repo_path, check=True, capture_output=True
            )
            subprocess.run(
                ["git", "config", "user.email", "test@test.com"],
                cwd=repo_path,
                check=True,
                capture_output=True,
            )
            subprocess.run(
                ["git", "config", "user.name", "Test User"],
                cwd=repo_path,
                check=True,
                capture_output=True,
            )

            # Create initial commit
            (repo_path / "README.md").write_text("# Test\n")
            subprocess.run(
                ["git", "add", "."], cwd=repo_path, check=True, capture_output=True
            )
            subprocess.run(
                ["git", "commit", "-m", "Initial commit"],
                cwd=repo_path,
                check=True,
                capture_output=True,
            )

            # Create a branch with changes
            subprocess.run(
                ["git", "checkout", "-b", "feature"],
                cwd=repo_path,
                check=True,
                capture_output=True,
            )
            (repo_path / "new_file.py").write_text("def hello():\n    print('Hello')\n")
            (repo_path / "README.md").write_text("# Test\n\nUpdated content.\n")
            subprocess.run(
                ["git", "add", "."], cwd=repo_path, check=True, capture_output=True
            )
            subprocess.run(
                ["git", "commit", "-m", "Add feature"],
                cwd=repo_path,
                check=True,
                capture_output=True,
            )

            # Return to main
            subprocess.run(
                ["git", "checkout", "master"],
                cwd=repo_path,
                check=False,  # might be 'main' on some systems
                capture_output=True,
            )

            yield repo_path

    @pytest.mark.skipif(
        subprocess.run(["git", "--version"], capture_output=True).returncode != 0,
        reason="Git not available",
    )
    def test_is_git_repo_integration(self, temp_git_repo):
        """Test is_git_repo with a real repository."""
        assert is_git_repo(temp_git_repo) is True

    @pytest.mark.skipif(
        subprocess.run(["git", "--version"], capture_output=True).returncode != 0,
        reason="Git not available",
    )
    def test_get_diff_result_integration(self, temp_git_repo):
        """Test get_diff_result with a real repository."""
        # Get the main branch name (could be master or main)
        result = subprocess.run(
            ["git", "branch", "-l", "master", "main"],
            cwd=temp_git_repo,
            capture_output=True,
            text=True,
        )
        main_branch = "master" if "master" in result.stdout else "main"

        diff_result = get_diff_result(temp_git_repo, main_branch, "feature")

        assert diff_result.total_files >= 1
        assert diff_result.total_additions > 0

        # Check that we found the new file
        file_paths = [f.path for f in diff_result.files]
        assert "new_file.py" in file_paths or any("new_file" in p for p in file_paths)
