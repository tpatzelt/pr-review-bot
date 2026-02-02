"""GitHub REST API client.

Provides functions for:
- Fetching PR information
- Posting comments
- Creating reviews with inline comments
- Rate limiting and retry handling
"""

from __future__ import annotations

import os
import time
from pathlib import Path
from typing import Any

import httpx

from pr_review_bot.git_tools import get_remote_url, parse_github_remote


class GitHubError(Exception):
    """Error during GitHub API operation."""

    def __init__(
        self,
        message: str,
        status_code: int | None = None,
        response_body: str | None = None,
    ):
        super().__init__(message)
        self.status_code = status_code
        self.response_body = response_body


class RateLimitError(GitHubError):
    """GitHub API rate limit exceeded."""

    def __init__(self, reset_time: int):
        super().__init__(f"Rate limit exceeded. Resets at {reset_time}")
        self.reset_time = reset_time


class GitHubClient:
    """Client for GitHub REST API."""

    def __init__(
        self,
        token: str,
        api_url: str = "https://api.github.com",
        timeout: float = 30.0,
        max_retries: int = 3,
    ):
        """Initialize GitHub client.

        Args:
            token: GitHub personal access token or app token
            api_url: GitHub API URL (for Enterprise)
            timeout: Request timeout in seconds
            max_retries: Maximum retry attempts for failed requests
        """
        self.token = token
        self.api_url = api_url.rstrip("/")
        self.timeout = timeout
        self.max_retries = max_retries

        self._client = httpx.Client(
            base_url=self.api_url,
            headers={
                "Authorization": f"Bearer {token}",
                "Accept": "application/vnd.github+json",
                "X-GitHub-Api-Version": "2022-11-28",
            },
            timeout=timeout,
        )

    def close(self) -> None:
        """Close the HTTP client."""
        self._client.close()

    def __enter__(self) -> "GitHubClient":
        return self

    def __exit__(self, *args) -> None:
        self.close()

    def _request(
        self,
        method: str,
        path: str,
        json: dict | None = None,
        params: dict | None = None,
    ) -> dict[str, Any] | list[Any]:
        """Make an API request with retry logic.

        Args:
            method: HTTP method
            path: API path (without base URL)
            json: Request body
            params: Query parameters

        Returns:
            Response JSON

        Raises:
            GitHubError: On API error
            RateLimitError: On rate limit
        """
        last_error: Exception | None = None
        delay = 1.0

        for attempt in range(self.max_retries + 1):
            try:
                response = self._client.request(
                    method,
                    path,
                    json=json,
                    params=params,
                )

                # Check rate limit
                if response.status_code == 403:
                    remaining = response.headers.get("X-RateLimit-Remaining", "1")
                    if remaining == "0":
                        reset_time = int(response.headers.get("X-RateLimit-Reset", "0"))
                        raise RateLimitError(reset_time)

                # Check for errors
                if response.status_code >= 400:
                    raise GitHubError(
                        f"GitHub API error: {response.status_code}",
                        status_code=response.status_code,
                        response_body=response.text,
                    )

                # Handle empty responses
                if response.status_code == 204 or not response.text:
                    return {}

                return response.json()

            except httpx.TimeoutException as e:
                last_error = e
                if attempt < self.max_retries:
                    time.sleep(delay)
                    delay *= 2
                    continue
                raise GitHubError(f"Request timed out: {e}") from e

            except httpx.RequestError as e:
                last_error = e
                if attempt < self.max_retries:
                    time.sleep(delay)
                    delay *= 2
                    continue
                raise GitHubError(f"Request failed: {e}") from e

        raise GitHubError(
            f"Request failed after {self.max_retries} retries: {last_error}"
        )

    def _get_owner_repo(self, repo_path: Path) -> tuple[str, str]:
        """Get owner and repo from local repository remote."""
        remote_url = get_remote_url(repo_path)
        if not remote_url:
            raise GitHubError("Could not determine remote URL from repository")

        result = parse_github_remote(remote_url)
        if not result:
            raise GitHubError(
                f"Could not parse GitHub owner/repo from URL: {remote_url}"
            )

        return result

    def get_pr_info(self, repo_path: Path, pr_number: int) -> dict[str, Any]:
        """Get pull request information.

        Args:
            repo_path: Local repository path
            pr_number: PR number

        Returns:
            PR data including base/head refs
        """
        owner, repo = self._get_owner_repo(repo_path)
        result = self._request("GET", f"/repos/{owner}/{repo}/pulls/{pr_number}")
        return result  # type: ignore

    def get_pr_files(self, repo_path: Path, pr_number: int) -> list[dict[str, Any]]:
        """Get list of files changed in a PR.

        Args:
            repo_path: Local repository path
            pr_number: PR number

        Returns:
            List of file info dicts
        """
        owner, repo = self._get_owner_repo(repo_path)

        files: list[dict[str, Any]] = []
        page = 1
        per_page = 100

        while True:
            result = self._request(
                "GET",
                f"/repos/{owner}/{repo}/pulls/{pr_number}/files",
                params={"page": page, "per_page": per_page},
            )

            if not isinstance(result, list):
                break

            files.extend(result)

            if len(result) < per_page:
                break
            page += 1

        return files

    def get_pr_diff(self, repo_path: Path, pr_number: int) -> str:
        """Get the raw diff for a PR.

        Args:
            repo_path: Local repository path
            pr_number: PR number

        Returns:
            Raw diff text
        """
        owner, repo = self._get_owner_repo(repo_path)

        # Use Accept header for diff format
        response = self._client.get(
            f"/repos/{owner}/{repo}/pulls/{pr_number}",
            headers={
                **self._client.headers,
                "Accept": "application/vnd.github.diff",
            },
        )

        if response.status_code >= 400:
            raise GitHubError(
                f"Failed to get PR diff: {response.status_code}",
                status_code=response.status_code,
            )

        return response.text

    def post_comment(
        self, repo_path: Path, pr_number: int, body: str
    ) -> dict[str, Any]:
        """Post a comment on a PR.

        Args:
            repo_path: Local repository path
            pr_number: PR number
            body: Comment body (markdown)

        Returns:
            Created comment data
        """
        owner, repo = self._get_owner_repo(repo_path)

        # PR comments go to the issues endpoint
        result = self._request(
            "POST",
            f"/repos/{owner}/{repo}/issues/{pr_number}/comments",
            json={"body": body},
        )
        return result  # type: ignore

    def create_review(
        self,
        repo_path: Path,
        pr_number: int,
        body: str,
        event: str = "COMMENT",
        comments: list[dict[str, Any]] | None = None,
    ) -> dict[str, Any]:
        """Create a PR review with optional inline comments.

        Args:
            repo_path: Local repository path
            pr_number: PR number
            body: Review summary body
            event: Review event (COMMENT, REQUEST_CHANGES, APPROVE)
            comments: List of inline comment dicts with keys:
                - path: File path
                - position: Position in diff (or line for single-line)
                - body: Comment body
                - side: LEFT or RIGHT (optional)
                - line: Line number (for multi-line comments)
                - start_line: Start line (for multi-line comments)

        Returns:
            Created review data
        """
        owner, repo = self._get_owner_repo(repo_path)

        payload: dict[str, Any] = {
            "body": body,
            "event": event,
        }

        if comments:
            # Format comments for GitHub API
            formatted_comments = []
            for c in comments:
                comment: dict[str, Any] = {
                    "path": c["path"],
                    "body": c["body"],
                }

                # GitHub supports either position OR line-based comments
                if "position" in c and c["position"] is not None:
                    comment["position"] = c["position"]
                elif "line" in c:
                    comment["line"] = c["line"]
                    if "side" in c:
                        comment["side"] = c["side"]
                    if "start_line" in c:
                        comment["start_line"] = c["start_line"]
                        comment["start_side"] = c.get(
                            "start_side", c.get("side", "RIGHT")
                        )

                formatted_comments.append(comment)

            payload["comments"] = formatted_comments

        result = self._request(
            "POST",
            f"/repos/{owner}/{repo}/pulls/{pr_number}/reviews",
            json=payload,
        )
        return result  # type: ignore

    def get_reviews(self, repo_path: Path, pr_number: int) -> list[dict[str, Any]]:
        """Get existing reviews on a PR.

        Args:
            repo_path: Local repository path
            pr_number: PR number

        Returns:
            List of review data
        """
        owner, repo = self._get_owner_repo(repo_path)
        result = self._request(
            "GET", f"/repos/{owner}/{repo}/pulls/{pr_number}/reviews"
        )
        return result if isinstance(result, list) else []

    def get_review_comments(
        self, repo_path: Path, pr_number: int
    ) -> list[dict[str, Any]]:
        """Get all review comments on a PR.

        Args:
            repo_path: Local repository path
            pr_number: PR number

        Returns:
            List of review comment data
        """
        owner, repo = self._get_owner_repo(repo_path)

        comments: list[dict[str, Any]] = []
        page = 1
        per_page = 100

        while True:
            result = self._request(
                "GET",
                f"/repos/{owner}/{repo}/pulls/{pr_number}/comments",
                params={"page": page, "per_page": per_page},
            )

            if not isinstance(result, list):
                break

            comments.extend(result)

            if len(result) < per_page:
                break
            page += 1

        return comments

    def reply_to_review_comment(
        self,
        repo_path: Path,
        pr_number: int,
        comment_id: int,
        body: str,
    ) -> dict[str, Any]:
        """Reply to a review comment.

        Args:
            repo_path: Local repository path
            pr_number: PR number
            comment_id: ID of the comment to reply to
            body: Reply body

        Returns:
            Created reply data
        """
        owner, repo = self._get_owner_repo(repo_path)
        result = self._request(
            "POST",
            f"/repos/{owner}/{repo}/pulls/{pr_number}/comments/{comment_id}/replies",
            json={"body": body},
        )
        return result  # type: ignore


def get_github_client_from_env(
    api_url: str = "https://api.github.com",
    timeout: float = 30.0,
) -> GitHubClient:
    """Create a GitHub client using GITHUB_TOKEN from environment.

    Args:
        api_url: GitHub API URL
        timeout: Request timeout

    Returns:
        Configured GitHubClient

    Raises:
        GitHubError: If GITHUB_TOKEN is not set
    """
    token = os.environ.get("GITHUB_TOKEN")
    if not token:
        raise GitHubError("GITHUB_TOKEN environment variable is required")

    return GitHubClient(token=token, api_url=api_url, timeout=timeout)
