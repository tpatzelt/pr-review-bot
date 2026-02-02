"""Configuration management for PR Review Bot.

Loads and merges configuration from:
1. Default values
2. Config file (YAML)
3. Environment variables
4. CLI arguments

Implements secret masking for logging.
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any

import yaml
from pydantic import BaseModel, Field

from pr_review_bot.redaction import mask_secret


class LLMConfig(BaseModel):
    """LLM/Ollama configuration."""

    model: str = Field(default="llama3.2", description="Ollama model name")
    temperature: float = Field(default=0.1, ge=0.0, le=2.0)
    top_p: float = Field(default=0.9, ge=0.0, le=1.0)
    num_ctx: int = Field(default=8192, ge=1024, description="Context window size")
    base_url: str = Field(default="http://localhost:11434")
    timeout: float = Field(default=120.0, description="Request timeout in seconds")
    max_retries: int = Field(default=3, ge=0)


class ReviewConfig(BaseModel):
    """Review behavior configuration."""

    max_inline_comments: int = Field(default=20, ge=1, le=100)
    context_lines: int = Field(default=3, ge=0, le=10)
    priorities: list[str] = Field(
        default_factory=lambda: ["*.py", "*.ts", "*.js", "*.go", "*.rs", "*.java"]
    )
    ignore_patterns: list[str] = Field(
        default_factory=lambda: [
            "*.lock",
            "package-lock.json",
            "yarn.lock",
            "pnpm-lock.yaml",
            "*.min.js",
            "*.min.css",
            "*.map",
            "*.generated.*",
            "__pycache__/*",
            "*.pyc",
            "node_modules/*",
            "vendor/*",
            "dist/*",
            "build/*",
        ]
    )
    max_file_size_kb: int = Field(
        default=500, description="Skip files larger than this"
    )
    max_diff_lines: int = Field(
        default=5000, description="Summarize if diff exceeds this"
    )


class GitHubConfig(BaseModel):
    """GitHub API configuration."""

    api_url: str = Field(default="https://api.github.com")
    timeout: float = Field(default=30.0)
    max_retries: int = Field(default=3)


class SafetyConfig(BaseModel):
    """Safety and compliance settings."""

    compliance_mode: bool = Field(
        default=False,
        description="Disable persistent memory, reduce logging",
    )
    persistent_memory: bool = Field(
        default=False,
        description="Enable repository knowledge accumulation",
    )
    redact_secrets: bool = Field(default=True)
    max_log_length: int = Field(default=1000, description="Truncate log entries")


class OutputConfig(BaseModel):
    """Output formatting configuration."""

    include_risk_assessment: bool = True
    include_test_suggestions: bool = True
    severity_threshold: str = Field(
        default="nit",
        pattern="^(blocker|major|minor|nit)$",
    )
    max_summary_length: int = Field(default=2000)


class BotConfig(BaseModel):
    """Main configuration model for PR Review Bot."""

    llm: LLMConfig = Field(default_factory=LLMConfig)
    review: ReviewConfig = Field(default_factory=ReviewConfig)
    github: GitHubConfig = Field(default_factory=GitHubConfig)
    safety: SafetyConfig = Field(default_factory=SafetyConfig)
    output: OutputConfig = Field(default_factory=OutputConfig)

    @classmethod
    def load(
        cls,
        config_path: Path | str | None = None,
        cli_overrides: dict[str, Any] | None = None,
    ) -> "BotConfig":
        """Load configuration from file, env vars, and CLI overrides.

        Priority (highest to lowest):
        1. CLI arguments
        2. Environment variables
        3. Config file
        4. Defaults
        """
        config_data: dict[str, Any] = {}

        # Load from file
        if config_path:
            config_path = Path(config_path)
            if config_path.exists():
                config_data = _load_yaml_config(config_path)
        else:
            # Try default locations
            for path in _default_config_paths():
                if path.exists():
                    config_data = _load_yaml_config(path)
                    break

        # Apply environment variables
        config_data = _apply_env_vars(config_data)

        # Apply CLI overrides
        if cli_overrides:
            config_data = _deep_merge(config_data, cli_overrides)

        # Handle compliance mode
        if config_data.get("safety", {}).get("compliance_mode"):
            config_data.setdefault("safety", {})["persistent_memory"] = False

        return cls.model_validate(config_data)

    def get_github_token(self) -> str | None:
        """Get GitHub token from environment (never stored in config)."""
        return os.environ.get("GITHUB_TOKEN")

    def to_safe_dict(self) -> dict[str, Any]:
        """Return config dict with secrets masked for logging."""
        data = self.model_dump()
        # Mask any URLs that might contain credentials
        if "base_url" in data.get("llm", {}):
            data["llm"]["base_url"] = mask_secret(data["llm"]["base_url"])
        if "api_url" in data.get("github", {}):
            data["github"]["api_url"] = mask_secret(data["github"]["api_url"])
        return data


def _default_config_paths() -> list[Path]:
    """Return list of default config file paths to check."""
    paths = []

    # Current directory
    paths.append(Path.cwd() / ".pr-review-bot.yaml")
    paths.append(Path.cwd() / ".pr-review-bot.yml")
    paths.append(Path.cwd() / "pr-review-bot.yaml")

    # Home directory
    home = Path.home()
    paths.append(home / ".pr-review-bot.yaml")
    paths.append(home / ".config" / "pr-review-bot" / "config.yaml")

    # From environment
    env_path = os.environ.get("PR_REVIEW_BOT_CONFIG")
    if env_path:
        paths.insert(0, Path(env_path))

    return paths


def _load_yaml_config(path: Path) -> dict[str, Any]:
    """Load and parse YAML config file."""
    try:
        with open(path, encoding="utf-8") as f:
            data = yaml.safe_load(f)
            return data if isinstance(data, dict) else {}
    except (yaml.YAMLError, OSError) as e:
        raise ConfigError(f"Failed to load config from {path}: {e}") from e


def _apply_env_vars(config: dict[str, Any]) -> dict[str, Any]:
    """Apply environment variable overrides."""
    env_mappings = {
        "OLLAMA_HOST": ("llm", "base_url"),
        "PR_REVIEW_BOT_MODEL": ("llm", "model"),
        "PR_REVIEW_BOT_COMPLIANCE": ("safety", "compliance_mode"),
    }

    for env_var, path in env_mappings.items():
        value = os.environ.get(env_var)
        if value is not None:
            # Convert boolean strings
            if value.lower() in ("1", "true", "yes"):
                value = True  # type: ignore
            elif value.lower() in ("0", "false", "no"):
                value = False  # type: ignore

            # Set nested value
            current = config
            for key in path[:-1]:
                current = current.setdefault(key, {})
            current[path[-1]] = value

    return config


def _deep_merge(base: dict[str, Any], override: dict[str, Any]) -> dict[str, Any]:
    """Deep merge two dictionaries, with override taking precedence."""
    result = base.copy()
    for key, value in override.items():
        if key in result and isinstance(result[key], dict) and isinstance(value, dict):
            result[key] = _deep_merge(result[key], value)
        else:
            result[key] = value
    return result


class ConfigError(Exception):
    """Configuration loading or validation error."""

    pass
