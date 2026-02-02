# PR Review Bot

A production-grade git PR review bot using **LangGraph** and local **Ollama** models. Analyzes pull request diffs, provides structured code review feedback, and optionally posts reviews to GitHub.

## Features

- **Agentic AI workflow**: Multi-step LangGraph pipeline with planning, analysis, and consolidation nodes
- **Local LLM support**: Uses Ollama for privacy-first, offline-capable code review
- **Structured outputs**: Pydantic schemas for findings, inline comments, and reports
- **GitHub integration**: Fetch PR metadata and post reviews with inline comments
- **Safety-first**: Never executes repo code, redacts secrets, compliance mode available
- **Flexible output**: Markdown reports or machine-readable JSON
- **Memory**: Optional persistent memory for repository knowledge accumulation

## Installation

```bash
# Clone the repository
git clone https://github.com/example/pr-review-bot.git
cd pr-review-bot

# Install with uv (editable mode for development)
uv sync [--group dev]
```

### Prerequisites

- Python 3.13.x
- Git installed and available in PATH
- [Ollama](https://ollama.ai/) running locally with a model pulled (e.g., `ollama pull qwen3-coder`)

## Usage

### Local Review

Review changes between two branches in a local repository:

```bash
# Basic usage
pr-review-bot review --repo /path/to/repo --base main --head feature-branch

# With output file and format (md, json, text)
pr-review-bot review --repo . --base main --head HEAD --format text --out review.txt

# With custom config
pr-review-bot review --repo . --base main --head HEAD --config .pr-review-bot.yaml
```

### GitHub PR Review

Review and optionally post comments to a GitHub PR:

```bash
# Dry run (no posting)
pr-review-bot github --repo . --pr 123 --post none

# Post summary comment only
pr-review-bot github --repo . --pr 123 --post summary

# Post full review with inline comments
pr-review-bot github --repo . --pr 123 --post review --review-event COMMENT

# Request changes
pr-review-bot github --repo . --pr 123 --post review --review-event REQUEST_CHANGES
```

### Memory Management

```bash
# Show stored memory/summaries
pr-review-bot memory show

# Clear all persistent memory
pr-review-bot memory clear
```

## Configuration

Create a `.pr-review-bot.yaml` file in your repository or home directory:

```yaml
# LLM settings
llm:
  model: "llama3.2"           # Ollama model name
  temperature: 0.1            # Lower = more deterministic
  top_p: 0.9
  num_ctx: 8192               # Context window size
  base_url: "http://localhost:11434"  # Ollama API endpoint

# Review settings
review:
  max_inline_comments: 20     # Cap on inline comments per review
  context_lines: 3            # Lines of context around changes
  priorities:                 # File patterns to prioritize
    - "*.py"
    - "*.ts"
    - "*.js"
  ignore_patterns:            # Files to skip
    - "*.lock"
    - "package-lock.json"
    - "*.min.js"

# GitHub settings
github:
  api_url: "https://api.github.com"  # Or GitHub Enterprise URL
  # Token is read from GITHUB_TOKEN env var

# Safety settings
safety:
  compliance_mode: false      # Disable persistent memory, reduce logging
  persistent_memory: false    # Enable repository knowledge accumulation
  redact_secrets: true        # Always redact potential secrets

# Output settings
output:
  include_risk_assessment: true
  include_test_suggestions: true
  severity_threshold: "nit"   # Minimum severity to include: blocker|major|minor|nit
```

### Environment Variables

| Variable | Description |
|----------|-------------|
| `GITHUB_TOKEN` | GitHub Personal Access Token (fine-grained PAT or GitHub App token) |
| `OLLAMA_HOST` | Override Ollama API endpoint (default: `http://localhost:11434`) |
| `PR_REVIEW_BOT_CONFIG` | Path to config file |
| `PR_REVIEW_BOT_COMPLIANCE` | Set to `1` to enable compliance mode |

## Output Format

### Formats
- **Markdown (default)**: Rich report with emojis and headings. Use `--format md`.
- **JSON**: Machine-readable output for automation. Use `--format json`.
- **Plain text**: Minimal, emoji-free text for logs/terminals. Use `--format text`.

### Markdown Report Sections

1. **Summary**: High-level overview of the changes
2. **Change Overview**: Files changed, additions/deletions stats
3. **Issues**: Prioritized findings by severity
   - 🔴 Blocker: Must fix before merge
   - 🟠 Major: Should fix, significant impact
   - 🟡 Minor: Nice to fix, low impact
   - 🔵 Nit: Style/preference suggestions
   - ❓ Question: Needs clarification
4. **Inline Comments**: Specific line-level feedback
5. **Tests & Validation**: Test coverage suggestions
6. **Docs/Changelog**: Documentation updates needed
7. **Risk Assessment**: Overall risk level and concerns

### JSON Output

```json
{
  "summary": "...",
  "findings": [
    {
      "severity": "major",
      "category": "security",
      "file_path": "src/auth.py",
      "line_start": 45,
      "line_end": 52,
      "title": "Potential SQL injection",
      "description": "...",
      "suggestion": "..."
    }
  ],
  "inline_comments": [...],
  "risk_level": "medium",
  "stats": {
    "files_changed": 5,
    "additions": 150,
    "deletions": 30
  }
}
```

## Security

### Safety Guarantees

- **No code execution**: The bot NEVER executes code from the repository
- **No shell commands**: LLM suggestions are never executed
- **Secret redaction**: API keys, tokens, and private keys are redacted from outputs
- **Compliance mode**: Disables all persistent storage and minimizes logging

### Secret Detection

The bot automatically detects and redacts:
- API keys (AWS, GCP, Azure, GitHub, etc.)
- Private keys (RSA, EC, PGP)
- Tokens (JWT, OAuth, bearer tokens)
- Database connection strings
- Environment variable assignments with sensitive values

If secrets are detected in the diff, the bot will:
1. Redact them from the output
2. Add a finding recommending secret rotation
3. Never store the raw secret value

### GitHub Token Permissions

For the `github` command, use a fine-grained PAT with:
- `Contents: Read` - To fetch PR diff
- `Pull requests: Read and Write` - To post reviews and comments
- `Metadata: Read` - Required for all tokens

## Architecture

### LangGraph Workflow

```
┌─────────────────┐
│  load_config    │
└────────┬────────┘
         │
         ▼
┌─────────────────┐
│ collect_repo    │
│    context      │
└────────┬────────┘
         │
         ▼
┌─────────────────┐
│  collect_diff   │
└────────┬────────┘
         │
         ▼
┌─────────────────┐
│  plan_review    │◄── LLM: prioritize files
└────────┬────────┘
         │
         ▼
┌─────────────────┐
│ analyze_files   │◄── LLM: per-chunk analysis
│  (map-reduce)   │
└────────┬────────┘
         │
         ▼
┌─────────────────┐
│  consolidate    │◄── LLM: dedupe & normalize
│   findings      │
└────────┬────────┘
         │
         ▼
┌─────────────────┐
│ generate_report │
└────────┬────────┘
         │
         ▼ (if github command)
┌─────────────────┐
│  github_post    │
└─────────────────┘
```

### Project Structure

```
pr-review-bot/
├── pyproject.toml
├── README.md
├── src/
│   └── pr_review_bot/
│       ├── __init__.py
│       ├── cli.py              # Typer CLI application
│       ├── config.py           # Configuration management
│       ├── git_tools.py        # Git operations (subprocess)
│       ├── repo_context.py     # Repository scanning
│       ├── redaction.py        # Secret detection/redaction
│       ├── schemas.py          # Pydantic models
│       ├── llm.py              # Ollama integration
│       ├── graph.py            # LangGraph workflow
│       ├── prompts.py          # Prompt templates
│       ├── memory_store.py     # SQLite persistent memory
│       ├── github_api.py       # GitHub REST API client
│       ├── diff_position.py    # Diff-to-position mapping
│       └── reporting.py        # Report generation
└── tests/
    ├── test_git_tools.py
    ├── test_redaction.py
    ├── test_diff_position.py
    └── test_config.py
```

## Development

```bash
# Install dev dependencies
uv pip install -e ".[dev]"

# Install git hooks
pre-commit install

# Run tests
pytest

# Run with coverage
pytest --cov=pr_review_bot

# Type checking
ty check src/pr_review_bot

# Linting
ruff check src/pr_review_bot
ruff format src/pr_review_bot
```

## Troubleshooting

### Ollama Connection Issues

```
Error: Could not connect to Ollama at http://localhost:11434
```

- Ensure Ollama is running: `ollama serve`
- Check the model is pulled: `ollama list`
- Verify the endpoint in config or `OLLAMA_HOST`

### Large Diffs

For very large PRs, the bot will:
1. Summarize the overall changes first
2. Prioritize high-risk files for detailed analysis
3. Skip low-priority files (lock files, generated code)

You can adjust `review.ignore_patterns` and `review.priorities` in config.

### GitHub API Rate Limits

The bot implements retry with exponential backoff. For heavy usage:
- Use a GitHub App token (higher rate limits)
- Enable persistent memory to cache PR metadata

## License

MIT License - see [LICENSE](LICENSE) for details.
