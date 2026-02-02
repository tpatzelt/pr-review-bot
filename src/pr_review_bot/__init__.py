"""PR Review Bot - Production-grade git PR review using LangGraph and Ollama."""

__version__ = "0.1.0"
__author__ = "tim.p@posteo.de"

from pr_review_bot.schemas import (
    Finding,
    FindingSeverity,
    InlineComment,
    ReviewReport,
)

__all__ = [
    "Finding",
    "FindingSeverity",
    "InlineComment",
    "ReviewReport",
    "__version__",
    "__author__",
]
