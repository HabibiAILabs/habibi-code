# Habibi Code

Habibi is a terminal coding agent written in [Blood](https://github.com/anomalyco/blood).
Use your ChatGPT plan, Claude, or a local Ollama model. The editor stays live
while the agent streams a reply, runs tools or waits for your approval.

## Install or upgrade

```sh
curl -fsSL https://habibiailabs.github.io/habibi-code/install.sh | sh
habibi login chatgpt
habibi --provider chatgpt
```

Allow **Use your ChatGPT plan** in the browser. `habibi models chatgpt` lists
the models available to the selected account. See [providers](docs/providers.md)
for named profiles, consent, Claude and Ollama.

The [installer](scripts/install.sh) verifies the release checksum, runs a version
check and replaces `~/.local/bin/habibi`. Add that directory to `PATH`. Set
`HABIBI_INSTALL_DIR` to install elsewhere, or download a [release archive](https://github.com/HabibiAILabs/habibi-code/releases/latest).

| Platform | Requirements |
| --- | --- |
| Linux x86-64 or ARM64 | glibc, libcurl 7.85+ with TLS and OpenSSL 3. Release builds use Ubuntu 24.04. |
| macOS on Apple Silicon | macOS 15 or newer. Uses system libraries. Builds are not notarized. |

## Moving to v0.11.0

The standard `habibi` command now runs the Blood implementation. No variant flag
is needed. If you tried `habibi-blood`, change your command to `habibi`; the
installer leaves the separate executable in place.

- Existing Blood ChatGPT profiles work immediately. If you used the Rust Codex
  login, sign in once with `habibi login chatgpt`. The old tokens are untouched.
- `/resume` finds JSONL sessions in both `habibi/sessions` and
  `habibi-blood/sessions`. Use `habibi --resume FILE.jsonl` for a specific file.
- Blood preferences take precedence. With no Blood settings, Habibi reads your
  private Rust model and interface preferences. Automatic approval requires
  fresh confirmation when migrating from Rust.
- Claude credentials and MCP configuration carry over. Run `habibi mcp login NAME`
  again for OAuth servers previously authorized through Rust.
- For Intel Macs or the archived `libhabibi` API, see [v0.10.0](https://github.com/HabibiAILabs/habibi-code/tree/v0.10.0).
  To pin that CLI, use `HABIBI_VERSION=v0.10.0 sh` after the installer pipe.

## Working in the terminal

| Action | Keys or command |
| --- | --- |
| Submit a prompt or steer the active run | Enter |
| Queue a separate follow-up | Alt-Enter |
| Insert a newline | Ctrl-J or Ctrl-Enter |
| Inspect a tool request, approve once or deny | F2, Ctrl-Y or Ctrl-N |
| Stop a run or dismiss a dialog | Esc |
| Clear the draft, then cancel or quit | Ctrl-C |
| Browse commands and skills | `/`, arrows, Tab |
| Change model or preferences | `/model`, `/settings` |
| Review context, tool calls and child results | `/inspect` |
| Manage servers or private values | `/mcp`, `/secret` |

**Tools run with your user permissions.** Configured MCP programs can start on
the first prompt, before a tool approval. Use `--no-mcp` to disable them. Shell
commands are unsandboxed. `--yolo` approves all calls, including code-mode
children. Journals may contain code, prompts, images and tool output.

For scripts, `habibi -p 'Summarize this project'` streams the reply and
denies tool calls by default. Use [JSON Lines RPC](docs/rpc.md) for interactive
approval, steering or cancellation from another application.

## Build and test

Use Blood 0.0.21, Python 3, Clang, `ar` and the development headers for the
platform libraries above. On macOS, install the Xcode Command Line Tools.

```sh
cd blood
python3 quickjs.py
blood check --all-errors
blood test
blood lint
BLOOD_CPU=generic blood build --release -o habibi
./habibi --version
python3 check.py
```

The [terminal guide](blood/README.md) covers test dependencies, keyboard
shortcuts, sessions and configuration. `quickjs.py` verifies the pinned source
archive and compiles the C engine. Building Habibi requires neither Cargo nor
a JavaScript runtime.

[`main.blood`](blood/main.blood) wires services to concrete layers.
The [agent loop](blood/agent.blood) depends on `Ai`, `ToolHost`, `CodeMode`
and `RunEvents`. This keeps provider transport, terminal rendering and tool
execution replaceable in [tests](blood/agent_tests.blood). Every child call
from embedded JavaScript passes through the same approval policy.

Further reading: [MCP subscriptions](docs/mcp-2026-07-28.md) ·
[Blender adapter](docs/blender-mcp.md) · [Rich previews](docs/rich-output.md) ·
[Release process](docs/releasing.md) · [Release notes](RELEASE_NOTES.md).

Habibi was inspired by [Pi](https://github.com/earendil-works/pi).
Private secret workflows draw on [pi-secure](https://github.com/moejay/pi-secure)
([license](docs/pi-secure-LICENSE)). See also the [QuickJS license](blood/QuickJS-LICENSE).
