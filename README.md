# frugal-mcp

Local tools that let a coding agent find, read and digest things for fewer tokens. Built for
[Goose](https://github.com/aaif-goose/goose) (CLI and Desktop) and packaged as an
[Agent Plugin](https://agent-plugins.org/), so other hosts can use it too.

| Tool | What the agent gets | Instead of |
|---|---|---|
| `search` | ripgrep matches grouped by file and thinned evenly to a token budget | Pages of `rg` output |
| `symbol` | Where a Python, Terraform or Ansible name is defined, and every use of it, or its exact source | Grepping for a name, then reading whole files |
| `outline` | What a file or directory defines, with line ranges | Reading a file to see what is in it |
| `digest` | The errors, summary and one line of each kind from a log, or the main changes in a diff, with line numbers | Raw output of Ansible, Terraform, a test run or `git diff` |
| `ask` | An answer from a free model that read the files or images, with citations | Reading a lot of text itself |

All five cost about 830 tokens of definitions per request. Nothing starts another program:
ripgrep and the parsers are libraries loaded into Python, so this also works on machines where
only approved executables may run (for example under Santa on macOS). It needs
[uv](https://docs.astral.sh/uv/) and Python 3.14, which uv can install.

## Install in Goose

```bash
goose plugin install https://github.com/dcode/frugal
```

Then start the installed copy once by hand, so that uv installs its dependencies. Goose drops a
server that takes more than a few seconds to answer, which a first start on a slow network can.

```bash
uv run --project ~/.agents/plugins/frugal frugal-mcp doctor
```

The next session has the tools, named `frugal_tools__search` and so on. Update with
`goose plugin update frugal`.

### Goose Desktop

<!-- TODO: remove this section when Goose Desktop starts MCP servers from plugins:
https://github.com/aaif-goose/goose/issues/14656 -->

Desktop does not start the MCP servers of plugins once any extension is enabled in its settings
([reported](https://github.com/aaif-goose/goose/issues/14656), seen in 1.64); it only
uses their skills and hooks. Until that is fixed, add the installed copy as an extension:
Extensions, Add custom extension, type STDIO, with your own home directory in this command:

```text
uv run --quiet --frozen --no-dev --project /Users/you/.agents/plugins/frugal frugal-mcp serve
```

Write the path out in full. Goose starts servers without a shell, so `~` is not replaced and the
server does not start. After correcting a path, start a new session: the old one keeps the old
setting.

The command line reads the same extension list and would now load frugal twice, at about 830
tokens per request. Turn the plugin's own copy off in `~/.config/goose/settings.json`:

```json
{ "disabledPlugins": ["frugal"] }
```

`goose plugin update frugal` still updates it. The tools are then named `frugal__search` and so on.

## Set up the free models

`ask` appears once there are models to ask. Any OpenAI-compatible chat API works; the models
need neither tools nor structured output.

```bash
mkdir -p ~/.config/frugal-mcp
cp ~/.agents/plugins/frugal/config.example.toml ~/.config/frugal-mcp/config.toml
```

Edit `base_url` and the model names, then provide the API key in one of two ways:

- In the system keychain, with the command below. Use this with Goose Desktop on macOS, which
  does not see variables from your shell.
- In `FRUGAL_MCP_API_KEY`. Use this on servers without a keychain.

```bash
uv run --project ~/.agents/plugins/frugal frugal-mcp set-key
```

Then check that each model answers:

```bash
uv run --project ~/.agents/plugins/frugal frugal-mcp doctor --ping
```

**On macOS, use the installed copy for this, as above, not a clone.** The keychain trusts the
Python executable that saved the key, and a clone may run on another one. When a different Python
reads the key, macOS asks for permission: choose Always Allow. `doctor` shows which Python it
runs on.

**What is sent:** only what the agent passes to `ask`, and only to `base_url`. Files that exist to
hold secrets (`.env`, private keys, Terraform state) are refused, and values that look like
credentials are redacted first. That is a safety net, not a guarantee: do not point `ask` at a
service that may not see your code.

## Windows

The server works on Windows x64: the tests run there in CI, including one that starts the server
as an agent host does. Goose itself has not been tried with it on Windows. Things to know:

- Settings are in the same place, `%USERPROFILE%\.config\frugal-mcp\config.toml`, and
  `frugal-mcp set-key` uses the Windows Credential Manager.

- On Windows for ARM, use an x64 Python: `ripgrep-rs` has no ARM wheel, so uv would try to
  compile it.

## Is it worth it?

```bash
uv run frugal-mcp stats
```

shows, per tool, the tokens returned against an estimate of the plain alternative. Only sizes are
recorded, in `~/.local/state/frugal-mcp/usage.jsonl`. [docs/DESIGN.md](docs/DESIGN.md) has
measurements on public repositories, including the cases where it does not help.

## Other agents

| Host | How |
|---|---|
| Hosts that read Agent Plugins | Point them at this repository (`plugin.json`, `mcp.json`) |
| Claude Code | `/plugin install frugal --marketplace dcode/frugal` |
| Anything with MCP over stdio | Run the `uvx` command above |

Relative paths are resolved against the directory that Goose sends with each call. Other hosts
normally start the server in the project directory. If yours does not, set
`FRUGAL_MCP_WORKSPACE` to the project.

## Design and roadmap

[docs/DESIGN.md](docs/DESIGN.md) records the design: the problem, the decisions made and the
reasons for them. [docs/ROADMAP.md](docs/ROADMAP.md) tracks what is done, what still needs
checking, and what comes next.

## Development

Install the git hooks once after cloning:

```bash
uv run pre-commit install
```

The hooks lint and format Python (ruff), Markdown (rumdl) and TOML (taplo), and type-check
with ty. To run everything by hand:

```bash
uv run pre-commit run --all-files
```

```bash
uv run pytest
```

### Continuous integration

GitHub Actions runs on every pull request and on every push to `main`:

| Job | What it does |
|---|---|
| Lint, format and type-check | All pre-commit hooks: ruff, rumdl, taplo and ty |
| Test | The test suite with the coverage threshold, on Linux, macOS and Windows |
| Build | Builds the sdist and wheel, installs the wheel into a clean environment, and uploads both as an artifact |

Dependabot opens weekly pull requests for GitHub Actions and Python dependency updates.

### Releasing

1. Bump the version: `hatch version minor` (or `patch`, `major`). Set the same version in
   `plugin.json`, `.goose-plugin/plugin.json` and `.claude-plugin/plugin.json` (a test compares
   them), then commit.

2. Tag that commit with the same version, prefixed with `v`, and push the tag:

   ```bash
   git tag v0.2.0 && git push origin v0.2.0
   ```

The release workflow checks that the tag matches `__version__`, runs the full CI suite, and
publishes a GitHub release with the sdist and wheel attached and generated release notes. It
does not publish to PyPI.

### With hatch

The same checks are available as [hatch](https://hatch.pypa.io/) commands, which manage their
own environments:

| Command | What it runs |
|---|---|
| `hatch test` | The test suite with branch coverage and the 100% threshold |
| `hatch test -k name --no-cov` | A subset of tests, without the coverage threshold |
| `hatch fmt` | ruff lint (with fixes) and format, using this project's settings |
| `hatch fmt --check` | The same, reporting only |
| `hatch run types` | ty type check |
| `hatch run hooks` | Every pre-commit hook on all files |
| `hatch run check` | Hooks, then tests |
| `hatch build` | Build the sdist and wheel into `dist/` |

Tool settings live in `pyproject.toml`, except taplo's, which it only reads from
`.taplo.toml`.
