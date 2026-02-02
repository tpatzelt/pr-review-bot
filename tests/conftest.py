"""Pytest configuration and fixtures."""

from __future__ import annotations

import tempfile
from pathlib import Path
from typing import Generator

import pytest


@pytest.fixture
def temp_dir() -> Generator[Path, None, None]:
    """Create a temporary directory for tests."""
    with tempfile.TemporaryDirectory() as tmpdir:
        yield Path(tmpdir)


@pytest.fixture
def sample_diff_text() -> str:
    """Sample unified diff text for testing."""
    return """diff --git a/src/main.py b/src/main.py
--- a/src/main.py
+++ b/src/main.py
@@ -1,5 +1,7 @@
 import os
+import sys
+import logging
 
 def main():
-    print("Hello")
+    logging.info("Starting")
     return 0
@@ -10,3 +12,5 @@ def helper():
     pass
+
+def new_function():
+    return True
"""


@pytest.fixture
def sample_config_dict() -> dict:
    """Sample configuration dictionary for testing."""
    return {
        "llm": {
            "model": "llama3.2",
            "temperature": 0.1,
        },
        "review": {
            "max_inline_comments": 20,
        },
        "safety": {
            "compliance_mode": False,
            "persistent_memory": False,
        },
    }
