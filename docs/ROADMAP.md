# Roadmap

Read this first when coming back to the project. The design and the reasons behind it are in
[DESIGN.md](DESIGN.md). Update this file in the same commit as the work it describes.

Last updated: 2026-12-30.

## Where things stand

- **Version:** 0.1.0, on GitHub as `dcode/frugal`, not yet tagged.
- **State:** all five tools work, from unit tests up to the real Goose CLI with a fake model.
  `ask` works from Goose on macOS, command line and Desktop, with a real model and correct
  citations.
- **Tests:** passing, 100% branch coverage. All hooks clean.
- **Next action:** the open checks under "Confirm against the real thing", starting with whether
  the answers of `ask` are now plain and short.

## Done

- [x] Project: uv, hatch, ruff, ty, rumdl, taplo, pre-commit, pytest with branch coverage,
      CI on Linux and macOS, tag releases, Dependabot
- [x] `search`: ripgrep in-process, thinned to a token budget
- [x] `symbol` and `outline`: Python, Terraform, Ansible; Markdown outlines
- [x] `digest`: log condenser for Ansible, Terraform, pytest and anything else; diffs since
      2026-12-30
- [x] `ask`: free models with failover, citations, JSON, images, redaction
- [x] `doctor`, `stats` and `set-key` commands
- [x] Manifests for Agent Plugins 1.1.0, Goose and Claude Code
- [x] CI on GitHub: tests on Linux, macOS and Windows
- [x] Benchmark of symbol lookups (`scripts/bench.py`), results in DESIGN.md

## Confirm against the real thing

Behavior that has automated tests but has never run against the real service, data or
environment. Tick each one when it is checked.

- [x] The real assist API with `uv run frugal-mcp doctor --ping`, on macOS: key found, both models
      answered (2026-12-30). The larger took 10 s and 7.6 s, the smaller 3 s and 3.3 s.
- [x] `ask` with a real model from Goose on macOS (2026-12-30). The first answer was right but
      cited no lines. With the instruction repeated next to the question, the same question got
      six citations, all correct. A log file was also answered correctly.
- [x] Goose Desktop, 2026-12-30: frugal was enabled but its tools were missing at first. Not a
      fault of the server: the extension's path began with `~`, which Goose does not replace. The
      README now says so. When tools are missing, look for "failed to start extension" in
      `~/.local/state/goose/logs`.
- [x] `digest` on a real history in a Goose session (2026-12-30): the agent chose it by itself for
      ten commits, 4,976 lines. It then called `ask` for a list of the commits, probably because
      `digest` named only some of them, without dates. It now lists them all.
- [ ] The same request again: is `digest` enough now, or does the agent still call `ask`?
- [ ] The answers of `ask` should now be plain and short, since the rules follow the question.
- [ ] `ask` with the real models: a file long enough to be read in parts, an image and a
      `json_shape`. Note whether the citations hold up.
- [ ] `ask` with a very long text and a model with a window of about 1M tokens. One request can
      then hold about 630,000 tokens, and has 120 s to start answering. If that fails, lower
      `context_tokens`; if it keeps happening, cap the size of a part in `reader.py`.
- [ ] macOS under an execution allowlist such as Santa: `goose plugin install`, then a `search`.
      It has to allow `uv` and the Python 3.14 it uses; the ripgrep and tree-sitter libraries
      should not matter.
- [x] Goose Desktop: it does not start servers from plugins; added as an extension it works.
      See README.md and DESIGN.md, "Packaging".
- [x] `frugal-mcp set-key` on macOS, and that Goose finds the key once its Python is allowed.
- [ ] macOS: start Goose with a Python that is not allowed yet. All five tools should load, and the
      permission prompt should appear only at the first `ask`.
- [ ] Goose on Windows: install the plugin and run one `search`. The server is tested there in
      CI, Goose is not. Its default shell is `cmd`, so also try a `digest`.
- [ ] After two weeks of use: `uv run frugal-mcp stats`. Remove a tool that does not save.

## Next up

Rough order. Each item is one pull request or one focused commit.

1. Fix what the checks above turn up.
2. Watch [aaif-goose/goose#14656](https://github.com/aaif-goose/goose/issues/14656): Desktop
   leaves out MCP servers from plugins. When it is fixed, follow the TODO comments in README.md
   and DESIGN.md. Not reported yet: a slow answer to Goose's first message makes it drop a
   server.
3. Does the agent choose these tools? Look through a few real Goose sessions for `rg` and `cat`
   calls that should have used them, and adjust the docstrings.
4. `ask` with a URL: fetch the page and have the free model read it. Needs a decision on which
   hosts to allow.

## Later

Ideas with enough shape to keep, not yet scheduled. Move an item to "Next up" when it is
ready to start, and record any design decision in DESIGN.md.

- **More languages in `symbol`:** Go, TypeScript, C and C++ through their tree-sitter grammars.
  One extractor each, plus an entry in `languages.py`.
- **Cache for `ask`:** the same question about unchanged files, answered without a request.
- **`terraform plan` digests:** group resources by action, using the JSON plan.
- **PDFs in `ask`:** extract the text first.
- **Progress messages** while `ask` reads many parts, if Goose Desktop shows them.
- **Windows on ARM:** needs an ARM wheel of `ripgrep-rs`; ask its maintainer.
- **Drop `.goose-plugin/`** when Goose reads `mcp.json` itself.
- **Pair with Serena** for Python, Go and TypeScript refactoring; a Goose recipe could enable it
  only then.

## Open questions

Decisions waiting on information or on the owner. Remove an entry once it is answered, and
record the answer where it belongs (DESIGN.md or the code).

- Is MIT the right license?
- Should there be a tool that runs a command and returns the digest directly? It would save a
  step, but it would bypass Goose's own approval of shell commands.
- Is Python 3.14 too much to ask? The code could support 3.13 with small changes.
