cuda_lint_rumdl - Linter for CudaLint plugin.

2026-11-28--19:45:24

It adds support for Markdown linting and formatting in CudaText using `rumdl`.

`rumdl` must be available in your system PATH or placed in the `tools/rumdl` folder (for portable use) inside the CudaText profile/application directory.

`rumdl` is a fast Markdown linter and formatter:
https://github.com/rvben/rumdl

Installation examples:
- Windows: Download `rumdl.exe` from the GitHub releases page and place it in `tools/rumdl` inside your CudaText profile directory.
- Linux: `curl -LsSf https://github.com/rvben/rumdl/blob/main/scripts/rumdl-action.sh | sh`
- macOS: `brew install rumdl`

Plugin menu commands:
- Show configuration: `Options > Plugins > Rumdl > Show effective Config`
- Fix current file: `Plugins > Rumdl > Fix current file`
- Format current file: `Plugins > Rumdl > Format current file`
- Format preview (diff): `Plugins > Rumdl > Format preview (diff)`
- Check directory: `Plugins > Rumdl > Check directory`
- Check directory (fix): `Plugins > Rumdl > Check directory (fix)`
- Show version: `Plugins > Rumdl > Show version`
- Help: `Plugins > Rumdl > Help`

To customize rules, create `settings/rumdl.toml` in the CudaText user profile directory:

```toml
# rumdl configuration file

# Global configuration options
[global]
include = [
    "docs/**/*.md",
    "README.md"
]
# Exclude rule documentation files (contain intentional violations as examples)
exclude = [
    "docs/md*.md",
    "**/flavors/*.md",
    "docs/inline-configuration.md",
    "docs/markdownlint-comparison.md"
]
# Globally disable specific rules
disable = ["MD033"]
respect-gitignore = true

[MD013]
line-length = 200
code-blocks = true
tables = false
headings = true
reflow = true

[MD029]
style = "ordered"

[MD046]
# Code block style
style = "fenced"

[MD048]
# Code fence style
style = "backtick"

[MD049]
# Emphasis style (* or _)
style = "asterisk"

[MD050]
# Strong emphasis style (** or __)
style = "asterisk"

[MD051]
anchor-style = "github"

[MD055]
# Table pipe style (leading_and_trailing or no_leading_or_trailing)
style = "leading_and_trailing"

[MD060]
enabled = true
style = "aligned"

# Per-file flavor configuration
[per-file-flavor]
"docs/**/*.md" = "mkdocs"
```

rumdl also automatically reads pyproject.toml or rumdl.toml from your project directory. When enable or disable rules are configured in `settings/rumdl.toml`, the plugin passes them as `--enable` and `--disable` command-line options.

Author: ashed, https://github.com/ashed

License: MIT
