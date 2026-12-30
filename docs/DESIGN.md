# Design

The design record: the problem, the decisions made and the reasons for them. What is done and
what comes next is tracked in [ROADMAP.md](ROADMAP.md).

## Problem Statement

A coding agent pays for everything it reads, and pays again on every later turn, because the
whole conversation is sent each time. Much of what it reads is waste: pages of matches to find
one definition, whole files for one function, hundreds of `ok:` lines from Ansible to find one
failure. At the same time there are models that cost nothing to use, but that cannot call tools
or return structured output, so an agent cannot run on them.

The focus is on Ansible, Terraform and Python in Goose, on the command line and in Goose Desktop.
It has to work on macOS, Linux and Windows, including machines where only approved executables may run.

## Solution

An MCP server with five read-only tools that return less text for the same job. Four are
deterministic and local. The fifth, `ask`, hands long text to the free models and returns only
their answer, with citations that are checked. It is packaged as an Agent Plugin and adapted to
what Goose really reads.

## User Stories

1. As an agent, I want matches from every file within a budget, so that one busy file does not
   push the others out.
2. As an agent, I want to know where `aws_eks_cluster.this` is used, and in which blocks, so that
   I can judge a change without opening each file.
3. As an agent, I want the exact source of one function, so that I can edit it without reading
   the file around it.
4. As an agent, I want the failing task of an Ansible run, so that 2,000 lines of output cost me
   200 tokens.
5. As an agent, I want a question answered from a long document or a screenshot, so that I never
   have to read it.
6. As the user, I want to see what was saved, so that I can remove the plugin if it does not pay.

## Implementation Decisions

### Overall shape

| Module | Responsibility |
|---|---|
| `tools.py`, `server.py` | MCP definitions only: names, parameters, docstrings, errors |
| `ripgrep.py` | The one place that knows the ripgrep library |
| `search.py`, `digest.py` | One tool each: find, choose what fits, render |
| `diff.py` | The part of `digest` that reads diffs |
| `symbols/` | An extractor per language, `languages.py` to register them, index, references, views |
| `assist/` | Chat client, document collection, redaction, and the `ask` logic |
| `files.py` | Reading text the same way on every system |
| `workspace.py` | Which project the agent is in, and paths relative to it |
| `budget.py`, `report.py`, `ledger.py` | Token estimates, what a tool returns, what was saved |
| `config.py`, `cli.py` | Settings, the API key, and the commands |

A new language is an extractor plus one entry in `languages.py`. A new assist backend implements
the `ChatClient` protocol.

### Output

- **Every tool has a token budget**, 1,500 by default, and says what it left out and how to get
  it. Detail is reduced in steps: `search` shows fewer lines per file and then only files;
  `symbol` drops the enclosing names, then the line numbers.
- **Plain text, not structured output.** The project's convention is to return pydantic models,
  but MCP then sends each result twice, as text and as JSON, and field names cost tokens on every
  row. This is a deliberate exception.
- **Correct mistakes that would cost a turn.** An invalid regex is searched as plain text, a
  search without results is repeated ignoring case, an unknown symbol gets suggestions. The
  output always says so.
- **Definitions are part of the cost.** They are sent with every request, so a test limits them
  to 900 tokens. That is why there are five tools and no skill, hook or prompt.

### Ripgrep

`ripgrep-rs`, a binding of ripgrep's own Rust crates, runs inside the Python process. Options
that were tried on Python 3.14 in December 2026:

| Option | Result |
|---|---|
| `ripgrep-python` 0.1.0 | Crashes on 3.14. On 3.13, globs find nothing and context is ignored |
| `python-ripgrep` 0.0.9 | Crashes on 3.14 (declares `<3.13`). Works well on 3.12 |
| `ripgrep-rs` 0.5.2 | Works on 3.14; same matches as `rg` for five patterns over three repositories |
| `rg` as a subprocess | Works, but needs an executable that a managed machine may block |

It is maintained by one person and young (first release January 2026), so `ripgrep.py` hides it
completely; `rg --json` could take its place there. Releases carry build attestations from its
GitHub repository.

Two of ripgrep's own behaviors are changed for agents. A glob overrides `.gitignore`, so
`-g '*.py'` finds an ignored `local_settings.py`; results are filtered to undo that. A glob with
a slash is anchored to the current directory; here it matches at any depth. Hidden files are
searched, because CI settings live there.

### Symbols

- **tree-sitter for Python and Terraform, PyYAML for Ansible, no ctags.** Universal Ctags finds
  only play names in Ansible, and builds often lack Terraform. It is also an executable, and
  macOS ships an incompatible one.
- **References are matched by name**, written the way each language refers to a symbol
  (`var.x`, `module.m.x`, `notify: x`). Comments and strings are left out. Two methods with the
  same name are not told apart, and the output says "matched by name". That is the price of
  needing no language server.
- **No index on disk.** Files are cached in memory by modification time. The first lookup in a
  repository takes under 0.2 s and later ones about 0.03 s, so there is nothing to gain.

### Does looking up symbols pay off?

Measured with `scripts/bench.py` on 60 random definitions and 60 files per repository. Totals,
in estimated tokens:

| Repository | Uses, against `rg <name>` | Source, against the whole file | Outline, against the file |
|---|---|---|---|
| terraform-aws-eks | 13k against 312k | 5k against 314k | 26k against 143k |
| flask | 8k against 107k | 9k against 352k | 16k against 105k |
| ansible-for-devops | 5k against 8k | 9k against 83k | 5k against 18k |

Yes for Terraform and Python, mostly because common names are expensive to grep. For finding uses
in small Ansible files, no: the median lookup was 56 tokens against 47 for `rg`. Reading one
definition instead of the file pays off everywhere. These are upper bounds: a careful agent
would grep for `var.name` or read part of a file.

### Serena

[Serena](https://github.com/oraios/serena) offers symbol lookup through language servers. It was
tried at 2.1.1 on the flask repository:

- **Better at:** true references, renames and other refactoring, in many languages.
- **Cost:** about 1,000 tokens of definitions plus 2,300 of instructions that it asks the agent
  to read first. The uses of `url_for` took about 4,300 tokens, with a snippet for each; `symbol`
  takes about 600 without snippets.
- **Ansible:** no symbols. Serena's own test for it is marked as an expected failure, because the
  Ansible language server does not provide them.
- **Language servers are separate executables**, which a managed machine may block.
- It reports usage to its makers at startup, unless `SERENA_USAGE_REPORTING=false` is set.

It complements this project rather than replacing it. Enable it for a Python, Go or TypeScript
refactoring; leave it off otherwise.

### Assist models

- **Only streaming chat is assumed.** For structured answers the prompt shows the wanted shape,
  and JSON is taken from the last fenced block. Invalid JSON gets one retry, and then the text is
  returned, labeled.
- **Models are tried in order**, twice, because free models are often busy. A rejected key stops
  at once.
- **Lines are numbered** in the prompt, so that answers can cite `file:line`. Citations of files
  or lines that do not exist are reported to the agent; the tool description also tells it to
  check. A citation that exists can still be wrong. An answer without any is marked.
- **The rules follow the question**, after the documents. With a real service, rules in the system
  message alone had no visible effect: no citations, and headings, emoji and a preamble in spite of
  "be terse". Either the model forgets them or the service replaces the message.
- **Files outside the project get short names** in the prompt, because each citation repeats them.
- **Long text is read in parts**, side by side, and the notes are combined in a last request. The
  size of a part comes from the smallest configured context window.
- **Time limit of 270 s**, just under the 300 s after which Goose gives up.
- **The API key is looked up on the first `ask`**, in a thread, not when the server starts. The
  macOS keychain can stop to ask the user for permission. Goose gives a server a few seconds to
  answer its first message, then sends another; a late answer to the first one makes it drop the
  extension (`conflict initialized response id: expected 1, got 0`), and with it the four tools
  that need no key. If the user does not respond within 60 s, `ask` says what to do. A rejected
  key is forgotten, so a corrected one works without a restart.
- **Credentials:** files known to hold secrets are refused and recognizable credentials are
  redacted. Line numbers stay the same.

### Digest

Rules, not a model: a digest must never invent or lose an error. Lines are grouped when they
differ only in numbers or times (errors only if they are identical), then chosen in order: the
summary and the end, errors with their heading and details, warnings, then everything else.
Commands are not run by the plugin; the agent redirects their output to a file, so that Goose's
own approval of commands still applies.

**Diffs** are recognized by how they start, so the agent needs no other tool or option. Anything
that cannot be read with certainty, such as `--word-diff`, is treated as a log. The result names
the files with their counts and their place in the diff, then shows changed lines without the
unchanged ones around them:

- **Hunks are read by the lengths in their headings.** A removed SQL comment prints as
  `--- comment`, just like the start of a file.
- **What says the most comes first:** program files before tests and examples, those before
  documentation, and lock files and deleted files last. In a file, the biggest change comes
  first; in a long change, the lines that define something. In file order, the budget went to CI
  settings and imports.
- **Shown once or only counted:** the same change in many files, and changes of only whitespace.
- **Every commit of a log is listed** with its hash, date, subject, counts and place, and up to two
  thirds of the budget go to that list. The first version went by importance alone, so of ten
  commits in other projects it named five to ten, and no dates. An agent asked to review the
  last ten called `ask` as well, probably for that reason.
  What is left is shared: one file and one change of each commit come before the rest.

File names and line counts were compared with `git diff --numstat` for 1,190 commits of Flask, a
Terraform module, an Ansible role and this project (3,760 file changes): no differences. Diffs
over 1,500 tokens shrank to about 30% of what Goose would have shown.

### Packaging

- **Agent Plugins 1.1.0** is the reference format: `plugin.json` and `mcp.json`, checked against
  the official schemas in the tests.
- **Goose does not read `mcp.json`.** Goose 1.64 follows the older Open Plugins layout: it looks
  for `.goose-plugin/plugin.json` first, and accepts `mcpServers` inside it. It replaces
  `${PLUGIN_ROOT}` but not `${PLUGIN_DATA}`, so there the virtual environment is created in the
  plugin's directory. Drop this file when Goose reads `mcp.json`.
- **Goose Desktop needs an extension, not the plugin.** For a new session it sends the extensions
  enabled in `config.yaml`, and Goose takes such a list as the whole session, so servers from
  plugins are left out (`selectedExtensionConfigs` in `ui/desktop/src/sessions.ts`, and
  `goose/src/acp/server.rs`). Reported as
  [aaif-goose/goose#14656](https://github.com/aaif-goose/goose/issues/14656). The extension runs
  the plugin's own directory, so that there is one copy to update and one Python for the keychain
  to trust.
  <!-- TODO: remove this item when Goose Desktop starts MCP servers from plugins:
  https://github.com/aaif-goose/goose/issues/14656 -->
- **Claude Code** has its own manifest and variable name, in `.claude-plugin/`.
- **No hooks.** In Goose a hook can block a call but not change its output, so it cannot save
  tokens.
- **The working directory** comes from the `agent-working-dir` metadata that Goose adds to each
  call, then `FRUGAL_MCP_WORKSPACE`, then the server's own directory.

### Windows

Nothing here depends on a Unix shell, but three things needed care. Python 3.14 reads text in the
system's encoding, which is not UTF-8 on Windows, so all reading goes through `files.py`. Windows
PowerShell writes redirected output as UTF-16, so that counts as text. Paths are shown with
forward slashes, because backslashes are doubled in JSON.

### Token estimates

3.6 characters per token, measured with the `o200k_base` tokenizer: YAML 3.7, Markdown 3.6,
Python 4.4, Terraform 4.5, `rg` output 3.7. Using the low end overstates sizes slightly, which
is the safe direction for a budget. Savings are compared with a file or log cut at 50 KB, because
Goose's shell cuts it there anyway.

### Tooling and code style

- Python 3.14+, uv for environments, hatchling build with the version read from `__version__`.
- Async for all I/O, Google-style docstrings, strict annotations throughout.
- ruff (lint and format, including the `S` security and `PT` pytest rules), ty (warnings are
  errors), rumdl (Markdown), taplo (TOML), all through pre-commit.
- GitHub Actions: pre-commit job, tests on Linux, macOS and Windows, and a build job that installs the
  wheel into a clean environment. A `v*` tag publishes a GitHub release.

## Testing Decisions

- Tests use the real ripgrep engine and parsers on small sample projects, and a fake chat API on
  `httpx.MockTransport`. Nothing contacts a real service.
- Every tool is tested through an MCP client, with the metadata that Goose sends.
- Branch coverage is held at 100%.
- What can only be checked by hand is in ROADMAP.md under "Confirm against the real thing".

## Out of Scope

- **Editing files and running commands.** Goose does both, with its own approval rules.
- **True references.** That takes a language server; see Serena above.
- **Publishing to PyPI.** Installing from the git repository is enough.
