"""Repository context scanning and analysis.

Collects information about the repository:
- Languages and frameworks
- Important files (README, CONTRIBUTING, CODEOWNERS, CI configs)
- Directory structure (repo map)
- Project metadata
"""

from __future__ import annotations

import fnmatch
import os
from pathlib import Path
from typing import Any

from pr_review_bot.schemas import RepoContext, RepoFile


# Important files to look for
IMPORTANT_FILES = [
    # Documentation
    "README.md",
    "README.rst",
    "README.txt",
    "README",
    "CONTRIBUTING.md",
    "CONTRIBUTING.rst",
    "CHANGELOG.md",
    "CHANGELOG.rst",
    "CHANGES.md",
    "HISTORY.md",
    "CODE_OF_CONDUCT.md",
    "SECURITY.md",
    # Ownership
    "CODEOWNERS",
    ".github/CODEOWNERS",
    "docs/CODEOWNERS",
    # CI/CD
    ".github/workflows/*.yml",
    ".github/workflows/*.yaml",
    ".gitlab-ci.yml",
    ".travis.yml",
    "Jenkinsfile",
    "azure-pipelines.yml",
    ".circleci/config.yml",
    "bitbucket-pipelines.yml",
    # Package/build configs
    "pyproject.toml",
    "setup.py",
    "setup.cfg",
    "requirements.txt",
    "requirements-dev.txt",
    "Pipfile",
    "poetry.lock",
    "package.json",
    "package-lock.json",
    "yarn.lock",
    "pnpm-lock.yaml",
    "Cargo.toml",
    "go.mod",
    "build.gradle",
    "build.gradle.kts",
    "pom.xml",
    "Gemfile",
    "composer.json",
    "mix.exs",
    "Makefile",
    "CMakeLists.txt",
    # Config files
    ".editorconfig",
    ".prettierrc",
    ".prettierrc.json",
    ".eslintrc",
    ".eslintrc.json",
    "tsconfig.json",
    "jsconfig.json",
    "ruff.toml",
    ".ruff.toml",
    "mypy.ini",
    ".mypy.ini",
    "pytest.ini",
    "tox.ini",
    ".flake8",
    # Docker
    "Dockerfile",
    "docker-compose.yml",
    "docker-compose.yaml",
    ".dockerignore",
    # Infrastructure
    "terraform/*.tf",
    "*.tf",
    "kubernetes/*.yaml",
    "k8s/*.yaml",
    "helm/Chart.yaml",
]

# File size limit for reading (avoid huge files)
MAX_FILE_SIZE = 50 * 1024  # 50KB

# Max content to include in context
MAX_CONTENT_LENGTH = 5000


def collect_repo_context(
    repo_path: Path,
    max_depth: int = 4,
    include_structure: bool = True,
) -> RepoContext:
    """Collect repository context information.

    Args:
        repo_path: Path to the repository
        max_depth: Maximum directory depth for structure scan
        include_structure: Whether to include directory structure

    Returns:
        RepoContext with collected information
    """
    repo_path = repo_path.resolve()

    # Detect languages and frameworks
    languages, frameworks = _detect_languages_and_frameworks(repo_path)

    # Find and read important files
    important_files = _find_important_files(repo_path)

    # Build directory structure
    directory_structure = ""
    if include_structure:
        directory_structure = _build_directory_structure(repo_path, max_depth)

    # Parse CODEOWNERS if present
    codeowners = _parse_codeowners(repo_path)

    # Detect CI system
    ci_system = _detect_ci_system(repo_path)

    return RepoContext(
        languages=languages,
        frameworks=frameworks,
        important_files=important_files,
        directory_structure=directory_structure,
        codeowners=codeowners,
        ci_system=ci_system,
    )


def _detect_languages_and_frameworks(repo_path: Path) -> tuple[list[str], list[str]]:
    """Detect programming languages and frameworks used in the repository."""
    languages: set[str] = set()
    frameworks: set[str] = set()

    # Language detection based on files
    language_indicators = {
        "python": ["*.py", "pyproject.toml", "setup.py", "requirements.txt", "Pipfile"],
        "javascript": ["*.js", "*.jsx", "package.json"],
        "typescript": ["*.ts", "*.tsx", "tsconfig.json"],
        "go": ["*.go", "go.mod", "go.sum"],
        "rust": ["*.rs", "Cargo.toml"],
        "java": ["*.java", "pom.xml", "build.gradle"],
        "kotlin": ["*.kt", "*.kts"],
        "ruby": ["*.rb", "Gemfile", "Rakefile"],
        "php": ["*.php", "composer.json"],
        "c": ["*.c", "*.h"],
        "cpp": ["*.cpp", "*.cc", "*.cxx", "*.hpp"],
        "csharp": ["*.cs", "*.csproj"],
        "swift": ["*.swift", "Package.swift"],
        "scala": ["*.scala", "build.sbt"],
        "shell": ["*.sh", "*.bash", "*.zsh"],
    }

    # Framework detection based on dependencies and files
    framework_indicators = {
        # Python
        "django": ["django", "Django"],
        "flask": ["flask", "Flask"],
        "fastapi": ["fastapi", "FastAPI"],
        "pytest": ["pytest"],
        "langchain": ["langchain", "langgraph"],
        # JavaScript/TypeScript
        "react": ["react", "React"],
        "vue": ["vue", "Vue"],
        "angular": ["@angular/core"],
        "next": ["next", "Next.js"],
        "express": ["express"],
        "nestjs": ["@nestjs/core"],
        # Go
        "gin": ["github.com/gin-gonic/gin"],
        "echo": ["github.com/labstack/echo"],
        # Rust
        "actix": ["actix-web"],
        "axum": ["axum"],
        "tokio": ["tokio"],
    }

    # Scan for language indicators
    for lang, patterns in language_indicators.items():
        for pattern in patterns:
            if _has_files_matching(repo_path, pattern):
                languages.add(lang)
                break

    # Check for framework indicators in dependency files
    dependency_files = [
        repo_path / "pyproject.toml",
        repo_path / "requirements.txt",
        repo_path / "setup.py",
        repo_path / "package.json",
        repo_path / "Cargo.toml",
        repo_path / "go.mod",
        repo_path / "Gemfile",
    ]

    for dep_file in dependency_files:
        if dep_file.exists():
            try:
                content = dep_file.read_text(encoding="utf-8", errors="ignore")
                for framework, indicators in framework_indicators.items():
                    for indicator in indicators:
                        if indicator in content:
                            frameworks.add(framework)
                            break
            except OSError:
                pass

    return sorted(languages), sorted(frameworks)


def _has_files_matching(repo_path: Path, pattern: str) -> bool:
    """Check if repository has files matching the pattern."""
    # Handle simple glob patterns
    if pattern.startswith("*"):
        # Extension match - check top-level and src/
        for check_path in [repo_path, repo_path / "src"]:
            if check_path.exists():
                for item in check_path.iterdir():
                    if fnmatch.fnmatch(item.name, pattern):
                        return True
    else:
        # Exact filename match
        if (repo_path / pattern).exists():
            return True

    return False


def _find_important_files(repo_path: Path) -> list[RepoFile]:
    """Find and read important repository files."""
    found_files: list[RepoFile] = []
    seen_paths: set[str] = set()

    for pattern in IMPORTANT_FILES:
        # Handle glob patterns
        if "*" in pattern:
            for path in repo_path.glob(pattern):
                if path.is_file():
                    rel_path = str(path.relative_to(repo_path))
                    if rel_path not in seen_paths:
                        seen_paths.add(rel_path)
                        repo_file = _read_important_file(path, rel_path)
                        if repo_file:
                            found_files.append(repo_file)
        else:
            path = repo_path / pattern
            if path.is_file() and pattern not in seen_paths:
                seen_paths.add(pattern)
                repo_file = _read_important_file(path, pattern)
                if repo_file:
                    found_files.append(repo_file)

    return found_files


def _read_important_file(path: Path, rel_path: str) -> RepoFile | None:
    """Read an important file with size limits."""
    try:
        size = path.stat().st_size
        if size > MAX_FILE_SIZE:
            # File too large - read beginning only
            content = path.read_text(encoding="utf-8", errors="ignore")[
                :MAX_CONTENT_LENGTH
            ]
            return RepoFile(
                path=rel_path,
                content=content,
                size=size,
                truncated=True,
            )
        else:
            content = path.read_text(encoding="utf-8", errors="ignore")
            truncated = len(content) > MAX_CONTENT_LENGTH
            if truncated:
                content = content[:MAX_CONTENT_LENGTH]
            return RepoFile(
                path=rel_path,
                content=content,
                size=size,
                truncated=truncated,
            )
    except (OSError, UnicodeDecodeError):
        return None


def _build_directory_structure(repo_path: Path, max_depth: int) -> str:
    """Build a tree representation of the directory structure."""
    lines: list[str] = []
    _build_tree(repo_path, repo_path, lines, max_depth, prefix="")
    return "\n".join(lines)


def _build_tree(
    root: Path,
    current: Path,
    lines: list[str],
    max_depth: int,
    prefix: str,
    depth: int = 0,
) -> None:
    """Recursively build directory tree."""
    if depth > max_depth:
        return

    # Skip hidden and common ignore directories
    skip_dirs = {
        ".git",
        ".svn",
        ".hg",
        "__pycache__",
        "node_modules",
        ".venv",
        "venv",
        "env",
        ".env",
        ".tox",
        ".pytest_cache",
        ".mypy_cache",
        ".ruff_cache",
        "dist",
        "build",
        ".eggs",
        "*.egg-info",
        "target",
        "vendor",
        ".idea",
        ".vscode",
        "coverage",
        ".coverage",
        ".nyc_output",
    }

    try:
        items = sorted(
            current.iterdir(), key=lambda x: (not x.is_dir(), x.name.lower())
        )
    except PermissionError:
        return

    # Filter items
    filtered_items = []
    for item in items:
        name = item.name
        if name.startswith(".") and name not in {".github", ".gitlab"}:
            continue
        if name in skip_dirs:
            continue
        if any(fnmatch.fnmatch(name, pattern) for pattern in skip_dirs):
            continue
        filtered_items.append(item)

    # Limit items per directory
    max_items = 30
    if len(filtered_items) > max_items:
        filtered_items = filtered_items[:max_items]
        truncated = True
    else:
        truncated = False

    for i, item in enumerate(filtered_items):
        is_last = i == len(filtered_items) - 1 and not truncated
        connector = "└── " if is_last else "├── "

        if item.is_dir():
            lines.append(f"{prefix}{connector}{item.name}/")
            new_prefix = prefix + ("    " if is_last else "│   ")
            _build_tree(root, item, lines, max_depth, new_prefix, depth + 1)
        else:
            lines.append(f"{prefix}{connector}{item.name}")

    if truncated:
        lines.append(f"{prefix}└── ... (more files)")


def _parse_codeowners(repo_path: Path) -> dict[str, list[str]]:
    """Parse CODEOWNERS file if present.

    Returns:
        Dictionary mapping file patterns to list of owners
    """
    codeowners_paths = [
        repo_path / "CODEOWNERS",
        repo_path / ".github" / "CODEOWNERS",
        repo_path / "docs" / "CODEOWNERS",
    ]

    for path in codeowners_paths:
        if path.exists():
            try:
                content = path.read_text(encoding="utf-8")
                return _parse_codeowners_content(content)
            except OSError:
                pass

    return {}


def _parse_codeowners_content(content: str) -> dict[str, list[str]]:
    """Parse CODEOWNERS file content."""
    owners: dict[str, list[str]] = {}

    for line in content.split("\n"):
        line = line.strip()

        # Skip empty lines and comments
        if not line or line.startswith("#"):
            continue

        parts = line.split()
        if len(parts) >= 2:
            pattern = parts[0]
            owner_list = parts[1:]
            owners[pattern] = owner_list

    return owners


def _detect_ci_system(repo_path: Path) -> str | None:
    """Detect which CI system is configured."""
    ci_indicators = {
        "github-actions": [".github/workflows"],
        "gitlab-ci": [".gitlab-ci.yml"],
        "travis": [".travis.yml"],
        "jenkins": ["Jenkinsfile"],
        "azure-pipelines": ["azure-pipelines.yml"],
        "circleci": [".circleci/config.yml"],
        "bitbucket-pipelines": ["bitbucket-pipelines.yml"],
    }

    for ci_system, paths in ci_indicators.items():
        for path in paths:
            check_path = repo_path / path
            if check_path.exists():
                return ci_system

    return None


def get_file_at_ref(repo_path: Path, file_path: str, ref: str) -> str | None:
    """Get file content at a specific git ref.

    Args:
        repo_path: Path to the repository
        file_path: Relative path to the file
        ref: Git ref (branch, tag, commit)

    Returns:
        File content or None if not found
    """
    import subprocess

    try:
        result = subprocess.run(
            ["git", "-C", str(repo_path), "show", f"{ref}:{file_path}"],
            capture_output=True,
            text=True,
            shell=False,
            timeout=10,
        )
        if result.returncode == 0:
            return result.stdout
    except (subprocess.TimeoutExpired, subprocess.SubprocessError):
        pass

    return None


def summarize_repo_context(context: RepoContext) -> str:
    """Generate a human-readable summary of repository context.

    This is used as input to the LLM for understanding the project.
    """
    parts: list[str] = []

    # Languages and frameworks
    if context.languages:
        parts.append(f"**Languages**: {', '.join(context.languages)}")
    if context.frameworks:
        parts.append(f"**Frameworks**: {', '.join(context.frameworks)}")
    if context.ci_system:
        parts.append(f"**CI System**: {context.ci_system}")

    # Important files summary
    if context.important_files:
        parts.append("\n**Key Files**:")
        for file in context.important_files[:10]:  # Limit to top 10
            truncated_marker = " (truncated)" if file.truncated else ""
            parts.append(f"- `{file.path}`{truncated_marker}")

    # Directory structure (truncated)
    if context.directory_structure:
        lines = context.directory_structure.split("\n")[:50]
        structure = "\n".join(lines)
        if len(context.directory_structure.split("\n")) > 50:
            structure += "\n... (more directories)"
        parts.append(f"\n**Directory Structure**:\n```\n{structure}\n```")

    return "\n".join(parts)
