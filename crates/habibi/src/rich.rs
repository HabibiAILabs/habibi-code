//! Bounded inline thumbnails and enlarged previews. Source stays in the journal; pixels never enter model context.
use anyhow::{Context, Result, bail, ensure};
use base64::{Engine, engine::general_purpose::STANDARD};
use crossterm::event::{KeyCode, KeyEvent, KeyModifiers, MouseButton, MouseEvent, MouseEventKind};
use pulldown_cmark::{CodeBlockKind, Event, Parser, Tag, TagEnd};
use ratatui::{
    layout::Rect,
    text::Line,
    widgets::{Block, Borders, Clear, Paragraph, Wrap},
};
use std::{
    io::{Cursor, Read, Write},
    path::{Path, PathBuf},
    process::Stdio,
    time::Duration,
};
use tokio::task::JoinHandle;

pub const INSTRUCTIONS: &str = r#"

Output formatting in the Habibi terminal:
Use Markdown headings, emphasis, lists, fenced code, and tables with a header separator, e.g.:
| Check | Result |
|---|---|
| Tests | Passed |
Reference existing workspace PNG/JPEG/GIF/WebP images with descriptive alt text:
![Dashboard](artifacts/dashboard.png)
Images and completed html-render blocks appear inline in the transcript in terminals supporting Kitty graphics. Click a thumbnail to enlarge; Esc closes it and Tab toggles Preview/Source. Images are local workspace files, not remote URLs.
Use a fenced html-render block for static visual output, e.g.:
```html-render
<div style="padding:16px;background:#152238;color:white"><h2>Results</h2><p>24 tests passed.</p></div>
```
Use ordinary html fences to show code, not a rendered preview. Prefer native Markdown for prose and tables. HTML previews require Chromium; they are sanitized, static, fixed-canvas captures with inline styles, no scripts, remote content, or local asset URLs. Do not invent image files or claim verification without tool evidence. Rich output is a static image, not an interactive web page.
"#;

const MAX_BYTES: usize = 8 * 1024 * 1024;
const MAX_HTML: usize = 128 * 1024;
// Automatic inline rendering must not launch a browser per visible block at once.
static HTML_WORKERS: tokio::sync::Semaphore = tokio::sync::Semaphore::const_new(2);
// Delete only our own graphics, never other applications' images.
const IMAGE_ID: u32 = 0x484142;

#[derive(Clone, Debug, PartialEq, Eq)]
pub enum Content {
    Html(String),
    Image { path: String, alt: String },
}
impl Content {
    fn source(&self) -> String {
        match self {
            Self::Html(s) => s.clone(),
            Self::Image { path, alt } => format!("![{alt}]({path})"),
        }
    }
    fn label(&self) -> &str {
        match self {
            Self::Html(_) => "HTML",
            Self::Image { .. } => "Image",
        }
    }
}

/// Pulldown closes unfinished fences at EOF; require a real closing fence before rendering.
pub fn discover(source: &str) -> Vec<Content> {
    discover_ranges(source)
        .into_iter()
        .map(|(_, content)| content)
        .collect()
}

pub fn discover_ranges(source: &str) -> Vec<(std::ops::Range<usize>, Content)> {
    let mut out = Vec::new();
    let mut html: Option<(usize, String)> = None;
    let mut image: Option<(usize, String, String)> = None;
    for (event, range) in Parser::new(source).into_offset_iter() {
        match event {
            Event::Start(Tag::CodeBlock(CodeBlockKind::Fenced(info)))
                if info.trim() == "html-render" =>
            {
                html = Some((range.start, String::new()))
            }
            Event::Text(text) if html.is_some() => html.as_mut().unwrap().1.push_str(&text),
            Event::End(TagEnd::CodeBlock) => {
                if let Some((start, body)) = html.take() {
                    let block = &source[start..range.end];
                    let mut lines = block.lines();
                    let opener = lines.next().unwrap_or("").trim_start();
                    let fence = opener.chars().next().unwrap_or('`');
                    let count = opener.chars().take_while(|c| *c == fence).count();
                    let closed = lines.last().is_some_and(|line| {
                        let line = line.trim();
                        line.len() >= count && line.chars().all(|c| c == fence)
                    });
                    if closed && body.len() <= MAX_HTML {
                        out.push((start..range.end, Content::Html(body)));
                    }
                }
            }
            Event::Start(Tag::Image { dest_url, .. }) => {
                image = Some((range.start, dest_url.into_string(), String::new()))
            }
            Event::Text(text) | Event::Code(text) if image.is_some() => {
                image.as_mut().unwrap().2.push_str(&text)
            }
            Event::End(TagEnd::Image) => {
                if let Some((start, path, alt)) = image.take() {
                    out.push((start..range.end, Content::Image { path, alt }));
                }
            }
            _ => {}
        }
    }
    out
}

pub const THUMB_ROWS: u16 = 8;
const INLINE_BASE: u32 = IMAGE_ID + 1;

#[derive(Default)]
pub struct Inline {
    entries: Vec<Thumbnail>,
    dirty: bool,
}
struct Thumbnail {
    content: Content,
    area: Rect,
    skip: u16,
    target: (u32, u32),
    png: Option<Vec<u8>>,
    task: Option<JoinHandle<Result<Vec<u8>>>>,
    error: Option<String>,
}
impl Drop for Thumbnail {
    fn drop(&mut self) {
        if let Some(task) = &self.task {
            task.abort();
        }
    }
}
impl Inline {
    pub fn layout(&mut self, items: Vec<(Content, Rect, u16)>, workspace: &Path) {
        self.dirty |= self.entries.len() != items.len().min(16)
            || self
                .entries
                .iter()
                .zip(&items)
                .any(|(e, (content, area, skip))| {
                    e.content != *content || e.area != *area || e.skip != *skip
                });
        let mut old = std::mem::take(&mut self.entries);
        for (content, area, skip) in items.into_iter().take(16) {
            let target = (
                (area.width as u32 * 9).clamp(1, 1600),
                THUMB_ROWS as u32 * 18,
            );
            let mut entry = if let Some(i) = old
                .iter()
                .position(|e| e.content == content && e.target == target)
            {
                old.remove(i)
            } else {
                let input = content.clone();
                let workspace = workspace.to_path_buf();
                Thumbnail {
                    content,
                    area,
                    skip,
                    target,
                    png: None,
                    error: None,
                    task: tokio::runtime::Handle::try_current().ok().map(|handle| {
                        handle.spawn(async move {
                            let capture = if matches!(input, Content::Html(_)) {
                                (1000, 700)
                            } else {
                                target
                            };
                            let png = render(input, workspace, capture).await?;
                            normalize(&png, target)
                        })
                    }),
                }
            };
            entry.area = area;
            entry.skip = skip;
            self.entries.push(entry);
        }
    }
    pub async fn poll(&mut self) -> bool {
        let mut changed = false;
        for entry in &mut self.entries {
            if entry.task.as_ref().is_some_and(|t| t.is_finished()) {
                match entry.task.take().unwrap().await {
                    Ok(Ok(png)) => entry.png = Some(png),
                    Ok(Err(error)) => entry.error = Some(format!("Preview unavailable: {error:#}")),
                    Err(_) => entry.error = Some("Preview worker stopped".into()),
                }
                changed = true;
            }
        }
        self.dirty |= changed;
        changed
    }
    pub fn hit(&self, x: u16, y: u16) -> Option<Content> {
        self.entries
            .iter()
            .find(|e| e.area.contains((x, y).into()))
            .map(|e| e.content.clone())
    }
    pub fn draw(&self, frame: &mut ratatui::Frame) {
        for entry in &self.entries {
            if entry.png.is_none() {
                let message = entry
                    .error
                    .as_deref()
                    .unwrap_or("Rendering preview… · click to enlarge");
                frame.render_widget(
                    Paragraph::new(crate::tui::visible(message)).wrap(Wrap { trim: false }),
                    entry.area,
                );
            }
        }
    }
    pub fn graphics(&mut self) -> Result<()> {
        if !self.dirty {
            return Ok(());
        }
        clear_inline()?;
        for (index, entry) in self.entries.iter().enumerate() {
            if let Some(png) = &entry.png {
                let image = image::load_from_memory(png)?;
                let top = entry.skip as u32 * image.height() / THUMB_ROWS as u32;
                let height = (entry.area.height as u32 * image.height() / THUMB_ROWS as u32)
                    .max(1)
                    .min(image.height() - top);
                let cropped = image.crop_imm(0, top, image.width(), height);
                let mut bytes = Cursor::new(Vec::new());
                cropped.write_to(&mut bytes, image::ImageFormat::Png)?;
                transmit(INLINE_BASE + index as u32, entry.area, bytes.get_ref())?;
            }
        }
        self.dirty = false;
        Ok(())
    }
}
pub fn clear_inline() -> Result<()> {
    let mut out = std::io::stdout().lock();
    for id in INLINE_BASE..INLINE_BASE + 16 {
        write!(out, "\x1b_Ga=d,d=I,i={id},q=2;\x1b\\")?;
    }
    out.flush()?;
    Ok(())
}
fn transmit(id: u32, area: Rect, png: &[u8]) -> Result<()> {
    let mut out = std::io::stdout().lock();
    write!(out, "\x1b7\x1b[{};{}H", area.y + 1, area.x + 1)?;
    let encoded = STANDARD.encode(png);
    let chunks: Vec<_> = encoded.as_bytes().chunks(4096).collect();
    for (i, chunk) in chunks.iter().enumerate() {
        let more = usize::from(i + 1 < chunks.len());
        if i == 0 {
            write!(
                out,
                "\x1b_Ga=T,f=100,t=d,i={id},q=2,C=1,c={},r={},m={more};",
                area.width, area.height
            )?;
        } else {
            write!(out, "\x1b_Gm={more};")?;
        }
        out.write_all(chunk)?;
        out.write_all(b"\x1b\\")?;
    }
    out.write_all(b"\x1b8")?;
    out.flush()?;
    Ok(())
}

pub struct Panel {
    entries: Vec<Content>,
    workspace: PathBuf,
    selected: usize,
    source: bool,
    scroll: u16,
    png: Option<Vec<u8>>,
    error: Option<String>,
    task: Option<JoinHandle<Result<Vec<u8>>>>,
    area: Rect,
    target: (u32, u32),
    uploaded: bool,
}
impl Drop for Panel {
    fn drop(&mut self) {
        if let Some(task) = &self.task {
            task.abort();
        }
    }
}
impl Panel {
    pub fn new(entries: Vec<Content>, workspace: PathBuf) -> Option<Self> {
        if entries.is_empty() {
            return None;
        }
        Some(Self {
            selected: entries.len() - 1,
            entries,
            workspace,
            source: false,
            scroll: 0,
            png: None,
            error: None,
            task: None,
            area: Rect::default(),
            target: (0, 0),
            uploaded: false,
        })
    }
    fn reset(&mut self) {
        if let Some(task) = self.task.take() {
            task.abort();
        }
        self.png = None;
        self.error = None;
        self.scroll = 0;
        self.uploaded = false;
    }
    pub fn key(&mut self, key: KeyEvent) -> bool {
        match key.code {
            KeyCode::Esc | KeyCode::F(4) => return true,
            KeyCode::Char('c') if key.modifiers.contains(KeyModifiers::CONTROL) => return true,
            KeyCode::Tab | KeyCode::Char('s') => {
                self.source = !self.source;
                self.uploaded = false;
                self.scroll = 0;
            }
            KeyCode::Left => {
                self.selected = self.selected.saturating_sub(1);
                self.reset();
            }
            KeyCode::Right => {
                self.selected = (self.selected + 1).min(self.entries.len() - 1);
                self.reset();
            }
            KeyCode::PageUp | KeyCode::Up => self.scroll = self.scroll.saturating_sub(10),
            KeyCode::PageDown | KeyCode::Down => self.scroll = self.scroll.saturating_add(10),
            KeyCode::Char('c') => {
                // Explicit user action only. Never execute terminal escapes from source.
                let _ = write!(
                    std::io::stdout(),
                    "\x1b]52;c;{}\x07",
                    STANDARD.encode(self.entries[self.selected].source())
                );
            }
            _ => {}
        }
        false
    }
    pub fn mouse(&mut self, event: MouseEvent) -> bool {
        match event.kind {
            MouseEventKind::Down(MouseButton::Left) if event.row == self.area.y => {
                let x = event.column.saturating_sub(self.area.x);
                let key = if x < 12 {
                    KeyCode::Tab
                } else if x < 20 {
                    KeyCode::Left
                } else if x < 28 {
                    KeyCode::Right
                } else {
                    return false;
                };
                self.key(KeyEvent::new(key, KeyModifiers::NONE))
            }
            MouseEventKind::ScrollUp => {
                self.scroll = self.scroll.saturating_sub(3);
                false
            }
            MouseEventKind::ScrollDown => {
                self.scroll = self.scroll.saturating_add(3);
                false
            }
            _ => false,
        }
    }
    pub async fn poll(&mut self) -> bool {
        if self.task.as_ref().is_some_and(|t| t.is_finished()) {
            match self.task.take().unwrap().await {
                Ok(Ok(png)) => self.png = Some(png),
                Ok(Err(error)) => {
                    self.error = Some(format!("Preview unavailable: {error:#}"));
                    self.source = true;
                }
                Err(_) => {
                    self.error = Some("Preview worker stopped".into());
                    self.source = true;
                }
            }
            return true;
        }
        false
    }
    pub fn draw(&mut self, frame: &mut ratatui::Frame) {
        if self.area != frame.area() {
            self.uploaded = false;
        }
        self.area = frame.area();
        let block = Block::default()
            .borders(Borders::ALL)
            .title(" [Tab:View] [←Prev] [Next→] · c Copy · Esc Close ");
        let inner = block.inner(self.area);
        let (cell_w, cell_h) = crossterm::terminal::window_size()
            .ok()
            .filter(|size| size.columns > 0 && size.rows > 0 && size.width > 0 && size.height > 0)
            .map(|size| {
                (
                    size.width as u32 / size.columns as u32,
                    size.height as u32 / size.rows as u32,
                )
            })
            .unwrap_or((9, 18));
        let width = (inner.width as u32 * cell_w.max(1)).max(1);
        let height = (inner.height.saturating_sub(2) as u32 * cell_h.max(1)).max(1);
        let scale = (1600.0 / width as f64).min(1200.0 / height as f64).min(1.0);
        let target = (
            (width as f64 * scale).max(1.0) as u32,
            (height as f64 * scale).max(1.0) as u32,
        );
        if target != self.target {
            self.target = target;
            self.reset();
        }
        if !self.source && self.png.is_none() && self.error.is_none() && self.task.is_none() {
            let entry = self.entries[self.selected].clone();
            let workspace = self.workspace.clone();
            self.task = Some(tokio::spawn(async move {
                render(entry, workspace, target).await
            }));
        }
        frame.render_widget(Clear, self.area);
        frame.render_widget(block, self.area);
        let heading = format!(
            "{} {}/{} · {}{}",
            self.entries[self.selected].label(),
            self.selected + 1,
            self.entries.len(),
            if self.source { "Source" } else { "Preview" },
            if self.task.is_some() {
                " · Rendering…"
            } else {
                ""
            }
        );
        frame.render_widget(
            Paragraph::new(heading),
            Rect {
                height: inner.height.min(1),
                ..inner
            },
        );
        let body = Rect {
            y: inner.y.saturating_add(1),
            height: inner.height.saturating_sub(1),
            ..inner
        };
        if self.source || self.error.is_some() {
            let mut lines = Vec::new();
            if let Some(error) = &self.error {
                lines.push(Line::raw(crate::tui::visible(error)));
            }
            // Source is literal, never interpreted as markdown or terminal control sequences.
            lines.extend(
                crate::tui::visible(&self.entries[self.selected].source())
                    .lines()
                    .map(source_line),
            );
            let max = Paragraph::new(lines.clone())
                .wrap(Wrap { trim: false })
                .line_count(body.width)
                .saturating_sub(body.height as usize);
            self.scroll = self.scroll.min(max.min(u16::MAX as usize) as u16);
            frame.render_widget(
                Paragraph::new(lines)
                    .wrap(Wrap { trim: false })
                    .scroll((self.scroll, 0)),
                body,
            );
        }
    }
    /// Called only by the real terminal frontend, never TestBackend draws.
    pub fn invalidate_graphics(&mut self) {
        self.uploaded = false;
    }
    pub fn graphics(&mut self) -> Result<()> {
        if self.source || self.png.is_none() || self.area.width < 4 || self.area.height < 5 {
            clear_graphics()?;
            return Ok(());
        }
        if self.uploaded {
            return Ok(());
        }
        clear_graphics()?;
        let mut out = std::io::stdout().lock();
        write!(out, "\x1b7\x1b[{};{}H", self.area.y + 3, self.area.x + 2)?;
        let encoded = STANDARD.encode(self.png.as_ref().unwrap());
        let chunks: Vec<_> = encoded.as_bytes().chunks(4096).collect();
        for (i, chunk) in chunks.iter().enumerate() {
            let more = usize::from(i + 1 < chunks.len());
            if i == 0 {
                write!(
                    out,
                    "\x1b_Ga=T,f=100,t=d,i={IMAGE_ID},q=2,C=1,c={},r={},m={more};",
                    self.area.width - 2,
                    self.area.height - 4
                )?;
            } else {
                write!(out, "\x1b_Gm={more};")?;
            }
            out.write_all(chunk)?;
            out.write_all(b"\x1b\\")?;
        }
        out.write_all(b"\x1b8")?;
        out.flush()?;
        self.uploaded = true;
        Ok(())
    }
}

pub fn clear_graphics() -> Result<()> {
    let mut out = std::io::stdout().lock();
    write!(out, "\x1b_Ga=d,d=I,i={IMAGE_ID},q=2;\x1b\\")?;
    out.flush()?;
    Ok(())
}

fn source_line(source: &str) -> Line<'static> {
    use ratatui::{
        style::{Color, Style},
        text::Span,
    };
    let mut spans = Vec::new();
    let mut tag = false;
    for piece in source.split_inclusive(['<', '>']) {
        let is_end = piece.ends_with('>');
        spans.push(Span::styled(
            piece.to_owned(),
            if tag || is_end {
                Style::default().fg(Color::Cyan)
            } else {
                Style::default()
            },
        ));
        if piece.ends_with('<') {
            tag = true;
        }
        if is_end {
            tag = false;
        }
    }
    Line::from(spans)
}

fn document(source: &str) -> String {
    // No script, meta refresh, frame, form, external stylesheet or executable URL survives.
    let clean = ammonia::Builder::default()
        .add_generic_attributes(&["style"])
        .add_tags(&["details", "summary"])
        .clean(source)
        .to_string();
    format!(
        r#"<!doctype html><html><head><meta charset="utf-8"><meta http-equiv="Content-Security-Policy" content="default-src 'none'; script-src 'none'; style-src 'unsafe-inline'; img-src data:; font-src 'none'; connect-src 'none'; frame-src 'none'; object-src 'none'; base-uri 'none'; form-action 'none'"><style>html{{color-scheme:dark;background:#181818;color:#eee;font:16px sans-serif}}body{{margin:16px;overflow:hidden}}*{{box-sizing:border-box}}img{{max-width:100%}}table{{border-collapse:collapse}}td,th{{padding:8px;border:1px solid #666}}</style></head><body>{clean}</body></html>"#
    )
}

async fn render(content: Content, workspace: PathBuf, target: (u32, u32)) -> Result<Vec<u8>> {
    match content {
        Content::Image { path, .. } => {
            tokio::task::spawn_blocking(move || {
                ensure!(
                    !path.contains("://") && !path.starts_with("data:"),
                    "Remote images are not fetched; save the image inside the workspace first"
                );
                let root = workspace.canonicalize()?;
                let path = root
                    .join(path)
                    .canonicalize()
                    .context("Image file not found")?;
                ensure!(
                    path.starts_with(&root),
                    "Image must be inside the workspace (including symlink targets)"
                );
                let bytes = read_bounded(&path)?;
                normalize(&bytes, target)
            })
            .await?
        }
        Content::Html(source) => {
            let _permit = HTML_WORKERS.acquire().await?;
            ensure!(source.len() <= MAX_HTML, "HTML exceeds 128 KiB");
            let dir = tempfile::tempdir()?;
            let page = dir.path().join("preview.html");
            let screenshot = dir.path().join("preview.png");
            std::fs::write(&page, document(&source))?;
            let browser = [
                "chromium",
                "chromium-browser",
                "google-chrome",
                "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
            ]
            .into_iter()
            .find(|name| {
                if name.starts_with('/') {
                    return Path::new(name).is_file();
                }
                std::env::split_paths(&std::env::var_os("PATH").unwrap_or_default())
                    .any(|p| p.join(name).is_file())
            })
            .context("Install Chromium or Google Chrome to preview HTML")?;
            let mut command = tokio::process::Command::new(browser);
            command
                .args([
                    "--headless",
                    "--disable-gpu",
                    "--hide-scrollbars",
                    "--no-first-run",
                    "--no-default-browser-check",
                    "--disable-background-networking",
                    "--disable-extensions",
                    "--disable-sync",
                    "--disable-component-update",
                    "--disable-default-apps",
                    "--metrics-recording-only",
                    "--mute-audio",
                    "--run-all-compositor-stages-before-draw",
                    "--force-device-scale-factor=1",
                ])
                .arg(format!(
                    "--user-data-dir={}",
                    dir.path().join("profile").display()
                ))
                .arg(format!("--window-size={},{}", target.0, target.1))
                .arg(format!("--screenshot={}", screenshot.display()))
                .arg(format!("file://{}", page.display()))
                .stdin(Stdio::null())
                .stdout(Stdio::null())
                .stderr(Stdio::null())
                .kill_on_drop(true);
            #[cfg(unix)]
            command.process_group(0);
            let mut child = command.spawn().context("Cannot start Chromium")?;
            let _process_group = ProcessGroup(child.id());
            let status = match tokio::time::timeout(Duration::from_secs(15), child.wait()).await {
                Ok(status) => status?,
                Err(_) => {
                    let _ = child.kill().await;
                    bail!("HTML rendering timed out");
                }
            };
            ensure!(
                status.success(),
                "Chromium capture failed (its sandbox must remain enabled)"
            );
            let bytes = read_bounded(&screenshot)?;
            tokio::task::spawn_blocking(move || normalize(&bytes, target)).await?
        }
    }
}

struct ProcessGroup(Option<u32>);
impl Drop for ProcessGroup {
    fn drop(&mut self) {
        #[cfg(unix)]
        if let Some(pid) = self.0 {
            // Browser subprocesses must not outlive a closed or cancelled preview.
            unsafe {
                libc::kill(-(pid as i32), libc::SIGKILL);
            }
        }
    }
}

fn read_bounded(path: &Path) -> Result<Vec<u8>> {
    let mut options = std::fs::OpenOptions::new();
    options.read(true);
    #[cfg(unix)]
    {
        use std::os::unix::fs::OpenOptionsExt;
        options.custom_flags(libc::O_NONBLOCK);
    }
    let file = options.open(path)?;
    ensure!(file.metadata()?.is_file(), "Image must be a regular file");
    let mut bytes = Vec::new();
    file.take((MAX_BYTES + 1) as u64).read_to_end(&mut bytes)?;
    ensure!(bytes.len() <= MAX_BYTES, "Image exceeds 8 MiB");
    Ok(bytes)
}
fn normalize(bytes: &[u8], target: (u32, u32)) -> Result<Vec<u8>> {
    let mut reader = image::ImageReader::new(Cursor::new(bytes)).with_guessed_format()?;
    let mut limits = image::Limits::default();
    limits.max_image_width = Some(8192);
    limits.max_image_height = Some(8192);
    limits.max_alloc = Some(64 * 1024 * 1024);
    reader.limits(limits);
    let img = reader
        .decode()
        .context("Unsupported or oversized image")?
        .thumbnail(target.0, target.1);
    // Pad instead of stretching images to the terminal rectangle's aspect ratio.
    let mut canvas =
        image::RgbaImage::from_pixel(target.0, target.1, image::Rgba([24, 24, 24, 255]));
    image::imageops::overlay(
        &mut canvas,
        &img.to_rgba8(),
        ((target.0 - img.width()) / 2) as i64,
        ((target.1 - img.height()) / 2) as i64,
    );
    let mut png = Cursor::new(Vec::new());
    canvas.write_to(&mut png, image::ImageFormat::Png)?;
    ensure!(png.get_ref().len() <= MAX_BYTES, "Preview exceeds 8 MiB");
    Ok(png.into_inner())
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn discovered_ranges_cover_only_complete_rich_elements() {
        let source = "before ![red](sample.png) after\n\n```html-render\n<div>Hi</div>\n```\ntail";
        let entries = discover_ranges(source);
        assert_eq!(entries.len(), 2);
        assert_eq!(&source[entries[0].0.clone()], "![red](sample.png)");
        assert!(source[entries[1].0.clone()].starts_with("```html-render"));
        assert!(discover("```html-render\n<div>unfinished").is_empty());
        assert!(discover("```html\n<div>ordinary code</div>\n```").is_empty());
    }

    #[tokio::test]
    async fn inline_reuses_work_on_scroll_and_cancels_hidden_thumbnails() {
        let mut inline = Inline::default();
        let content = Content::Image {
            path: "missing.png".into(),
            alt: "test".into(),
        };
        let area = Rect::new(1, 2, 60, 8);
        inline.layout(vec![(content.clone(), area, 0)], Path::new("."));
        let task = inline.entries[0].task.as_ref().unwrap().id();
        inline.dirty = false;
        inline.layout(vec![(content.clone(), area, 0)], Path::new("."));
        assert!(!inline.dirty);
        assert_eq!(inline.entries[0].task.as_ref().unwrap().id(), task);
        inline.layout(vec![(content, Rect::new(1, 1, 60, 5), 3)], Path::new("."));
        assert!(inline.dirty);
        assert_eq!(inline.entries[0].task.as_ref().unwrap().id(), task);
        let abort = inline.entries[0].task.as_ref().unwrap().abort_handle();
        inline.layout(Vec::new(), Path::new("."));
        tokio::task::yield_now().await;
        assert!(abort.is_finished());
        assert!(inline.entries.is_empty());
    }

    #[tokio::test]
    #[ignore = "requires local Chromium with its sandbox enabled"]
    async fn chromium_static_capture() {
        let dir = tempfile::tempdir().unwrap();
        let png = render(
            Content::Html(
                "<div style='background:#00ff00;width:100px;height:100px'>Preview</div>".into(),
            ),
            dir.path().into(),
            (400, 300),
        )
        .await
        .unwrap();
        let img = image::load_from_memory(&png).unwrap().to_rgb8();
        assert_eq!(img.dimensions(), (400, 300));
        assert!(
            img.pixels()
                .filter(|p| p.0[1] > 200 && p.0[0] < 50 && p.0[2] < 50)
                .count()
                > 5000,
            "HTML style not rendered"
        );
    }
    #[tokio::test]
    #[ignore = "requires local Chromium with its sandbox enabled"]
    async fn chromium_blocks_document_network_requests() {
        let listener = tokio::net::TcpListener::bind("127.0.0.1:0").await.unwrap();
        let url = format!("http://{}/leak", listener.local_addr().unwrap());
        let source = format!(
            "<script>fetch('{url}')</script><meta http-equiv='refresh' content='0;url={url}'><iframe src='{url}'></iframe><img src='{url}'><div style=\"background-image:url('{url}')\">blocked</div>"
        );
        let dir = tempfile::tempdir().unwrap();
        let png = render(Content::Html(source), dir.path().into(), (400, 300))
            .await
            .unwrap();
        assert!(!png.is_empty());
        assert!(
            tokio::time::timeout(Duration::from_millis(200), listener.accept())
                .await
                .is_err(),
            "HTML initiated a network request"
        );
    }
    #[tokio::test]
    async fn panel_source_navigation_and_tiny_layouts() {
        use ratatui::{Terminal, backend::TestBackend};
        let entries = vec![
            Content::Html("<b>one</b>".into()),
            Content::Html("<b>two</b>".into()),
        ];
        let mut panel = Panel::new(entries, PathBuf::from(".")).unwrap();
        panel.key(KeyEvent::new(KeyCode::Tab, KeyModifiers::NONE));
        assert!(panel.source);
        panel.key(KeyEvent::new(KeyCode::Left, KeyModifiers::NONE));
        assert_eq!(panel.selected, 0);
        for (w, h) in [(1, 1), (5, 3), (80, 24)] {
            let mut terminal = Terminal::new(TestBackend::new(w, h)).unwrap();
            terminal.draw(|frame| panel.draw(frame)).unwrap();
        }
        assert!(panel.task.is_none(), "Source view must not start a browser");
        assert!(panel.key(KeyEvent::new(KeyCode::Esc, KeyModifiers::NONE)));
    }
    #[tokio::test]
    async fn rejects_symlinks_outside_workspace() {
        #[cfg(unix)]
        {
            let root = tempfile::tempdir().unwrap();
            let outside = tempfile::NamedTempFile::new().unwrap();
            std::os::unix::fs::symlink(outside.path(), root.path().join("escape.png")).unwrap();
            let error = render(
                Content::Image {
                    path: "escape.png".into(),
                    alt: String::new(),
                },
                root.path().into(),
                (50, 50),
            )
            .await
            .unwrap_err();
            assert!(error.to_string().contains("inside the workspace"));
        }
    }
    #[test]
    fn discovers_only_explicit_closed_html_and_images() {
        assert!(discover("```html\n<b>code</b>\n```\n").is_empty());
        assert!(discover("```html-render\n<b>streaming</b>\n").is_empty());
        let entries = discover("```html-render\n<b>done</b>\n```\n\n![alt](a.png)");
        assert_eq!(entries.len(), 2);
        assert_eq!(
            entries[1],
            Content::Image {
                path: "a.png".into(),
                alt: "alt".into()
            }
        );
    }
    #[test]
    fn sanitizer_blocks_active_content_and_preserves_inline_style() {
        let html = document(
            "<script>alert(1)</script><meta http-equiv=refresh content='0;url=https://bad'><iframe src=x></iframe><div onclick='bad()' style='color:red'>ok</div>",
        );
        assert!(!html.contains("<script"));
        assert!(!html.contains("onclick"));
        assert!(!html.contains("http-equiv=refresh"));
        assert!(!html.contains("<iframe"));
        assert!(html.contains("color:red"));
        assert!(html.contains("default-src 'none'"));
    }
    #[tokio::test]
    async fn rejects_remote_and_escaped_images() {
        let dir = tempfile::tempdir().unwrap();
        for path in [
            "https://example.com/a.png",
            "../outside.png",
            "data:image/png;base64,AA==",
        ] {
            assert!(
                render(
                    Content::Image {
                        path: path.into(),
                        alt: String::new()
                    },
                    dir.path().into(),
                    (100, 100)
                )
                .await
                .is_err()
            );
        }
    }
    #[test]
    fn normalizes_images_to_bounded_png_canvas() {
        let img = image::RgbImage::new(20, 10);
        let mut data = Cursor::new(Vec::new());
        img.write_to(&mut data, image::ImageFormat::Png).unwrap();
        let png = normalize(data.get_ref(), (100, 80)).unwrap();
        let decoded = image::load_from_memory(&png).unwrap();
        assert_eq!((decoded.width(), decoded.height()), (100, 80));
    }
}
