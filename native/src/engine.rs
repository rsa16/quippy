//! Text shaping and layout using cosmic-text

use std::collections::HashSet;
use std::hash::{Hash, Hasher};
use std::num::NonZeroUsize;
use std::path::PathBuf;
use std::sync::atomic::{AtomicU64, Ordering};
use std::sync::Arc;

use cosmic_text::{
    fontdb, Align, Attrs, Buffer, CacheKeyFlags, Ellipsize, EllipsizeHeightLimit, Fallback, Family,
    FontSystem, LayoutGlyph, Metrics, PlatformFallback, Shaping, Style, SwashCache, SwashContent,
    Weight, Wrap,
};
use lru::LruCache;
use unicode_script::Script;

pub const DEFAULT_FONT_FAMILY: &str = "Inter";
const BUNDLED_INTER_FAMILY: &str = "Inter Variable";
pub const CACHE_CAPACITY: usize = 512;
pub const BUNDLED_INTER: &[u8] = include_bytes!("../../quippy/assets/InterVariable.ttf");

static NEXT_ENGINE_ID: AtomicU64 = AtomicU64::new(1);

#[derive(Clone, Copy, Debug, PartialEq, Eq, Hash)]
pub enum TextAlign {
    Start,
    Center,
    End,
}

#[derive(Clone, Copy, Debug, PartialEq, Eq, Hash)]
pub enum TextOverflow {
    Ellipsis,
    Clip,
}

#[derive(Clone, Copy, Debug, PartialEq, Eq, Hash)]
pub enum Direction {
    Ltr,
    Rtl,
}

fn canonical_bits(value: f32) -> u32 {
    if value == 0.0 {
        0.0f32.to_bits()
    } else {
        value.to_bits()
    }
}

#[derive(Clone, Copy, Debug)]
pub struct HashF32(f32);

impl HashF32 {
    pub fn new(value: f32) -> Self {
        Self(value)
    }

    pub fn get(self) -> f32 {
        self.0
    }
}

impl From<f32> for HashF32 {
    fn from(value: f32) -> Self {
        Self::new(value)
    }
}

impl PartialEq for HashF32 {
    fn eq(&self, other: &Self) -> bool {
        canonical_bits(self.0) == canonical_bits(other.0)
    }
}

impl Eq for HashF32 {}

impl Hash for HashF32 {
    fn hash<H: Hasher>(&self, state: &mut H) {
        canonical_bits(self.0).hash(state);
    }
}

#[derive(Clone, Debug, PartialEq, Eq, Hash)]
pub struct LayoutParams {
    pub text: String,
    pub family: String,
    pub size: HashF32,
    pub weight: u16,
    pub italic: bool,
    pub line_height: HashF32,
    pub letter_spacing: HashF32,
    pub align: TextAlign,
    pub wrap: bool,
    pub max_lines: Option<usize>,
    pub overflow: TextOverflow,
    pub direction: Direction,
    pub width: Option<HashF32>,
}

impl LayoutParams {
    pub fn validate(&self) -> Result<(), EngineError> {
        let size = self.size.get();
        if !size.is_finite() || size <= 0.0 {
            return Err(EngineError::Invalid(
                "size must be finite and positive".into(),
            ));
        }

        if !(1..=1000).contains(&self.weight) {
            return Err(EngineError::Invalid("weight must be in [1, 1000]".into()));
        }

        let line_height = self.line_height.get();
        if !line_height.is_finite() || line_height <= 0.0 {
            return Err(EngineError::Invalid(
                "line_height must be finite and positive".into(),
            ));
        }

        if !self.letter_spacing.get().is_finite() {
            return Err(EngineError::Invalid("letter_spacing must be finite".into()));
        }

        if let Some(width) = self.width.map(HashF32::get) {
            if !width.is_finite() || width < 0.0 {
                return Err(EngineError::Invalid(
                    "width must be finite and non-negative or None".into(),
                ));
            }
        }

        if let Some(max_lines) = self.max_lines {
            if max_lines == 0 {
                return Err(EngineError::Invalid("max_lines must be at least 1".into()));
            }
        }

        Ok(())
    }
}

#[derive(Debug)]
pub enum EngineError {
    Io { path: PathBuf, message: String },
    InvalidFont { path: PathBuf, message: String },
    RendererInit(String),
    Invalid(String),
    Panic(String),
}

impl std::fmt::Display for EngineError {
    fn fmt(&self, formatter: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        match self {
            Self::Io { path, message } => {
                write!(
                    formatter,
                    "failed to read font file '{}': {message}",
                    path.display()
                )
            }
            Self::InvalidFont { path, message } => {
                write!(
                    formatter,
                    "failed to parse font file '{}': {message}",
                    path.display()
                )
            }
            Self::RendererInit(message) => write!(formatter, "{message}"),
            Self::Invalid(message) => write!(formatter, "{message}"),
            Self::Panic(message) => write!(formatter, "native text engine panic: {message}"),
        }
    }
}

impl std::error::Error for EngineError {}

#[derive(Clone, Debug)]
pub struct LineBox {
    pub text: String,
    pub x: f32,
    pub y: f32,
    pub width: f32,
    pub height: f32,
    pub baseline: f32,
    pub rtl: bool,
}

#[derive(Debug)]
pub struct ShapedParagraph {
    pub buffer: Buffer,
    pub size: (f32, f32),
    pub lines: Vec<LineBox>,
    pub params: LayoutParams,
}

#[derive(Clone, Copy, Debug, Default)]
pub struct CacheStats {
    pub hits: u64,
    pub misses: u64,
    pub evictions: u64,
    pub size: usize,
    pub capacity: usize,
}

/// Font size used to ask whether a glyph is colored, which does not depend on
/// size. Rasterizing at the laid-out size could exhaust memory.
const COLOR_PROBE_SIZE: f32 = 16.0;

/// Whether `glyph` rasterizes as a color image rather than a mask.
pub fn is_color_glyph(swash: &mut SwashCache, fonts: &mut FontSystem, glyph: &LayoutGlyph) -> bool {
    let mut key = glyph.physical((0.0, 0.0), 1.0).cache_key;
    key.font_size_bits = COLOR_PROBE_SIZE.to_bits();

    swash
        .get_image_uncached(fonts, key)
        .is_some_and(|image| image.content == SwashContent::Color)
}

/// `(glyph_id, x, width, family, rtl, color)`.
pub type InspectedGlyph = (u16, f32, f32, String, bool, bool);

/// `(text, x, y, width, height, baseline, rtl, glyphs)`.
pub type InspectedLine = (String, f32, f32, f32, f32, f32, bool, Vec<InspectedGlyph>);

#[derive(Debug)]
pub struct Engine {
    id: u64,
    system_fonts_enabled: bool,
    system_fonts_loaded: bool,
    font_system: FontSystem,
    cache: LruCache<LayoutParams, Arc<ShapedParagraph>>,
    hits: u64,
    misses: u64,
    evictions: u64,
}

struct StaticBytes(&'static [u8]);

impl AsRef<[u8]> for StaticBytes {
    fn as_ref(&self) -> &[u8] {
        self.0
    }
}

fn load_binary_font(
    db: &mut fontdb::Database,
    data: impl AsRef<[u8]> + Send + Sync + 'static,
) -> Vec<fontdb::ID> {
    let source = fontdb::Source::Binary(Arc::new(data) as Arc<dyn AsRef<[u8]> + Send + Sync>);
    db.load_font_source(source).to_vec()
}

fn has_family(db: &fontdb::Database, family: &str) -> bool {
    db.faces().any(|face| {
        face.families
            .iter()
            .any(|(name, _)| name.eq_ignore_ascii_case(family))
    })
}

fn system_locale() -> String {
    std::env::var("LANG")
        .ok()
        .and_then(|value| {
            let locale = value
                .split('.')
                .next()
                .unwrap_or_default()
                .replace('_', "-");

            if locale.is_empty() {
                None
            } else {
                Some(locale)
            }
        })
        .unwrap_or_else(|| "en-US".to_string())
}

fn build_font_system(
    files: &[PathBuf],
    bundled: Option<&'static [u8]>,
) -> Result<FontSystem, EngineError> {
    let bundled = match bundled {
        Some(bytes) if !bytes.is_empty() => bytes,
        _ => {
            return Err(EngineError::RendererInit(
                "bundled Inter Variable font face is missing; Quippy cannot start without it"
                    .into(),
            ))
        }
    };

    let mut db = fontdb::Database::new();
    let ids = load_binary_font(&mut db, StaticBytes(bundled));

    if ids.is_empty() || !has_family(&db, BUNDLED_INTER_FAMILY) {
        return Err(EngineError::RendererInit(
            "bundled Inter Variable font face is missing or unreadable".into(),
        ));
    }

    for path in files {
        let data = std::fs::read(path).map_err(|error| EngineError::Io {
            path: path.clone(),
            message: error.to_string(),
        })?;

        if data.is_empty() {
            return Err(EngineError::InvalidFont {
                path: path.clone(),
                message: "font file is empty".into(),
            });
        }

        let ids = load_binary_font(&mut db, data);

        if ids.is_empty() {
            return Err(EngineError::InvalidFont {
                path: path.clone(),
                message: "no parseable font faces found".into(),
            });
        }
    }

    db.set_sans_serif_family(BUNDLED_INTER_FAMILY);

    Ok(FontSystem::new_with_locale_and_db_and_fallback(
        system_locale(),
        db,
        QuippyFallback::new(),
    ))
}

static PLATFORM_FALLBACK: PlatformFallback = PlatformFallback;

#[derive(Debug)]
struct QuippyFallback {
    common: Vec<&'static str>,
}

impl QuippyFallback {
    fn new() -> Self {
        let mut common = vec![BUNDLED_INTER_FAMILY];
        common.extend_from_slice(PLATFORM_FALLBACK.common_fallback());
        Self { common }
    }
}

impl Fallback for QuippyFallback {
    fn common_fallback(&self) -> &[&'static str] {
        &self.common
    }

    fn forbidden_fallback(&self) -> &[&'static str] {
        PLATFORM_FALLBACK.forbidden_fallback()
    }

    fn script_fallback(&self, script: Script, locale: &str) -> &[&'static str] {
        PLATFORM_FALLBACK.script_fallback(script, locale)
    }
}

impl Engine {
    pub fn new(system_fonts: bool, files: &[PathBuf]) -> Result<Self, EngineError> {
        Self::new_with_bundled(system_fonts, files, Some(BUNDLED_INTER))
    }

    pub fn new_with_bundled(
        system_fonts: bool,
        files: &[PathBuf],
        bundled: Option<&'static [u8]>,
    ) -> Result<Self, EngineError> {
        let font_system = build_font_system(files, bundled)?;

        Ok(Self {
            id: NEXT_ENGINE_ID.fetch_add(1, Ordering::Relaxed),
            system_fonts_enabled: system_fonts,
            system_fonts_loaded: false,
            font_system,
            cache: LruCache::new(
                NonZeroUsize::new(CACHE_CAPACITY).expect("cache capacity is non-zero"),
            ),
            hits: 0,
            misses: 0,
            evictions: 0,
        })
    }

    pub fn id(&self) -> u64 {
        self.id
    }

    /// The fonts that shaped this engine's paragraphs, for rasterizing them.
    pub fn font_system_mut(&mut self) -> &mut FontSystem {
        &mut self.font_system
    }

    #[allow(dead_code)] // Lazy-discovery probe used by tests.
    pub fn system_fonts_loaded(&self) -> bool {
        self.system_fonts_loaded
    }

    pub fn cache_stats(&self) -> CacheStats {
        CacheStats {
            hits: self.hits,
            misses: self.misses,
            evictions: self.evictions,
            size: self.cache.len(),
            capacity: CACHE_CAPACITY,
        }
    }

    /// Describe the lines and glyphs of a paragraph this engine shaped.
    pub fn inspect(&mut self, paragraph: &ShapedParagraph) -> Vec<InspectedLine> {
        let mut swash = SwashCache::new();
        let mut runs = paragraph.buffer.layout_runs();
        let mut lines = Vec::with_capacity(paragraph.lines.len());

        for line in &paragraph.lines {
            let glyphs = runs.next().map_or_else(Vec::new, |run| {
                run.glyphs
                    .iter()
                    .map(|glyph| {
                        let color = is_color_glyph(&mut swash, &mut self.font_system, glyph);
                        let family = self
                            .font_system
                            .db()
                            .face(glyph.font_id)
                            .and_then(|face| face.families.first())
                            .map_or_else(String::new, |(name, _)| name.clone());

                        (
                            glyph.glyph_id,
                            glyph.x,
                            glyph.w,
                            family,
                            glyph.level.is_rtl(),
                            color,
                        )
                    })
                    .collect()
            });

            lines.push((
                line.text.clone(),
                line.x,
                line.y,
                line.width,
                line.height,
                line.baseline,
                line.rtl,
                glyphs,
            ));
        }

        lines
    }

    fn clear_cache(&mut self) {
        self.cache.clear();
    }

    fn load_system_fonts(&mut self) {
        if self.system_fonts_enabled && !self.system_fonts_loaded {
            self.font_system.db_mut().load_system_fonts();
            self.system_fonts_loaded = true;
            self.clear_cache();
        }
    }

    fn resolved_family(&self, requested: &str) -> String {
        if requested.eq_ignore_ascii_case(DEFAULT_FONT_FAMILY)
            || requested.eq_ignore_ascii_case(BUNDLED_INTER_FAMILY)
        {
            return BUNDLED_INTER_FAMILY.to_string();
        }

        if has_family(self.font_system.db(), requested) {
            requested.to_string()
        } else {
            BUNDLED_INTER_FAMILY.to_string()
        }
    }

    pub fn layout(&mut self, params: LayoutParams) -> Result<Arc<ShapedParagraph>, EngineError> {
        params.validate()?;

        if let Some(paragraph) = self.cache.get(&params).cloned() {
            self.hits += 1;
            return Ok(paragraph);
        }

        self.misses += 1;

        let paragraph = Arc::new(self.compute(&params)?);
        if self.cache.push(params, Arc::clone(&paragraph)).is_some() {
            self.evictions += 1;
        }

        Ok(paragraph)
    }

    fn compute(&mut self, params: &LayoutParams) -> Result<ShapedParagraph, EngineError> {
        if self.system_fonts_enabled
            && !self.system_fonts_loaded
            && !params.family.eq_ignore_ascii_case(DEFAULT_FONT_FAMILY)
            && !has_family(self.font_system.db(), &params.family)
        {
            self.load_system_fonts();
        }

        let family = self.resolved_family(&params.family);
        let effective = self.hard_break_ellipsis_params(params, &family)?;
        let shape_params = effective.as_ref().unwrap_or(params);

        let ShapedRun {
            buffer,
            lines,
            size,
            had_missing,
        } = shape_once(&mut self.font_system, shape_params, &family)?;

        let (buffer, lines, size) =
            if had_missing && self.system_fonts_enabled && !self.system_fonts_loaded {
                self.load_system_fonts();

                let family = self.resolved_family(&params.family);
                let effective = self.hard_break_ellipsis_params(params, &family)?;
                let shape_params = effective.as_ref().unwrap_or(params);

                let ShapedRun {
                    buffer,
                    lines,
                    size,
                    ..
                } = shape_once(&mut self.font_system, shape_params, &family)?;

                (buffer, lines, size)
            } else {
                (buffer, lines, size)
            };

        Ok(ShapedParagraph {
            buffer,
            size,
            lines,
            params: params.clone(),
        })
    }

    fn hard_break_ellipsis_params(
        &mut self,
        params: &LayoutParams,
        family: &str,
    ) -> Result<Option<LayoutParams>, EngineError> {
        if params.overflow != TextOverflow::Ellipsis || !params.text.contains('\n') {
            return Ok(None);
        }

        let Some(max_lines) = params.max_lines else {
            return Ok(None);
        };
        let hard_lines: Vec<&str> = params.text.split('\n').collect();

        if hard_lines.len() <= max_lines {
            return Ok(None);
        }

        if params.wrap {
            for line in &hard_lines[..max_lines] {
                let mut probe = params.clone();
                probe.text = (*line).to_string();
                probe.max_lines = None;
                probe.overflow = TextOverflow::Clip;

                let shaped = shape_once(&mut self.font_system, &probe, family)?;

                if shaped.lines.len() > 1 {
                    return Ok(None);
                }
            }
        }

        let mut text = hard_lines[..max_lines].join("\n");
        text.push('…');
        let mut effective = params.clone();
        effective.text = text;
        effective.overflow = TextOverflow::Clip;

        Ok(Some(effective))
    }

    fn measure_text_width(&mut self, text: &str, base: &LayoutParams) -> Result<f32, EngineError> {
        self.max_width_of_segments(&[text], base)
    }

    fn max_width_of_segments(
        &mut self,
        segments: &[&str],
        base: &LayoutParams,
    ) -> Result<f32, EngineError> {
        if segments.is_empty() {
            return Ok(0.0);
        }

        let mut params = base.clone();
        params.text = segments.join("\n");
        params.width = None;
        params.wrap = false;
        params.max_lines = None;
        params.overflow = TextOverflow::Clip;

        let shaped = self.compute(&params)?;

        Ok(shaped.size.0)
    }

    fn unbounded_lines(
        &mut self,
        params: &LayoutParams,
    ) -> Result<(Vec<String>, Vec<f32>), EngineError> {
        let mut unbounded = params.clone();
        unbounded.width = None;
        unbounded.wrap = false;
        unbounded.max_lines = None;
        unbounded.overflow = TextOverflow::Clip;

        let shaped = self.compute(&unbounded)?;
        let mut texts = Vec::with_capacity(shaped.lines.len());
        let mut widths = Vec::with_capacity(shaped.lines.len());

        for line in &shaped.lines {
            texts.push(line.text.clone());
            widths.push(line.width);
        }

        Ok((texts, widths))
    }

    fn truncate_for_overflow(
        texts: &mut Vec<String>,
        max_lines: Option<usize>,
        overflow: TextOverflow,
    ) -> bool {
        let Some(max_lines) = max_lines else {
            return false;
        };

        if texts.len() <= max_lines {
            return false;
        }

        texts.truncate(max_lines);

        if overflow == TextOverflow::Ellipsis {
            if let Some(last) = texts.last_mut() {
                last.push('…');
            }
        }

        true
    }

    pub fn max_intrinsic_width(
        &mut self,
        params: &LayoutParams,
        _height: f32,
    ) -> Result<f32, EngineError> {
        params.validate()?;
        let (mut texts, mut widths) = self.unbounded_lines(params)?;

        if Self::truncate_for_overflow(&mut texts, params.max_lines, params.overflow) {
            widths.truncate(texts.len());

            if params.overflow == TextOverflow::Ellipsis {
                if let Some(last) = texts.last_mut() {
                    let width = self.measure_text_width(last, params)?;

                    if let Some(last_width) = widths.last_mut() {
                        *last_width = width;
                    }
                }
            }
        }

        Ok(widths.into_iter().fold(0.0f32, f32::max))
    }

    pub fn min_intrinsic_width(
        &mut self,
        params: &LayoutParams,
        height: f32,
    ) -> Result<f32, EngineError> {
        params.validate()?;

        if !params.wrap {
            return self.max_intrinsic_width(params, height);
        }

        let (mut texts, _) = self.unbounded_lines(params)?;
        Self::truncate_for_overflow(&mut texts, params.max_lines, params.overflow);

        let mut seen = HashSet::new();
        let mut segments = Vec::new();

        for line in &texts {
            let mut had_word = false;

            for token in line.split_whitespace() {
                had_word = true;

                if seen.insert(token) {
                    segments.push(token);
                }
            }

            if !had_word && !line.is_empty() && seen.insert(line.as_str()) {
                segments.push(line.as_str());
            }
        }

        self.max_width_of_segments(&segments, params)
    }

    fn intrinsic_height(&mut self, params: &LayoutParams, width: f32) -> Result<f32, EngineError> {
        params.validate()?;

        if (width < 0.0 || !width.is_finite()) && width != f32::INFINITY {
            return Err(EngineError::Invalid(
                "width must be finite/non-negative or infinity".into(),
            ));
        }

        let mut wrapped = params.clone();
        wrapped.width = if params.wrap && width.is_finite() {
            Some(width.into())
        } else {
            None
        };

        let shaped = self.compute(&wrapped)?;

        Ok(shaped.size.1)
    }

    pub fn min_intrinsic_height(
        &mut self,
        params: &LayoutParams,
        width: f32,
    ) -> Result<f32, EngineError> {
        self.intrinsic_height(params, width)
    }

    pub fn max_intrinsic_height(
        &mut self,
        params: &LayoutParams,
        width: f32,
    ) -> Result<f32, EngineError> {
        self.intrinsic_height(params, width)
    }
}

fn map_align(align: TextAlign, direction: Direction) -> Align {
    match (align, direction) {
        (TextAlign::Center, _) => Align::Center,
        (TextAlign::Start, Direction::Ltr) => Align::Left,
        (TextAlign::End, Direction::Ltr) => Align::Right,
        (TextAlign::Start, Direction::Rtl) => Align::Right,
        (TextAlign::End, Direction::Rtl) => Align::Left,
    }
}

struct ShapedRun {
    buffer: Buffer,
    lines: Vec<LineBox>,
    size: (f32, f32),
    had_missing: bool,
}

fn shape_once(
    font_system: &mut FontSystem,
    params: &LayoutParams,
    family: &str,
) -> Result<ShapedRun, EngineError> {
    let metrics = Metrics::new(
        params.size.get(),
        params.size.get() * params.line_height.get(),
    );
    let mut buffer = Buffer::new_empty(metrics);
    buffer.set_wrap(if params.wrap {
        Wrap::WordOrGlyph
    } else {
        Wrap::None
    });
    let height_opt = params
        .max_lines
        .map(|lines| lines as f32 * metrics.line_height);
    buffer.set_size(params.width.map(HashF32::get), height_opt);

    if let Some(max_lines) = params.max_lines {
        if params.overflow == TextOverflow::Ellipsis {
            buffer.set_ellipsize(Ellipsize::End(EllipsizeHeightLimit::Lines(max_lines)));
        } else {
            buffer.set_ellipsize(Ellipsize::None);
        }
    }

    let attrs = Attrs::new()
        .cache_key_flags(CacheKeyFlags::DISABLE_HINTING)
        .family(Family::Name(family))
        .weight(Weight(params.weight))
        .style(if params.italic {
            Style::Italic
        } else {
            Style::Normal
        })
        .letter_spacing(params.letter_spacing.get() / params.size.get());
    let alignment = Some(map_align(params.align, params.direction));

    buffer.set_text(&params.text, &attrs, Shaping::Advanced, alignment);

    buffer.shape_until_scroll(font_system, false);

    let mut lines = Vec::new();
    let mut max_width = 0.0f32;
    let mut had_missing = false;

    for run in buffer.layout_runs() {
        let mut min_x = f32::INFINITY;

        for glyph in run.glyphs.iter() {
            if glyph.glyph_id == 0 {
                had_missing = true;
            }

            min_x = min_x.min(glyph.x);
        }

        let x = if run.glyphs.is_empty() {
            let line_width = params.width.map(HashF32::get).unwrap_or(run.line_w);

            match map_align(params.align, params.direction) {
                Align::Right => (line_width - run.line_w).max(0.0),
                Align::Center => ((line_width - run.line_w).max(0.0)) / 2.0,
                _ => 0.0,
            }
        } else {
            min_x
        };

        max_width = max_width.max(run.line_w);
        lines.push(LineBox {
            text: run.text.to_string(),
            x,
            y: run.line_top,
            width: run.line_w,
            height: run.line_height,
            baseline: run.line_y,
            rtl: run.rtl,
        });
    }

    if lines.is_empty() {
        lines.push(LineBox {
            text: String::new(),
            x: 0.0,
            y: 0.0,
            width: 0.0,
            height: metrics.line_height,
            baseline: metrics.line_height,
            rtl: false,
        });
    }

    let height: f32 = lines.iter().map(|line| line.height).sum();

    if let Some(max_lines) = params.max_lines {
        let max_height = max_lines as f32 * metrics.line_height;

        if lines.len() > max_lines {
            lines.truncate(max_lines);
        }

        return Ok(ShapedRun {
            buffer,
            lines,
            size: (max_width, height.min(max_height)),
            had_missing,
        });
    }

    Ok(ShapedRun {
        buffer,
        lines,
        size: (max_width, height),
        had_missing,
    })
}

/// The default `Text` paragraph, unbounded, for tests to adjust.
#[cfg(test)]
pub fn params(text: &str) -> LayoutParams {
    LayoutParams {
        text: text.to_string(),
        family: DEFAULT_FONT_FAMILY.to_string(),
        size: 14.0.into(),
        weight: 400,
        italic: false,
        line_height: 1.4.into(),
        letter_spacing: 0.0.into(),
        align: TextAlign::Start,
        wrap: true,
        max_lines: None,
        overflow: TextOverflow::Ellipsis,
        direction: Direction::Ltr,
        width: None,
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn engine() -> Engine {
        Engine::new(false, &[]).expect("engine")
    }

    #[test]
    fn metrics_empty_trailing_newline_and_wrapping() {
        let mut engine = engine();
        let line_height = 14.0 * 1.4;

        let empty = engine.layout(params("")).expect("layout");

        assert_eq!(empty.size.0, 0.0);
        assert!((empty.size.1 - line_height).abs() < 1e-3);

        let trailing = engine.layout(params("a\n")).expect("layout");

        assert!((trailing.size.1 - line_height * 2.0).abs() < 1e-3);

        let single = engine.layout(params("hello")).expect("layout");

        assert!(single.size.0 > 0.0);
        assert!((single.size.1 - line_height).abs() < 1e-3);

        let mut wrapped_params = params("hello world again");
        wrapped_params.width = Some(45.0.into());

        let wrapped = engine.layout(wrapped_params).expect("layout");

        assert!(wrapped.size.1 > single.size.1);
        assert!(wrapped.lines.len() > 1);

        let mut nowrap = params("hello world again");
        nowrap.wrap = false;

        let nowrap = engine.layout(nowrap).expect("layout");

        assert!((nowrap.size.1 - line_height).abs() < 1e-3);
    }

    #[test]
    fn ellipsis_and_clip_cap_height() {
        let mut engine = engine();
        let line_height = 14.0 * 1.4;
        let mut widths = [0.0f32; 2];

        for (index, overflow) in [TextOverflow::Ellipsis, TextOverflow::Clip]
            .into_iter()
            .enumerate()
        {
            let mut p = params("hello world again and again");
            p.width = Some(45.0.into());
            p.max_lines = Some(1);
            p.overflow = overflow;

            let shaped = engine.layout(p).expect("layout");

            assert!((shaped.size.1 - line_height).abs() < 1e-3);
            assert!(shaped.size.0 <= 45.0 + 1e-3);
            assert_eq!(shaped.lines.len(), 1);
            widths[index] = shaped.size.0;
        }

        assert!(
            widths[0] > widths[1],
            "ellipsis should change the last line width"
        );

        let mut multi = params("a\nb\nc");
        multi.max_lines = Some(2);
        multi.overflow = TextOverflow::Clip;

        let shaped = engine.layout(multi).expect("multi-line clip");

        assert_eq!(shaped.lines.len(), 2);
        assert!((shaped.size.1 - line_height * 2.0).abs() < 1e-3);

        let mut hard_clip = params("aaaa\nbbbb");
        hard_clip.max_lines = Some(1);
        hard_clip.overflow = TextOverflow::Clip;
        let clip_width = engine.layout(hard_clip).expect("hard clip").size.0;

        let mut hard_ellipsis = params("aaaa\nbbbb");
        hard_ellipsis.max_lines = Some(1);
        hard_ellipsis.overflow = TextOverflow::Ellipsis;
        let ellipsis_width = engine.layout(hard_ellipsis).expect("hard ellipsis").size.0;

        assert!(ellipsis_width > clip_width);

        let mut nowrap_ellipsis = params("aaaa\nbbbb");
        nowrap_ellipsis.wrap = false;
        nowrap_ellipsis.max_lines = Some(1);
        nowrap_ellipsis.overflow = TextOverflow::Ellipsis;

        let shaped = engine.layout(nowrap_ellipsis).expect("nowrap ellipsis");

        assert_eq!(shaped.lines.len(), 1);
        assert!(shaped.lines[0].width > clip_width);
    }

    #[test]
    fn alignment_and_rtl_mapping() {
        let mut engine = engine();
        let mut p = params("hello");
        p.width = Some(200.0.into());
        p.align = TextAlign::End;

        let end = engine.layout(p.clone()).expect("end");

        p.align = TextAlign::Center;
        let center = engine.layout(p.clone()).expect("center");

        p.align = TextAlign::Start;
        p.direction = Direction::Rtl;

        let rtl_start = engine.layout(p).expect("rtl start");

        assert!(center.lines[0].x > 0.0);
        assert!(end.lines[0].x > center.lines[0].x);
        assert!((rtl_start.lines[0].x - end.lines[0].x).abs() < 1e-3);

        let mut rtl_text = params("مرحبا بالعالم");
        rtl_text.direction = Direction::Rtl;
        rtl_text.width = Some(120.0.into());

        let rtl = engine.layout(rtl_text).expect("rtl text");

        assert!(rtl.size.0 > 0.0);
        assert!(rtl.lines.iter().any(|line| line.rtl));
    }

    #[test]
    fn intrinsics_match_contract() {
        let mut engine = engine();
        let line_height = 14.0 * 1.4;
        let p = params("aa bbbb cc");

        let max_w = engine.max_intrinsic_width(&p, 0.0).expect("max w");
        let min_w = engine.min_intrinsic_width(&p, 0.0).expect("min w");

        assert!(max_w > min_w && min_w > 0.0);

        let mut nowrap = p.clone();
        nowrap.wrap = false;

        assert!(
            (engine.min_intrinsic_width(&nowrap, 0.0).expect("min")
                - engine.max_intrinsic_width(&nowrap, 0.0).expect("max"))
            .abs()
                < 1e-3
        );

        let mut wrapped = p.clone();
        wrapped.width = Some(50.0.into());

        let shaped = engine.layout(wrapped).expect("layout");
        let min_h = engine.min_intrinsic_height(&p, 50.0).expect("min h");
        let max_h = engine.max_intrinsic_height(&p, 50.0).expect("max h");

        assert!((min_h - max_h).abs() < 1e-3);
        assert!((max_h - shaped.size.1).abs() < 1e-3);

        let mut capped = p.clone();
        capped.max_lines = Some(1);

        let capped_h = engine
            .max_intrinsic_height(&capped, 50.0)
            .expect("capped h");

        assert!((capped_h - line_height).abs() < 1e-3);

        let long_w = engine
            .max_intrinsic_width(&params("one\nlonger line"), 0.0)
            .expect("long");
        let long_only = engine
            .max_intrinsic_width(&params("longer line"), 0.0)
            .expect("long only");

        assert!((long_w - long_only).abs() < 1e-3);
    }

    #[test]
    fn fallback_unknown_family_and_missing_glyph_tofu() {
        let mut engine = engine();
        let inter = engine.layout(params("Hello")).expect("inter");

        let mut unknown = params("Hello");
        unknown.family = "Definitely Not A Font".to_string();

        let unknown = engine.layout(unknown).expect("unknown");

        assert_eq!(unknown.size, inter.size);

        let missing = engine.layout(params("\u{10ffff}")).expect("missing");

        assert!((missing.size.1 - 14.0 * 1.4).abs() < 1e-3);
        assert!(missing.size.0 >= 0.0);
    }

    #[test]
    fn font_file_errors_and_missing_bundled_face() {
        let missing_path = std::env::temp_dir().join("quippy-no-such-font-file.ttf");

        match Engine::new(false, &[missing_path]).expect_err("missing file") {
            EngineError::Io { .. } => {}
            other => panic!("unexpected error: {other:?}"),
        }

        match Engine::new_with_bundled(false, &[], None).expect_err("missing bundled") {
            EngineError::RendererInit(_) => {}
            other => panic!("unexpected error: {other:?}"),
        }

        let bad = std::env::temp_dir().join(format!("quippy-bad-font-{}.ttf", std::process::id()));
        std::fs::write(&bad, b"not a font").expect("write bad font");
        let result = Engine::new(false, std::slice::from_ref(&bad));
        let _ = std::fs::remove_file(&bad);

        match result.expect_err("bad font") {
            EngineError::InvalidFont { .. } => {}
            other => panic!("unexpected error: {other:?}"),
        }
    }

    #[test]
    fn hard_break_ellipsis_ignores_lines_past_the_cap() {
        let mut engine = engine();
        let mut p = params("a\nb\nthis trailing hard line wraps when narrow");
        p.width = Some(45.0.into());
        p.max_lines = Some(2);
        p.overflow = TextOverflow::Ellipsis;

        let shaped = engine.layout(p).expect("hard break ellipsis");

        assert_eq!(shaped.lines.len(), 2);
        assert!(shaped.lines[1].text.contains('…'));
    }

    #[test]
    fn min_intrinsic_width_matches_longest_unique_segment() {
        let mut engine = engine();
        let p = params("aa aa bbbb cccc");

        let min_w = engine.min_intrinsic_width(&p, 0.0).expect("min width");
        let mut longest = params("bbbb");
        longest.wrap = false;
        let expected = engine.layout(longest).expect("longest").size.0;

        assert!((min_w - expected).abs() < 1e-3);
    }

    #[test]
    fn cache_lru_stats_handle_lifetime_and_key_invariants() {
        let mut engine = engine();
        let first = engine.layout(params("cache me")).expect("first");
        let stats = engine.cache_stats();

        assert_eq!(
            (
                stats.hits,
                stats.misses,
                stats.evictions,
                stats.size,
                stats.capacity
            ),
            (0, 1, 0, 1, 512)
        );

        let second = engine.layout(params("cache me")).expect("second");
        assert_eq!(second.size, first.size);
        let stats = engine.cache_stats();

        assert_eq!(
            (stats.hits, stats.misses, stats.evictions, stats.size),
            (1, 1, 0, 1)
        );

        let mut width = params("cache me");
        width.width = Some(100.0.into());
        engine.layout(width).expect("width");

        let mut family = params("cache me");
        family.family = "Other".to_string();
        engine.layout(family).expect("family");

        let mut align = params("cache me");
        align.align = TextAlign::End;
        engine.layout(align).expect("align");
        let stats = engine.cache_stats();

        assert_eq!(stats.misses, 4);
        assert_eq!(stats.size, 4);

        let held = engine.layout(params("held handle")).expect("held");
        let held_size = held.size;

        for index in 0..(CACHE_CAPACITY + 1) {
            engine
                .layout(params(&format!("unique {index}")))
                .expect("unique");
        }

        let stats = engine.cache_stats();
        assert_eq!(stats.size, CACHE_CAPACITY);
        assert!(stats.evictions >= 1);
        assert_eq!(held.size, held_size);
        assert_eq!(engine.id(), engine.id());
    }

    #[test]
    fn system_font_discovery_is_lazy() {
        let mut lazy = Engine::new(true, &[]).expect("lazy engine");
        assert!(!lazy.system_fonts_loaded());

        lazy.layout(params("hello")).expect("latin layout");
        assert!(!lazy.system_fonts_loaded());

        lazy.layout(params("\u{10ffff}"))
            .expect("missing glyph layout");
        assert!(lazy.system_fonts_loaded());

        let mut lazy_unknown = Engine::new(true, &[]).expect("lazy engine");
        let mut p = params("hello");
        p.family = "Definitely Not A Font".to_string();

        lazy_unknown.layout(p).expect("unknown family layout");
        assert!(lazy_unknown.system_fonts_loaded());

        let mut disabled = Engine::new(false, &[]).expect("disabled engine");
        disabled.layout(params("\u{10ffff}")).expect("tofu");
        assert!(!disabled.system_fonts_loaded());
    }

    #[test]
    fn glyphs_are_shaped_with_hinting_off() {
        let mut engine = engine();
        let shaped = engine.layout(params("hello")).expect("layout");

        assert!(shaped
            .buffer
            .layout_runs()
            .all(|run| run.glyphs.iter().all(|glyph| glyph
                .cache_key_flags
                .contains(CacheKeyFlags::DISABLE_HINTING))));
    }
}
