# Rich Markdown and Kitty previews

Habibi's terminal frontend renders aligned, bordered Markdown tables with wrapped
cells and inline emphasis. Narrow tables switch to labeled records rather than
squeezing every column into unreadable fragments. Unicode display widths and
Markdown left/center/right alignment are respected.

## Inline thumbnails and enlargement

Assistant Markdown images and completed `html-render` blocks appear automatically
inside the transcript. Each reserves eight terminal rows plus a caption. Only
visible thumbnails are rendered (at most 16), and partial thumbnails are cropped
to the transcript viewport. Scrolling and resizing update their positions; they
never intentionally cover the composer or modal dialogs. Leaving the viewport
cancels pending work and releases its cached image. Closing a modal can regenerate
visible thumbnails. Completed images are not retransmitted on unchanged redraws.

**Click a thumbnail** to enlarge it. The enlarged view supports:

- **Tab / s**, or click **[Tab:View]**: switch Preview ↔ Source.
- **c**: copy original source using the terminal's OSC 52 clipboard support.
- **Up / Down, PgUp / PgDn, mouse wheel**: scroll source.
- **Esc / Ctrl-C**: close enlargement without cancelling the agent.

**`/preview`** is retained for keyboard-only access to all completed rich blocks;
**Left / Right** select blocks there. F4 and the transcript Preview button are no
longer needed to open graphics. User messages and tool output are not interpreted
as rich blocks. Ordinary `html` fences remain code.

Both inline and enlarged images use the **Kitty graphics protocol**. There is no
capability probe or non-Kitty fallback yet; unsupported terminals cannot display
the graphics. No image escapes are sent by headless/RPC output. Inline rendering
now loads visible workspace-local images and starts Chromium for visible HTML
automatically, rather than waiting for an explicit preview action. At most two
browser captures run concurrently. It never starts
a model turn or modifies the journal. Rendering errors appear in the thumbnail;
click to inspect source in the enlarged view.

The agent continues working behind enlargement. Close it to respond to a pending
approval or cancel a run. Private secret dialogs take priority over graphics.

## Tables

```markdown
| Check | Result | Count |
| :--- | :---: | ---: |
| Unit tests | **Passed** | 24 |
| Rendering | Passed | 8 |
```

## Images

```markdown
![Dashboard screenshot](artifacts/dashboard.png)
```

PNG, JPEG, GIF, and WebP are decoded locally (static first-frame preview, not
animation). Paths resolve against the session workspace, not the launch directory.
Absolute paths work only inside that workspace; symlinks escaping it are rejected.
Remote URLs and data URLs are not fetched. Save a remote image in the workspace
through an explicitly approved operation first. Image files must be regular files
of at most 8 MiB; decoding has dimension/allocation limits. Images are fit onto a
bounded canvas, not stretched to fill it.

## HTML

Use an explicit `html-render` fence for previewable visual content:

````markdown
```html-render
<div style="padding:20px;background:#152238;color:white;border-radius:12px">
  <h2 style="margin-top:0">Verification complete</h2>
  <p>All 24 tests passed.</p>
  <table>
    <tr><th>Check</th><th>Result</th></tr>
    <tr><td>Build</td><td>Passed</td></tr>
  </table>
</div>
```
````

Ordinary `html` fences remain code examples and are not preview entries. Incomplete
streaming fences are not rendered. Reopen the panel to discover newly completed
blocks; its entry list is a snapshot.

HTML preview requires **Chromium or Google Chrome** on PATH (the standard Chrome
application path on macOS is also recognized). Rendering runs in an asynchronous
worker with a temporary, separate browser profile and a 15-second deadline. Browser
sandboxing is not disabled. Closing/changing the panel cancels outstanding work;
on Unix the browser process group is terminated. Preview pixels are cached for the
current block and dimensions while the panel is open. Switching Preview/Source
reuses those pixels; selecting another block or resizing regenerates them.

### HTML policy and limitations

- HTML is sanitized with Ammonia. Inline `style` attributes are supported.
- Scripts, event handlers, frames, forms and meta refresh are removed/disabled.
- A restrictive Content Security Policy blocks document-initiated network access,
  external stylesheets/fonts, local asset URLs and active content. Chromium's
  background networking is disabled where supported; this is not a claim of an
  operating-system network sandbox.
- Captures are fixed-canvas, static PNGs: long HTML can be cropped. Use Source view
  to inspect all content. Inline HTML is captured at 1000×700 and fit into the
  thumbnail; enlarged captures are capped at 1600×1200 pixels.
- HTML input is capped at 128 KiB. Larger blocks remain visible as transcript source
  but are not added to the preview list.
- Preview buttons, links and `<details>` elements are not interactive: the panel
  displays pixels, not a live DOM. Copy/selection applies to source, not image text.
- External browser opening, JavaScript-enabled previews, arbitrary CSS stylesheets,
  local HTML asset loading and persistent image caches are not implemented.
- Failures show a safe error with source still available. Source/clipboard output
  uses the original HTML, not the sanitized capture document.

## Model instructions

The TUI adds a small formatting guide with examples to its effective system prompt.
It describes the actually supported table, image and `html-render` syntax. View it
with `/inspect`. Instructions are bounded, included in context accounting and
replaced rather than accumulated. They are frontend-local, survive compaction in
the current session, and are reattached when the TUI resumes a session; they are
not persisted into a journal or imposed on headless/library clients.

Library hosts can provide their own trusted formatting guide through
`Session::set_output_instructions`. The default is empty.

## Verification

```sh
cargo test --locked --workspace --all-targets
cargo clippy --locked --workspace --all-targets -- -D warnings
cargo build --locked -p habibi
python3 scripts/test_rich_preview.py target/debug/habibi

# Explicit local Chromium tests (not required in hosted CI):
cargo test -p habibi chromium_ -- --ignored
HABIBI_TEST_CHROMIUM=1 python3 scripts/test_rich_preview.py target/debug/habibi
```

PTY tests validate automatic inline Kitty PNG payloads, click-to-enlarge,
source/copy controls, mouse toggling, resize,
cleanup and unchanged journal history. They do not substitute for visual inspection
in a real Kitty-compatible terminal. Chromium tests verify an actual styled capture
and that malicious HTML cannot trigger requests to a local HTTP listener.
