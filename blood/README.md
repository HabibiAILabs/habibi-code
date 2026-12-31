# Habibi · terminal guide

Habibi is a terminal coding agent written in Blood. Ollama, ChatGPT and Claude
share one agent loop, approval policy, tool host and journal format. The native
providers run in the `habibi` process. Ollama needs a running model server.

## Install on Linux or Apple Silicon

The [release archives](https://github.com/HabibiAILabs/habibi-code/releases/latest)
support x86-64 and ARM64 Linux with glibc, `libcurl.so.4` and `libcrypto.so.3`
(built on Ubuntu 24.04), and macOS 15+ on Apple Silicon. macOS builds use system
libraries and are not notarized. The installer checks the archive checksum and
tests the new executable before replacing `~/.local/bin/habibi`.

```sh
curl -fsSL https://habibiailabs.github.io/habibi-code/install.sh | sh
habibi login chatgpt
habibi --provider chatgpt
```

Review the [installer](https://habibiailabs.github.io/habibi-code/install.sh)
before running it. Repeat the install command to upgrade. `HABIBI_INSTALL_DIR`
selects an absolute destination. `HABIBI_VERSION=v0.10.0` pins the last Rust
version, including Intel Mac support. If you previously installed the separate
`habibi-blood`, use `habibi` from now on. Its existing ChatGPT profiles, MCP
grants and preferences are picked up automatically.

## Build and run from source

Use [Blood 0.0.21](https://github.com/anomalyco/blood/releases/tag/v0.0.21),
Python 3, Clang and `ar`. On Linux, install development files for libcurl
(7.85 or newer, with TLS) and OpenSSL (3 or newer). On macOS, install the Xcode
Command Line Tools. From the repository root:

```sh
cd blood
python3 quickjs.py
blood check
blood test
BLOOD_CPU=generic blood build --release -o habibi
./habibi --help
```

`quickjs.py` builds the embedded QuickJS engine into `.deps/`. It uses a cached
`rquickjs-sys-0.14.0.crate` if available, otherwise downloads that archive from
crates.io. It checks the pinned SHA-256 before compiling the C sources. See
`QuickJS-LICENSE`. Neither Rust nor a separate JavaScript runtime is required to
build or run the agent. Signature verification uses libcrypto on Linux and
Security.framework on macOS.

```sh
./habibi models ollama
./habibi --provider ollama --model qwen3:8b --cwd /path/to/project
./habibi --ephemeral --no-mcp -p 'Explain how to implement a ring buffer'
./habibi login chatgpt
./habibi models chatgpt
./habibi --provider chatgpt --session work.jsonl
./habibi --resume work.jsonl
./habibi login claude
./habibi --provider claude
```

The initial default is Ollama at `http://127.0.0.1:11434`. Select a different
server with `--ollama-url URL` or `OLLAMA_HOST` (include `http://` or `https://`).
Use a trusted server: it receives the conversation, tool definitions and tool
results. `models ollama` queries that server. `models claude` shows bundled IDs.
Claude login reuses credentials under `$XDG_CONFIG_HOME/habibi/auth`.
`logout claude` removes that local login. HTTPS uses libcurl
certificate verification; an absolute `SSL_CERT_FILE` selects a custom CA bundle.

## Sign in with ChatGPT

Run `habibi login chatgpt` outside the TUI. Habibi opens your system browser on
macOS and supported Linux desktops and prints a link you can open manually.
Set `HABIBI_NO_BROWSER=1` to open the link yourself.
Choose the account and workspace you want, then allow **Use your ChatGPT plan**
to run models. The browser returns to `127.0.0.1` on a temporary port. If the
callback fails, paste the full callback URL only into the waiting terminal's
private prompt. Esc cancels. Keep sign-in links and callbacks private.

**Sign in once if you used the Rust client's `login codex`.** Habibi registers
itself using OpenAI's [open-source flow](https://developers.openai.com/siwc/token-sharing-open-source/sign-in).
`openai` and `codex` are aliases for `chatgpt`. Existing journals retain the
`codex` provider key. Blood leaves the old Rust and Codex logins untouched.

| Command | Effect |
| --- | --- |
| `habibi accounts chatgpt` | List profiles and plan permissions. `*` marks the active profile. |
| `habibi login chatgpt work` | Register a new profile named `work` or sign back in to that profile. |
| `habibi login chatgpt --consent` | Ask again for plan usage on the active profile after a decline. |
| `habibi logout chatgpt [PROFILE]` | Attempt remote revocation, then clear that profile's local tokens. |

The initial profile is `default`. A successful sign-in selects the profile for
new runs. Restart any open ChatGPT session after switching profiles. Blood stores
the stable host ID, registrations and tokens in a private, atomically replaced
`$XDG_CONFIG_HOME/habibi-blood/auth/chatgpt.json` (`~/.config` by default). It
validates OpenAI's signed ID token and keeps registrations across logout. If
revocation fails, disconnect the app in ChatGPT Settings → Security and login.

Identity-only sign-in leaves model access disabled. With permission, `models chatgpt`
and `/model` show the account's available models in server order. New sessions
use the saved model if available, otherwise the first listed model. Inference
uses the [public Responses API](https://developers.openai.com/siwc/token-sharing-open-source/models-and-inference)
with streaming and `store: false`. Requests count toward the selected plan.
[Manage usage and app limits](https://chatgpt.com/settings/usage).

## Approvals and tools

**Tools and configured MCP programs run with your user privileges.** Use trusted
workspaces and review every request. In the terminal, Ctrl-Y approves once,
Ctrl-N denies and Esc stops. F2 opens the scrollable argument inspector, where
`y` and `n` also decide. Plain `y` and `n` in the composer only edit the draft.
The inspector marks truncation at 24 KiB. Plain `-p` and piped input deny tools automatically.
`--rpc` asks the controlling client. `--yolo` explicitly skips approval for this
process, including nested calls. In `/settings`, select Tool permissions and
press Space to switch between Ask and YOLO. Enabling YOLO requires a second
Enter. This saves automatic approval for future interactive sessions in **all
directories** unless the session is ephemeral. A resumed journal can restore
YOLO only if the private Blood defaults also authorize it. Headless runs
still require `--yolo` for automatic approval.
Cancellation discards the unfinished conversation turn. Files, commands and
other external effects can remain.

- `read`, `write` and `edit` use relative workspace paths. Text reads are
  numbered, with `offset` starting at 1 and `limit` defaulting to 200 (max 5000).
  Files are limited to 2 MiB. Edits require a unique match. An approved image
  read attaches PNG, JPEG, GIF or WebP data. Ollama checks model vision support.
- `bash` starts a process group with a 120-second deadline, retaining 64 KiB per
  output stream. Processes that leave the group can survive cancellation.
- `codemode` runs an async JavaScript body in embedded QuickJS. It exposes
  `tools`, `text`, `console`, `searchTools` and `describeTool`. The VM has no
  direct filesystem, network, import or process APIs. The agent authorizes and
  audits each child separately. `Promise.all` can run up to eight queued shell
  commands together; other tool operations run serially. Await dependent calls.
  Limits: 64 MiB VM memory, 64 KiB source and output, 64 child calls, a one-second
  VM execution slice and a 120-second VM lifetime checked at each step. Host
  operations and approval waits have separate lifetimes. Use `--no-codemode`
  to disable it throughout the process.
- `request_secret`, `capture_secret`, `secure_exec` and `show_secret` use a
  session-local memory store. `/secret list`, `/secret clear [NAME]` and
  `/secret show NAME` manage it. Reveal and clipboard copy require confirmation
   in a local terminal. Copy uses `pbcopy`, `wl-copy` or `xclip`. Never paste credentials
  into chat or shell command text. Exact-value redaction covers `secure_exec`
  output, including overlaps. A command can still transform, save or transmit
  values. The store clears on session switch or process exit.

## Terminal and sessions

Use `/help` for commands, `/status` for the journal and control socket, and
`/inspect` for the current context, archived tool results and child audits.

| Keys | Action |
| --- | --- |
| Enter | Submit while idle. During a run, steer the next model request. |
| Alt-Enter | Queue a separate follow-up after the current run succeeds. |
| Ctrl-Enter or Ctrl-J | Insert a newline. Use Ctrl-J on terminals without enhanced key reporting. |
| Esc | Interrupt the run and discard queued prompts, or dismiss the current dialog. |
| Ctrl-C | Clear the draft first. With an empty composer, cancel a run or quit while idle. |
| Up/Down or Ctrl-P/N | Recall up to 100 submissions. Down past the newest restores the draft and cursor. Ctrl-N denies a pending approval. |
| Left/Right or Ctrl-B/F | Move one character. Add Ctrl or Alt to arrow keys, or use Alt-B/F, to move by word. |
| Home/End or Ctrl-A/E | Move to the current line's start/end. |
| Ctrl-D / Ctrl-H | Delete forward / backspace. Ctrl-D never quits the composer. |
| Ctrl-W / Alt-D | Delete the previous / next word. Ctrl or Alt with Backspace/Delete also works. |
| Ctrl-K / Ctrl-U | Delete to line end (or join lines) / clear the entire draft. |
| PgUp/PgDn or mouse wheel | Scroll the transcript in place. Scroll back to the bottom to follow streaming output. Shift-drag usually enables terminal selection. |

The composer wraps to six visible lines and preserves multiline paste. Typing
continues during streaming and approvals. Each queue holds 32 messages; a full
queue leaves the draft intact. Steering takes priority. Ctrl-T and Ctrl-G remain
available as shortcuts for steering and follow-ups. `/quit` and `/exit` require idle.

- Type `/` to show up to five commands and skills. Choose with Up/Down and accept
  with Tab. Enter completes a partial match or submits an exact match. Esc dismisses
  suggestions when idle. `/rev` also finds a `review` skill.
- `/inspect` opens a snapshot of context and tool calls. Tab, Left/Right or 1/2
  switches tabs. Use Up/Down or j/k, `/` to search, `c` to clear the filter, `a`
  for all calls, PgUp/PgDn to read details, and Esc or q to close.
- `/secret` opens the private browser. Use Up/Down or j/k, Enter to open,
  `r` to reveal, `c` to copy and `d` to forget a name. Confirm with y.
  A secure subprocess holds the vault until redaction completes. Stop it before
  browsing secrets. Private reveal and input dialogs wait for local input.
- `/image PATH` previews locally in a Kitty graphics terminal; `/send PATH`
  submits a PNG to the provider. JPEG, GIF and WebP conversion requires ImageMagick
  in `/usr/bin` on Linux or Homebrew's `magick` on macOS. `/preview` or a thumbnail click opens the viewer. Left/Right selects
  a preview, Tab or s switches to source, c copies source, Esc or F4 closes. Markdown images
  and static `html-render` blocks can appear inline. HTML previews use a filtered
  subset, restrictive CSP and Chrome or Chromium with a temporary profile.
  Install the browser in `/Applications` on macOS or `/usr/bin` on Linux.
- `/models` lists models. `/model` opens a picker: Ctrl-N/P cycles models,
  Ctrl-D restores the provider default, Ctrl-U clears the field. Custom IDs work.
  `/settings` edits limits and preferences. Tab, Shift-Tab and Up/Down move
  between fields. Space or Left/Right toggles a switch. Enter saves, Esc discards.
  Changes during a run apply before the next follow-up. Inline forms also work:
  `/model NAME`, `/settings turns 12`, `/settings context 1048576`,
  `/settings compact 80`, `/settings codemode off`, `/settings status-ram off`.
  Zero turns means unlimited; zero compact percentage disables automatic
  compaction. `/compact` requests a tool-free summary and replaces active
  history only after committing a smaller summary. Automatic checks occur
  between prompts. Byte sizes are estimates.
- `/skills` shows discovered skills. `/skill:NAME TASK` asks the model to request
  `load_skill`. Discovery scans `~/.agents` and `.agents`, including their
  `skills/` subdirectories. `--skill-dir DIR` is repeatable and replaces the
  defaults. `/settings skill-dirs ["~/.agents",".agents"]` rescans. Approved
  skill snapshots survive compaction. `--no-sticky-skills` or `/settings sticky off`
  disables their automatic inclusion. `--agents`, `--context FILE` and
  `--skill NAME` explicitly include workspace reference files.

New native sessions get a private JSONL journal in
`$XDG_DATA_HOME/habibi/sessions` unless `--session NEW.jsonl` or
`--ephemeral` is specified. `/resume` searches this directory, the previous
`habibi-blood/sessions` location and the current journal's folder. Type to
filter, use Up/Down to select, PgUp/PgDn to read and Enter to switch. `/resume
SEARCH` and `/resume NUMBER` also work in line mode. `--resume FILE.jsonl` restores
the saved workspace, provider, model and settings. Only open trusted journals:
resume appends to the file, and the stored endpoint determines where data goes.
Logs can contain plaintext prompts, code, tool output, images and skill bodies.
Keep them out of version control. Journals are locked, capped at 128 MiB and
recover an incomplete trailing record.

Model choices and explicit changes to status, MCP and code-mode preferences are
saved under `$XDG_CONFIG_HOME/habibi-blood/settings.json` for new sessions.
If absent, Habibi reads the old private `habibi/settings.json` for provider,
models, Ollama URL and display/tool settings. You must enable YOLO again when
moving from Rust. Saving changes leaves the old file intact.
`--ephemeral` suppresses journaling and saving defaults. XDG paths default to
`~/.config` and `~/.local/share`. Rex-compatible terminals can receive OSC 7501
activity and signed OSC 7577 resume commands. Put `habibi` on `PATH` for
resume. Use `HABIBI_NO_PROGRAM_STATUS=1` or `HABIBI_NO_PROGRAM_RESUME=1` to opt out.

## MCP

Habibi reads the shared user file `$XDG_CONFIG_HOME/habibi/mcp.json`. **Enabled
servers can start automatically on the first prompt, before tool approval.**
Review this file before use, or launch with `--no-mcp`. There is no repository
configuration discovery.

```json
{
  "mcpServers": {
    "local": {
      "command": "/absolute/path/to/server",
      "args": ["--stdio"],
      "env_from": {"API_KEY": "LOCAL_SERVER_TOKEN"}
    },
    "remote": {
      "url": "https://example.org/mcp",
      "bearer_token_env": "REMOTE_SERVER_TOKEN"
    }
  },
  "subscriptions": {"remote": {"toolsListChanged": true}}
}
```

Use an absolute executable or a program on an absolute `PATH` entry. Remote
URLs require HTTPS except on loopback. Keep tokens in the environment. For
OAuth, omit `bearer_token_env` and use `mcp login NAME`. Supported flows use
well-known protected-resource and authorization-server metadata, S256 PKCE,
same-origin issuer endpoints and public client registration. Options include
`--client-id ID`, `--callback-port PORT` and repeatable `--scope SCOPE`.
OAuth grants are separate from Rust MCP grants, bound to the full URL and
stored under `$XDG_CONFIG_HOME/habibi-blood/mcp-auth`. `mcp logout NAME`
removes the local grant.

```sh
habibi mcp list
habibi mcp add demo '{"command":"/absolute/path/to/server","args":["--stdio"]}'
habibi mcp disable demo
habibi mcp enable demo
habibi mcp remove demo
```

In the full-screen TUI, `/mcp` opens the manager. Use `n` to add, `e` to edit,
Space to toggle, `d` to delete, `a` to log in and `l` to log out. In the editor,
F2 switches transport, F3 adds an argument, F4 adds an environment mapping and
Ctrl-D removes the selected argument or mapping. Enter accepts the draft, `s`
then Enter writes it, and Esc discards. Login requires a saved HTTP entry.
Line commands include `/mcp list`, `/mcp enable NAME`, `/mcp disable NAME`,
`/mcp reload` and `/settings mcp on|off`. The client probes `2026-07-28`
discovery and subscriptions, with a `2025-11-25` initialization fallback on
method-not-found. It keeps stdio children and HTTP session IDs, checks
subscription acknowledgments, and refreshes paginated `mcp__SERVER__TOOL`
catalogs at model request boundaries. It can reconnect after a lost stream
without replaying a tool call. Notifications are drained at these boundaries;
there is no background event bus. Local validation covers common JSON Schema
types, required fields, enums, properties, arrays and additional properties.
Full validation remains with the server. Limits: 32 servers, 256 tools per
server, 1 MiB per definition and 4 MiB total catalog metadata.

`--mcp-stdio /absolute/executable` keeps the earlier `mcp_list`/`mcp_call`
interface, starting a fresh child per approved operation.

## Automation and implementation

`--rpc` accepts newline-delimited JSON requests on stdin and emits events and
responses on stdout. `ready` includes the session ID, journal and a private Unix
socket. The socket accepts one request per connection. Events stay on stdout.
Terminal and `-p` runs also expose a socket. Examples:

```json
{"id":1,"method":"prompt","params":{"text":"Review the changes"}}
{"id":2,"method":"status"}
{"id":3,"method":"approve","params":{"call_id":"ID_FROM_PERMISSION","allow":false}}
{"id":4,"method":"shutdown"}
```

`steer` and `follow_up` accept `params.text`. `stop` cancels the active run.
Wait for `idle` before closing stdin or issuing `shutdown` to finish normally.

`main.blood` wires Blood services to layers. The agent's `turn` requires only
`Ai`, `ToolHost`, `CodeMode` and `RunEvents`. `NativeAi` handles provider
requests through `Accounts` and `Http`. `ChatGPTPlan` handles registration,
consent and token rotation. `OpenAIIdentity` validates OpenID Connect tokens.
`WorkspaceTools` dispatches through
`WorkspaceFiles`, `Shell`, `SkillFiles`, `Secrets` and `Mcp`. `McpSettings`
and `McpAuth` separate trusted configuration and credentials from transport.
`SessionStore`, `SessionBrowser`, `SettingsStore`, `SecretMenu`, `Clipboard`,
`ModelPicker` and `TerminalReports` handle
host concerns. Linear owners close journals, streams, VMs and MCP connections.
`agent_tests.blood` substitutes deterministic layers without network or filesystem
access. Small C bridges handle libcurl, signature verification, QuickJS
and platform terminal facilities.

After building, run the following from `blood/`:

```sh
blood lint
blood test
python3 check.py
```

The offline integration suite uses temporary homes, loopback providers, the
`openssl` CLI, a TLS proxy, PTYs, tmux, Chrome or Chromium and ImageMagick.
Use Python 3.11+ and OpenSSL 3 for these tests. Set `HABIBI_RUST_BIN` to a
trusted v0.10.0 executable for additional two-way compatibility checks.
`python3 check.py --no-browser` omits the HTML screenshot suite on machines
without a browser. No live provider accounts are needed.

The JSONL format interoperates with Rust v0.10.0 for tested conversations, tool
calls, tool images, audit records and compaction. Blood-specific user image and
explicit context fields may be ignored by other clients. Old Ollama `.bloodlog`
files have limited replay. For old ChatGPT app-server threads use
`--provider codex-app --resume FILE.bloodlog` with a signed-in `codex` on
`PATH`. That optional backend delegates to Codex, defaults to read-only and
accepts `--workspace-write`. Its commands and steering are separate from the
native TUI. Terminals smaller than 32×9 at launch use the line editor and
text commands. The native TUI uses its own ANSI renderer, cached thumbnail
strip and bounded session previews. `/update` shows the release and installer links.
