//! Streaming event parser: no retained AST, grammar database, or rendered-history cache.
use pulldown_cmark::{Alignment, CodeBlockKind, Event, Options, Parser, Tag, TagEnd};
use ratatui::{
    style::{Color, Modifier, Style},
    text::{Line, Span},
};
use unicode_width::{UnicodeWidthChar, UnicodeWidthStr};

struct Renderer {
    lines: Vec<Line<'static>>,
    spans: Vec<Span<'static>>,
    width: usize,
    column: usize,
    indent: usize,
    quote: usize,
    code: bool,
    styles: Vec<Style>,
    lists: Vec<Option<u64>>,
    links: Vec<String>,
    item_widths: Vec<usize>,
}
impl Renderer {
    fn style(&self) -> Style {
        *self.styles.last().unwrap()
    }
    fn push_style(&mut self, style: Style) {
        self.styles.push(self.style().patch(style));
    }
    fn flush(&mut self) {
        if !self.spans.is_empty() {
            self.lines.push(Line::from(std::mem::take(&mut self.spans)));
        }
        self.column = 0;
    }
    fn blank(&mut self) {
        self.flush();
        if self.lines.last().is_some_and(|line| !line.spans.is_empty()) {
            self.lines.push(Line::default());
        }
    }
    fn prefix(&mut self) {
        if self.column == 0 {
            let prefix = format!("{}{}", "│ ".repeat(self.quote), " ".repeat(self.indent));
            // Always leave room for content, even in deeply nested narrow layouts.
            let prefix: String = prefix.chars().take(self.width.saturating_sub(2)).collect();
            self.column = prefix.width();
            if !prefix.is_empty() {
                self.spans
                    .push(Span::styled(prefix, Style::default().fg(Color::DarkGray)));
            }
        }
    }
    fn text(&mut self, text: &str, style: Style) {
        for token in text.split_inclusive(char::is_whitespace) {
            let word_width = token.trim_end().width();
            if !self.code
                && self.column > self.indent + self.quote * 2
                && self.column + word_width > self.width
            {
                self.flush();
            }
            for c in token.chars() {
                if c == '\n' {
                    if self.code && self.spans.is_empty() {
                        self.lines.push(Line::default());
                    }
                    self.flush();
                    continue;
                }
                self.prefix();
                let w = c.width().unwrap_or(0);
                if self.column + w > self.width {
                    self.flush();
                    self.prefix();
                }
                if !self.code && c.is_whitespace() && self.column == self.indent + self.quote * 2 {
                    continue;
                }
                if let Some(last) = self.spans.last_mut().filter(|s| s.style == style) {
                    last.content.to_mut().push(c);
                } else {
                    self.spans.push(Span::styled(c.to_string(), style));
                }
                self.column += w;
            }
        }
    }
}

pub fn render(source: &str, width: usize) -> Vec<Line<'static>> {
    let options =
        Options::ENABLE_STRIKETHROUGH | Options::ENABLE_TASKLISTS | Options::ENABLE_TABLES;
    render_events(Parser::new_ext(source, options), width)
}

fn render_events<'a>(
    events: impl IntoIterator<Item = Event<'a>>,
    width: usize,
) -> Vec<Line<'static>> {
    let mut r = Renderer {
        lines: Vec::new(),
        spans: Vec::new(),
        width: width.max(2),
        column: 0,
        indent: 0,
        quote: 0,
        code: false,
        styles: vec![Style::default()],
        lists: Vec::new(),
        links: Vec::new(),
        item_widths: Vec::new(),
    };
    let mut events = events.into_iter();
    while let Some(event) = events.next() {
        if let Event::Start(Tag::Table(alignments)) = event {
            r.blank();
            let table: Vec<_> = events
                .by_ref()
                .take_while(|e| !matches!(e, Event::End(TagEnd::Table)))
                .collect();
            let available = r.width.saturating_sub(r.indent + r.quote * 2).max(2);
            for line in render_table(table, &alignments, available) {
                r.prefix();
                r.spans.extend(line.spans);
                r.flush();
            }
            r.blank();
            continue;
        }
        match event {
            Event::Start(tag) => match tag {
                Tag::Paragraph => {}
                Tag::Heading { .. } => {
                    r.blank();
                    r.push_style(
                        Style::default()
                            .fg(Color::Yellow)
                            .add_modifier(Modifier::BOLD),
                    );
                }
                Tag::Strong => r.push_style(Style::default().add_modifier(Modifier::BOLD)),
                Tag::Emphasis => r.push_style(Style::default().add_modifier(Modifier::ITALIC)),
                Tag::Strikethrough => {
                    r.push_style(Style::default().add_modifier(Modifier::CROSSED_OUT))
                }
                Tag::Image { dest_url, .. } => {
                    r.text("[Image · F4 preview] ", Style::default().fg(Color::Cyan));
                    r.links.push(dest_url.into_string());
                    r.push_style(Style::default().fg(Color::Cyan));
                }
                Tag::Link { dest_url, .. } => {
                    r.links.push(dest_url.into_string());
                    r.push_style(
                        Style::default()
                            .fg(Color::Cyan)
                            .add_modifier(Modifier::UNDERLINED),
                    );
                }
                Tag::BlockQuote(_) => {
                    r.flush();
                    r.quote += 1;
                }
                Tag::List(start) => {
                    r.flush();
                    r.lists.push(start);
                }
                Tag::Item => {
                    r.flush();
                    let marker = match r.lists.last_mut() {
                        Some(Some(n)) => {
                            let marker = format!("{n}. ");
                            *n = n.saturating_add(1);
                            marker
                        }
                        _ => "• ".into(),
                    };
                    r.text(&marker, Style::default().fg(Color::Cyan));
                    r.item_widths.push(marker.width());
                    r.indent += marker.width();
                }
                Tag::CodeBlock(kind) => {
                    r.blank();
                    let language = match kind {
                        CodeBlockKind::Fenced(s) => s.into_string(),
                        _ => String::new(),
                    };
                    let label = if language.trim() == "html-render" {
                        "html-render · F4 preview"
                    } else {
                        &language
                    };
                    r.text(&format!("┌ {label}"), Style::default().fg(Color::DarkGray));
                    r.flush();
                    r.code = true;
                    r.push_style(Style::default().fg(Color::Gray).bg(Color::Rgb(30, 30, 30)));
                }

                Tag::TableHead => {
                    r.flush();
                    r.push_style(Style::default().add_modifier(Modifier::BOLD));
                }
                Tag::TableRow => r.flush(),
                _ => {}
            },
            Event::End(tag) => match tag {
                TagEnd::Heading(_) => {
                    r.styles.pop();
                    r.blank();
                }
                TagEnd::Strong | TagEnd::Emphasis | TagEnd::Strikethrough => {
                    r.styles.pop();
                }
                TagEnd::Link | TagEnd::Image => {
                    r.styles.pop();
                    if let Some(url) = r.links.pop() {
                        r.text(&format!(" ({url})"), Style::default().fg(Color::DarkGray));
                    }
                }
                TagEnd::Paragraph => {
                    if r.lists.is_empty() {
                        r.blank();
                    } else {
                        r.flush();
                    }
                }
                TagEnd::BlockQuote(_) => {
                    r.flush();
                    r.quote = r.quote.saturating_sub(1);
                }
                TagEnd::List(_) => {
                    r.flush();
                    r.lists.pop();
                    if r.lists.is_empty() {
                        r.blank();
                    }
                }
                TagEnd::Item => {
                    r.flush();
                    r.indent = r.indent.saturating_sub(r.item_widths.pop().unwrap_or(0));
                }
                TagEnd::CodeBlock => {
                    r.flush();
                    r.code = false;
                    r.styles.pop();
                    r.text("└", Style::default().fg(Color::DarkGray));
                    r.blank();
                }
                TagEnd::TableCell => r.text(" │ ", Style::default().fg(Color::DarkGray)),
                TagEnd::TableHead => {
                    r.flush();
                    r.styles.pop();
                }
                TagEnd::TableRow => r.flush(),
                TagEnd::Table => r.blank(),
                _ => {}
            },
            Event::Text(text) | Event::Html(text) | Event::InlineHtml(text) => {
                r.text(&text, r.style())
            }
            Event::Code(text) => r.text(&text, r.style().fg(Color::Yellow)),
            Event::SoftBreak => r.text(" ", r.style()),
            Event::HardBreak => {
                r.flush();
            }
            Event::Rule => {
                r.blank();
                r.text(
                    &"─".repeat(r.width.min(40)),
                    Style::default().fg(Color::DarkGray),
                );
                r.blank();
            }
            Event::TaskListMarker(checked) => r.text(
                if checked { "☑ " } else { "☐ " },
                Style::default().fg(Color::Cyan),
            ),
            _ => {}
        }
    }
    r.flush();
    while r.lines.last().is_some_and(|line| line.spans.is_empty()) {
        r.lines.pop();
    }
    r.lines
}

/// Tables buffer only their own cells, preserving inline styles and display widths.
fn render_table<'a>(
    events: Vec<Event<'a>>,
    align: &[Alignment],
    width: usize,
) -> Vec<Line<'static>> {
    let mut rows: Vec<Vec<Vec<Event<'a>>>> = Vec::new();
    let mut row = Vec::new();
    let mut cell = Vec::new();
    for event in events {
        match event {
            Event::End(TagEnd::TableCell) => row.push(std::mem::take(&mut cell)),
            Event::End(TagEnd::TableHead | TagEnd::TableRow) => rows.push(std::mem::take(&mut row)),
            Event::Start(Tag::TableHead | Tag::TableRow | Tag::TableCell) => {}
            other => cell.push(other),
        }
    }
    let columns = align.len();
    if columns == 0 || rows.is_empty() {
        return Vec::new();
    }
    // Wide tables become labeled records rather than illegible one-character columns.
    if width < columns.saturating_mul(7).saturating_add(1) {
        let headers: Vec<_> = rows[0]
            .iter()
            .map(|c| {
                render_events(c.clone(), width)
                    .iter()
                    .map(Line::to_string)
                    .collect::<Vec<_>>()
                    .join(" ")
            })
            .collect();
        let mut out = Vec::new();
        for (i, row) in rows.iter().skip(1).enumerate() {
            out.extend(render(&format!("─ {} ─", i + 1), width));
            for (j, cell) in row.iter().enumerate() {
                for mut line in render(headers.get(j).map(String::as_str).unwrap_or("Value"), width)
                {
                    for span in &mut line.spans {
                        span.style = span.style.add_modifier(Modifier::BOLD);
                    }
                    out.push(line);
                }
                out.extend(render_events(cell.clone(), width));
            }
        }
        if rows.len() == 1 {
            return render_events(rows[0].iter().flatten().cloned(), width);
        }
        return out;
    }
    let mut widths = vec![1; columns];
    for row in &rows {
        for (j, cell) in row.iter().take(columns).enumerate() {
            widths[j] = widths[j].max(
                render_events(cell.clone(), width)
                    .iter()
                    .map(Line::width)
                    .max()
                    .unwrap_or(1),
            );
        }
    }
    let budget = width.saturating_sub(columns * 3 + 1);
    while widths.iter().sum::<usize>() > budget {
        let (j, _) = widths.iter().enumerate().max_by_key(|(_, w)| **w).unwrap();
        widths[j] -= 1;
    }
    let border = |left: char, middle: char, right: char| {
        Line::styled(
            format!(
                "{left}{}{right}",
                widths
                    .iter()
                    .map(|w| "─".repeat(w + 2))
                    .collect::<Vec<_>>()
                    .join(&middle.to_string())
            ),
            Style::default().fg(Color::DarkGray),
        )
    };
    let mut out = vec![border('┌', '┬', '┐')];
    for (i, row) in rows.iter().enumerate() {
        let cells: Vec<_> = (0..columns)
            .map(|j| render_events(row.get(j).cloned().unwrap_or_default(), widths[j]))
            .collect();
        for line_index in 0..cells.iter().map(Vec::len).max().unwrap_or(1).max(1) {
            let mut spans = vec![Span::raw("│")];
            for j in 0..columns {
                let line = cells[j].get(line_index).cloned().unwrap_or_default();
                let padding = widths[j].saturating_sub(line.width());
                let left = match align[j] {
                    Alignment::Right => padding,
                    Alignment::Center => padding / 2,
                    _ => 0,
                };
                spans.push(Span::raw(" ".repeat(left + 1)));
                for mut span in line.spans {
                    if i == 0 {
                        span.style = span.style.add_modifier(Modifier::BOLD);
                    }
                    spans.push(span);
                }
                spans.push(Span::raw(format!("{}│", " ".repeat(padding - left + 1))));
            }
            out.push(Line::from(spans));
        }
        if i == 0 {
            out.push(border('├', '┼', '┤'));
        }
    }
    out.push(border('└', '┴', '┘'));
    out
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn tables_align_wrap_and_preserve_styles() {
        let source = "| Name | Count |\n| :--- | ---: |\n| **界面** | 12 |\n| long descriptive cell with words | 7 |";
        let lines = render(source, 32);
        assert!(lines.iter().all(|line| line.width() <= 32));
        let text = lines
            .iter()
            .map(Line::to_string)
            .collect::<Vec<_>>()
            .join("\n");
        assert!(text.contains('┬') && text.contains('┼'));
        assert!(text.contains(" 12 │"));
        assert!(
            lines
                .iter()
                .flat_map(|l| &l.spans)
                .any(|s| s.content.contains("界") && s.style.add_modifier.contains(Modifier::BOLD))
        );
        let border_width = lines[0].width();
        assert!(lines.iter().all(|l| l.width() == border_width));
    }
    #[test]
    fn narrow_tables_become_records_without_losing_values() {
        let source = "| A | B | C |\n|---|---|---|\n| alpha | beta | gamma |";
        for width in [2, 5, 10, 20, 40] {
            let lines = render(source, width);
            assert!(
                lines.iter().all(|l| l.width() <= width),
                "width {width}: {lines:?}"
            );
            let text = lines.iter().map(Line::to_string).collect::<String>();
            assert!(text.contains("alpha") && text.contains("beta") && text.contains("gamma"));
        }
    }
    #[test]
    fn table_in_quote_keeps_its_prefix_and_bounds() {
        let lines = render("> | Key | Value |\n> |---|---|\n> | one | two |", 30);
        assert!(lines.iter().all(|l| l.width() <= 30));
        assert!(lines.iter().any(|l| l.to_string().starts_with("│ ┌")));
    }
    #[test]
    fn renders_styles_links_and_literal_code() {
        let lines = render(
            "## Title\n\n**bold _nested_** [site](https://example.com)\n\n```rust\n**literal**\n```",
            80,
        );
        let text = lines
            .iter()
            .map(Line::to_string)
            .collect::<Vec<_>>()
            .join("\n");
        assert!(text.contains("Title"));
        assert!(text.contains("site (https://example.com)"));
        assert!(text.contains("**literal**"));
        assert!(lines.iter().flat_map(|l| &l.spans).any(|s| {
            s.content.contains("nested")
                && s.style
                    .add_modifier
                    .contains(Modifier::BOLD | Modifier::ITALIC)
        }));
    }
    #[test]
    fn wraps_lists_with_hanging_indent() {
        let lines = render("- one two three four five six", 12);
        assert_eq!(lines[0].to_string(), "• one two ");
        assert!(lines[1].to_string().starts_with("  three"));
        assert!(lines.iter().all(|l| l.width() <= 12));
    }
}
