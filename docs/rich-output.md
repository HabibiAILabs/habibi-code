# Images and HTML previews

Use a terminal with Kitty graphics support. `/image PATH` previews a local
image. `/send PATH` sends an image to the model. Approved image reads can
also add images to the conversation and its journal.

Click a thumbnail or type `/preview`. Use Left/Right to choose a preview,
Tab or `s` to switch between source and image, `c` to copy source, and Esc
or F4 to close. Copying uses the system clipboard. Linux requires `wl-copy`
or `xclip`; macOS uses `pbcopy`.

## Rendering

For a workspace PNG, the assistant can include `![sample](sample.png)` in
Markdown. Local preview links must be relative and cannot traverse symlinks.
Remote image URLs are skipped. Install ImageMagick for JPEG, GIF or WebP
conversion: `/usr/bin/magick` or `/usr/bin/convert` on Linux, Homebrew
`magick` under `/opt/homebrew/bin` or `/usr/local/bin` on macOS.

An assistant can also return a complete `html-render` block:

```html-render
<section style="background:#182536;color:#fff;padding:24px">
  <h2>Build results</h2>
  <p>All checks passed.</p>
</section>
```

Habibi reconstructs a limited set of static tags, filters inline styles and
applies a restrictive content security policy. It opens a temporary browser
profile to capture an 800×480 image. Scripts, remote assets and interactive
pages are unsupported. Keep your browser current. Rendering requires Google
Chrome or Chromium in `/Applications` on macOS or `/usr/bin` on Linux.

The client limits HTML source to 128 KiB and checks that a complete screenshot
arrives within 15 seconds. For local tests, build the client and run
`python3 preview_test.py` and `python3 rich_test.py` from `blood/`.
