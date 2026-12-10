# Blender Lab MCP

Habibi supports the **official Blender Lab** add-on through Blender's official
Python MCP adapter. No extra Habibi transport or third-party Blender protocol is
needed:

```text
Habibi → MCP over stdio → blender-mcp → raw TCP → Blender Lab add-on
```

The add-on listener is **not HTTP and not MCP**. A Habibi HTTP entry such as
`http://127.0.0.1:9878` pointing directly at it can hang during initialization.
Changing the URL path or guessing another port does not fix the protocol mismatch.
Habibi times out initialization and offers adapter guidance; that hint is not a
claim that it has detected Blender or identified the protocol from the port.

## Install the official adapter

Requires Python 3.10+, Git and `uv`. This installs executable third-party code;
review/trust the official source first:
<https://projects.blender.org/lab/blender_mcp> (adapter in `mcp/`).

```sh
uv tool install 'git+https://projects.blender.org/lab/blender_mcp.git@dbbf836ad4b1025f14a2b3b504c43903f39e0b04#subdirectory=mcp'
command -v blender-mcp
```

This pins the source revision tested here (adapter package 1.0.2). If the tool bin
directory is not on PATH, use `uv tool dir --bin` to locate the executable. Record
its **absolute path** for the configuration below. No Python dependencies are
added to Habibi itself. Updating the pin is an explicit trust/update decision.

## Configure Habibi

1. Enable/start the official Blender Lab MCP add-on in Blender. Check its actual
   listening host and port. Its default bridge port is **9876**; the running
   instance used for this verification uses **9878**. Keep it loopback-only.
2. In `/mcp`, edit `Blender`, select **stdio** with F2, and set the executable to
   `/usr/bin/env`. Add each item from `args` below as a separate argument (F3).
   Replace the adapter path with the absolute path found above. Enable the entry
   and save. Alternatively, replace just the `Blender` entry in
   `~/.config/habibi/mcp.json` (or `$XDG_CONFIG_HOME/habibi/mcp.json`), preserving
   other servers:

```json
{
  "mcpServers": {
    "Blender": {
      "command": "/usr/bin/env",
      "args": [
        "BLENDER_MCP_HOST=127.0.0.1",
        "BLENDER_MCP_PORT=9878",
        "/absolute/path/to/blender-mcp",
        "--transport",
        "stdio"
      ],
      "disabled": false
    }
  }
}
```

Remove the old `url` and `bearer_token_env` fields from this entry. Do not mix
HTTP and stdio fields. `/usr/bin/env` sets only the two non-secret bridge settings;
it does not invoke a shell. Habibi does not expand `~`, `$HOME`, or shell quoting
in arguments. Do not put tokens/passwords in arguments.

Alternatively, use the adapter itself as `command`, with `args` set to
`["--transport", "stdio"]` and
`env_from: {"BLENDER_MCP_HOST":"BLENDER_MCP_HOST", "BLENDER_MCP_PORT":"BLENDER_MCP_PORT"}`.
Export those variables before launching Habibi. Arbitrary parent variables are
not inherited unless mapped with `env_from`.

3. Keep global MCP enabled in `/settings`. Connections start on the next prompt.
   After external config edits, restart Habibi to ensure it reloads the file.
4. Ask for a read-only version query. Approve only the intended call to
   `mcp__Blender__execute_blender_code`, for example:

```python
import bpy
result = {'version': bpy.app.version_string, 'objects': len(bpy.data.objects)}
```

The tool has full Python access inside Blender and can modify scenes or access
files; it is not a sandbox. Ordinary Habibi tool approval still applies. Do not
approve scene edits merely to test connectivity.

## Troubleshooting

- **HTTP initialization timeout / invalid response:** confirm the endpoint is an
  actual MCP adapter, not the add-on bridge. Use the stdio setup above.
- **Adapter cannot launch:** check the absolute executable path and installation.
  Run that executable with `--help` in a terminal to see installation errors.
  Habibi suppresses child stderr; never write debug output to MCP stdout.
- **Tools appear but calls fail:** stdio MCP initialization does not establish
  Blender connectivity. Check that the add-on is started, `BLENDER_MCP_HOST` and
  `BLENDER_MCP_PORT` match it, and Blender is responsive. Do not automatically
  retry mutating calls: they may have completed despite a timeout.
- **Want HTTP instead?** The official adapter also supports `--transport http`.
  Its `--host`/`--port` control the separate HTTP listener, **not** the Blender
  bridge. The inspected adapter serves Streamable HTTP at `/`; set bridge host
  and port through `BLENDER_MCP_HOST`/`BLENDER_MCP_PORT`. Run/manage that adapter
  separately and point Habibi at its HTTP listener. Prefer stdio for local use.

## Tests

Hermetic diagnostics and existing MCP transport tests (no Blender required):

```sh
cargo test -p libhabibi mcp::tests
```

Opt-in live test (executes trusted adapter code and a read-only Blender query):

```sh
HABIBI_TEST_BLENDER_ADAPTER=/absolute/path/to/blender-mcp \
HABIBI_TEST_BLENDER_PORT=9878 \
cargo test -p libhabibi official_blender_stdio_read_only -- --ignored --nocapture
```

The live test parses the documented stdio configuration, uses Habibi's launcher
and initialization, discovers the official tool catalog, validates metadata, and
calls `execute_blender_code` through Habibi's MCP tool wrapper. It does not use a
model/provider or modify the scene. Verified with official adapter source
`dbbf836ad4b1025f14a2b3b504c43903f39e0b04`, Python MCP SDK 1.30.0, installed Blender
Lab add-on 1.0.3, and Blender **5.2.2 LTS**: read-only query returned 3 objects.
The test is ignored by default so CI never connects to a user's Blender.
