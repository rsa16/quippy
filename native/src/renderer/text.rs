//! Text rendering uses glyphon to rasterize glyph runs. Direct runs are grouped
//! into draws; runs that need non-uniform scaling or translucent color glyphs
//! use a separate texture layer, composited in paint order.

use std::collections::HashMap;
use std::sync::{Arc, Mutex, MutexGuard};

use glyphon::{
    cosmic_text::fontdb, Cache, Color, FontSystem, Resolution, SwashCache, TextArea, TextAtlas,
    TextBounds, TextRenderer, Viewport,
};

use super::scene::{Glyphs, Rect};
use super::session::{catching, Failure};
use crate::engine::{is_color_glyph, Engine, ShapedParagraph};

/// Maximum width or height of a glyph atlas.
pub const MAX_ATLAS_DIMENSION: u32 = 8192;

/// A glyph draw in paint order.
#[derive(Clone, Copy, Debug)]
pub enum TextDraw {
    /// Draw directly with the renderer at this index.
    Direct(usize),
    /// Composite the layer at this index onto the frame.
    Layer(usize),
}

struct Layer {
    view: wgpu::TextureView,
    renderer: usize,
    viewport: Viewport,
    bind_group: wgpu::BindGroup,
    quad: wgpu::Buffer,
}

/// A glyph run positioned and scaled in device pixels.
#[derive(Clone, Copy)]
struct Placement {
    /// Paragraph's top-left position in device pixels.
    left: f32,
    top: f32,
    /// Device pixels per logical paragraph unit on each axis.
    scale_x: f32,
    scale_y: f32,
    /// Clipping rectangle in target pixels.
    bounds: TextBounds,
    alpha: f32,
}

pub struct Text {
    engine: Arc<Mutex<Engine>>,
    swash: SwashCache,
    /// Cached color-glyph checks, keyed by font and glyph ID.
    color_glyphs: HashMap<(fontdb::ID, u16), bool>,
    cache: Cache,
    viewport: Viewport,
    atlas: TextAtlas,
    /// Renderers reused across frames; each holds one prepared draw.
    renderers: Vec<TextRenderer>,
    used: usize,
    layers: Vec<Layer>,
    compositor: wgpu::RenderPipeline,
    sampler: wgpu::Sampler,
    format: wgpu::TextureFormat,
    max_dimension: u32,
}

fn failed(error: impl std::fmt::Display) -> Failure {
    Failure::Render(format!("failed to draw text: {error}"))
}

fn lock(engine: &Mutex<Engine>) -> Result<MutexGuard<'_, Engine>, Failure> {
    engine
        .lock()
        .map_err(|_| Failure::Render("native text engine lock is poisoned".into()))
}

fn place(glyphs: &Glyphs, scale: f32, width: u32, height: u32) -> Option<Placement> {
    let transform = glyphs.state.transform;
    let (origin_x, origin_y) = glyphs.origin;
    let scale_x = scale * transform.scale_x;
    let scale_y = scale * transform.scale_y;
    let left = scale * (transform.scale_x * origin_x + transform.translate_x);
    let top = scale * (transform.scale_y * origin_y + transform.translate_y);

    let mut bounds = Rect {
        x: 0.0,
        y: 0.0,
        width: width as f32,
        height: height as f32,
    };

    if let Some(clip) = glyphs.state.clip {
        bounds = bounds.intersect(&Rect {
            x: clip.x * scale,
            y: clip.y * scale,
            width: clip.width * scale,
            height: clip.height * scale,
        });
    }

    // cosmic-text may lay out a line past `max_lines`; never paint it.
    let paragraph = &glyphs.paragraph;

    if paragraph.buffer.layout_runs().count() > paragraph.lines.len() {
        let bottom = top + scale_y * paragraph.size.1;
        bounds.height = (bottom.min(bounds.y + bounds.height) - bounds.y).max(0.0);
    }

    let bounds = TextBounds {
        left: bounds.x.round() as i32,
        top: bounds.y.round() as i32,
        right: (bounds.x + bounds.width).round() as i32,
        bottom: (bounds.y + bounds.height).round() as i32,
    };
    let alpha = glyphs.color[3] * glyphs.state.opacity;
    let visible = bounds.left < bounds.right && bounds.top < bounds.bottom && alpha > 0.0;

    visible.then_some(Placement {
        left,
        top,
        scale_x,
        scale_y,
        bounds,
        alpha,
    })
}

/// Return the clipped bounds around the paragraph's glyphs. Extend by one font
/// size to include glyphs that overhang their line boxes.
fn inked(paragraph: &ShapedParagraph, placement: &Placement) -> TextBounds {
    let pad = paragraph.params.size.get();
    let lines = &paragraph.lines;
    let left = lines.iter().fold(0.0f32, |left, line| left.min(line.x));
    let right = lines
        .iter()
        .fold(0.0f32, |right, line| right.max(line.x + line.width));
    let x = |local: f32| placement.left + placement.scale_x * local;
    let y = |local: f32| placement.top + placement.scale_y * local;
    let bounds = placement.bounds;

    TextBounds {
        left: bounds.left.max(x(left - pad).floor() as i32),
        top: bounds.top.max(y(-pad).floor() as i32),
        right: bounds.right.min(x(right + pad).ceil() as i32),
        bottom: bounds.bottom.min(y(paragraph.size.1 + pad).ceil() as i32),
    }
}

fn text_color([r, g, b, _]: [f32; 4], alpha: f32) -> Color {
    let byte = |channel: f32| (channel * 255.0).round() as u8;
    Color::rgba(byte(r), byte(g), byte(b), byte(alpha))
}

fn create_compositor(device: &wgpu::Device, format: wgpu::TextureFormat) -> wgpu::RenderPipeline {
    let shader = device.create_shader_module(wgpu::include_wgsl!("layer.wgsl"));
    let attributes = wgpu::vertex_attr_array![0 => Float32x4, 1 => Float32x3];

    device.create_render_pipeline(&wgpu::RenderPipelineDescriptor {
        label: Some("quippy text layer"),
        layout: None,
        vertex: wgpu::VertexState {
            module: &shader,
            entry_point: Some("vs"),
            compilation_options: Default::default(),
            buffers: &[Some(wgpu::VertexBufferLayout {
                array_stride: 7 * size_of::<f32>() as u64,
                step_mode: wgpu::VertexStepMode::Instance,
                attributes: &attributes,
            })],
        },
        primitive: wgpu::PrimitiveState {
            topology: wgpu::PrimitiveTopology::TriangleStrip,
            ..Default::default()
        },
        depth_stencil: None,
        multisample: Default::default(),
        fragment: Some(wgpu::FragmentState {
            module: &shader,
            entry_point: Some("fs"),
            compilation_options: Default::default(),
            targets: &[Some(wgpu::ColorTargetState {
                format,
                blend: Some(wgpu::BlendState::PREMULTIPLIED_ALPHA_BLENDING),
                write_mask: wgpu::ColorWrites::ALL,
            })],
        }),
        multiview_mask: None,
        cache: None,
    })
}

/// Layer texture dimensions and the scale used to map it onto the frame.
struct LayerSizing {
    /// Glyph rasterization scale within the layer.
    raster: f32,
    /// Device pixels represented by each layer pixel on each axis.
    stretch: (f32, f32),
    /// Layer texture dimensions in pixels.
    size: (u32, u32),
    /// Used texture dimensions in pixels.
    used: (f32, f32),
}

/// Choose a raster scale, reducing it if needed to keep the texture for `bounds`
/// within `max_dimension`.
fn size_layer(bounds: TextBounds, placement: &Placement, max_dimension: u32) -> LayerSizing {
    let covered = (
        (bounds.right - bounds.left) as f32,
        (bounds.bottom - bounds.top) as f32,
    );
    let limit = max_dimension as f32;
    let raster = placement
        .scale_x
        .max(placement.scale_y)
        .min(placement.scale_x * limit / covered.0)
        .min(placement.scale_y * limit / covered.1);
    let stretch = (placement.scale_x / raster, placement.scale_y / raster);
    let used = (covered.0 / stretch.0, covered.1 / stretch.1);
    let size = (
        (used.0.ceil() as u32).clamp(1, max_dimension),
        (used.1.ceil() as u32).clamp(1, max_dimension),
    );

    LayerSizing {
        raster,
        stretch,
        size,
        used,
    }
}

/// Build the quad data consumed by `layer.wgsl`. `bounds` are target pixels;
/// `uv_max` marks the used part of the texture.
fn composite_quad(
    device: &wgpu::Device,
    queue: &wgpu::Queue,
    bounds: TextBounds,
    target: Resolution,
    uv_max: (f32, f32),
    opacity: f32,
) -> wgpu::Buffer {
    let ndc_x = |x: i32| x as f32 / target.width as f32 * 2.0 - 1.0;
    let ndc_y = |y: i32| 1.0 - y as f32 / target.height as f32 * 2.0;
    let instance: Vec<u8> = [
        ndc_x(bounds.left),
        ndc_y(bounds.top),
        ndc_x(bounds.right),
        ndc_y(bounds.bottom),
        uv_max.0,
        uv_max.1,
        opacity,
    ]
    .into_iter()
    .flat_map(f32::to_ne_bytes)
    .collect();
    let quad = device.create_buffer(&wgpu::BufferDescriptor {
        label: Some("quippy text layer quad"),
        size: instance.len() as u64,
        usage: wgpu::BufferUsages::VERTEX | wgpu::BufferUsages::COPY_DST,
        mapped_at_creation: false,
    });
    queue.write_buffer(&quad, 0, &instance);

    quad
}

impl Text {
    pub fn new(
        device: &wgpu::Device,
        queue: &wgpu::Queue,
        format: wgpu::TextureFormat,
        engine: Arc<Mutex<Engine>>,
    ) -> Self {
        let cache = Cache::new(device);

        Self {
            engine,
            swash: SwashCache::new(),
            color_glyphs: HashMap::new(),
            viewport: Viewport::new(device, &cache),
            atlas: TextAtlas::new(device, queue, &cache, format),
            cache,
            renderers: Vec::new(),
            used: 0,
            layers: Vec::new(),
            compositor: create_compositor(device, format),
            sampler: device.create_sampler(&wgpu::SamplerDescriptor {
                mag_filter: wgpu::FilterMode::Linear,
                min_filter: wgpu::FilterMode::Linear,
                ..Default::default()
            }),
            format,
            max_dimension: device.limits().max_texture_dimension_2d,
        }
    }

    /// Discard draw and layer records from the previous frame.
    pub fn begin_frame(&mut self) {
        self.used = 0;
        self.layers.clear();
    }

    /// Remove atlas glyphs that have not been used since the previous trim.
    pub fn trim(&mut self) {
        self.atlas.trim();
    }

    /// Prepare runs for a `width` by `height` pixel target and append draws in
    /// paint order.
    pub fn prepare(
        &mut self,
        device: &wgpu::Device,
        queue: &wgpu::Queue,
        runs: &[&Glyphs],
        scale: f32,
        (width, height): (u32, u32),
        draws: &mut Vec<TextDraw>,
    ) -> Result<(), Failure> {
        let engine = Arc::clone(&self.engine);
        let mut engine = lock(&engine)?;
        let fonts = engine.font_system_mut();

        // Caught while the lock is held, so that a panic here does not poison
        // the engine that layout shares.
        catching(|| self.prepare_with(device, queue, fonts, runs, scale, (width, height), draws))
            .unwrap_or_else(|message| Err(Failure::Render(message)))
    }

    fn has_color_glyphs(&mut self, paragraph: &ShapedParagraph, fonts: &mut FontSystem) -> bool {
        paragraph.buffer.layout_runs().any(|run| {
            run.glyphs.iter().any(|glyph| {
                *self
                    .color_glyphs
                    .entry((glyph.font_id, glyph.glyph_id))
                    .or_insert_with(|| is_color_glyph(&mut self.swash, fonts, glyph))
            })
        })
    }

    #[allow(clippy::too_many_arguments)]
    fn prepare_with(
        &mut self,
        device: &wgpu::Device,
        queue: &wgpu::Queue,
        fonts: &mut FontSystem,
        runs: &[&Glyphs],
        scale: f32,
        (width, height): (u32, u32),
        draws: &mut Vec<TextDraw>,
    ) -> Result<(), Failure> {
        self.viewport.update(queue, Resolution { width, height });
        let mut direct = Vec::new();

        for &glyphs in runs {
            let Some(placement) = place(glyphs, scale, width, height) else {
                continue;
            };

            let paragraph = &glyphs.paragraph;
            let raster = placement.scale_x.max(placement.scale_y);

            // Rasterizing far past the atlas limit could exhaust host memory.
            if paragraph.params.size.get() * raster > 2.0 * self.max_dimension as f32 {
                return Err(failed("glyph atlas is full"));
            }

            let stretched = (placement.scale_x - placement.scale_y).abs() > 1e-4 * raster;
            let faded_color = placement.alpha < 1.0 && self.has_color_glyphs(paragraph, fonts);

            if stretched || faded_color {
                self.flush(device, queue, fonts, &mut direct, draws)?;
                self.prepare_layer(device, queue, fonts, glyphs, placement, draws)?;
                continue;
            }

            direct.push(TextArea {
                buffer: &paragraph.buffer,
                left: placement.left,
                top: placement.top,
                scale: placement.scale_y,
                bounds: placement.bounds,
                default_color: text_color(glyphs.color, placement.alpha),
                custom_glyphs: &[],
            });
        }

        self.flush(device, queue, fonts, &mut direct, draws)
    }

    fn next_renderer(&mut self, device: &wgpu::Device) -> usize {
        if self.used == self.renderers.len() {
            self.renderers.push(TextRenderer::new(
                &mut self.atlas,
                device,
                Default::default(),
                None,
            ));
        }

        self.used += 1;
        self.used - 1
    }

    /// Prepare the pending direct areas as a single draw.
    fn flush(
        &mut self,
        device: &wgpu::Device,
        queue: &wgpu::Queue,
        fonts: &mut FontSystem,
        areas: &mut Vec<TextArea<'_>>,
        draws: &mut Vec<TextDraw>,
    ) -> Result<(), Failure> {
        if areas.is_empty() {
            return Ok(());
        }

        let index = self.next_renderer(device);
        self.renderers[index]
            .prepare(
                device,
                queue,
                fonts,
                &mut self.atlas,
                &self.viewport,
                areas.drain(..),
                &mut self.swash,
            )
            .map_err(failed)?;
        draws.push(TextDraw::Direct(index));

        Ok(())
    }

    /// Rasterize one run into a texture using the larger of its two scales.
    fn prepare_layer(
        &mut self,
        device: &wgpu::Device,
        queue: &wgpu::Queue,
        fonts: &mut FontSystem,
        glyphs: &Glyphs,
        placement: Placement,
        draws: &mut Vec<TextDraw>,
    ) -> Result<(), Failure> {
        let bounds = inked(&glyphs.paragraph, &placement);

        if bounds.left >= bounds.right || bounds.top >= bounds.bottom {
            return Ok(());
        }

        let LayerSizing {
            raster,
            stretch,
            size,
            used,
        } = size_layer(bounds, &placement, self.max_dimension);

        let view = device
            .create_texture(&wgpu::TextureDescriptor {
                label: Some("quippy text layer"),
                size: wgpu::Extent3d {
                    width: size.0,
                    height: size.1,
                    depth_or_array_layers: 1,
                },
                mip_level_count: 1,
                sample_count: 1,
                dimension: wgpu::TextureDimension::D2,
                format: self.format,
                usage: wgpu::TextureUsages::RENDER_ATTACHMENT
                    | wgpu::TextureUsages::TEXTURE_BINDING,
                view_formats: &[],
            })
            .create_view(&Default::default());

        let mut viewport = Viewport::new(device, &self.cache);
        viewport.update(
            queue,
            Resolution {
                width: size.0,
                height: size.1,
            },
        );

        let renderer = self.next_renderer(device);
        // Opacity is applied when compositing, so that it reaches color glyphs.
        let area = TextArea {
            buffer: &glyphs.paragraph.buffer,
            left: (placement.left - bounds.left as f32) / stretch.0,
            top: (placement.top - bounds.top as f32) / stretch.1,
            scale: raster,
            bounds: TextBounds {
                left: 0,
                top: 0,
                right: size.0 as i32,
                bottom: size.1 as i32,
            },
            default_color: text_color(glyphs.color, 1.0),
            custom_glyphs: &[],
        };
        self.renderers[renderer]
            .prepare(
                device,
                queue,
                fonts,
                &mut self.atlas,
                &viewport,
                [area],
                &mut self.swash,
            )
            .map_err(failed)?;

        let bind_group = device.create_bind_group(&wgpu::BindGroupDescriptor {
            label: Some("quippy text layer"),
            layout: &self.compositor.get_bind_group_layout(0),
            entries: &[
                wgpu::BindGroupEntry {
                    binding: 0,
                    resource: wgpu::BindingResource::TextureView(&view),
                },
                wgpu::BindGroupEntry {
                    binding: 1,
                    resource: wgpu::BindingResource::Sampler(&self.sampler),
                },
            ],
        });

        let uv_max = (used.0 / size.0 as f32, used.1 / size.1 as f32);
        let quad = composite_quad(
            device,
            queue,
            bounds,
            self.viewport.resolution(),
            uv_max,
            placement.alpha,
        );

        draws.push(TextDraw::Layer(self.layers.len()));
        self.layers.push(Layer {
            view,
            renderer,
            viewport,
            bind_group,
            quad,
        });

        Ok(())
    }

    /// Render each temporary text layer before the frame's main pass.
    pub fn encode_layers(&self, encoder: &mut wgpu::CommandEncoder) -> Result<(), Failure> {
        for layer in &self.layers {
            let mut pass = encoder.begin_render_pass(&wgpu::RenderPassDescriptor {
                label: Some("quippy text layer"),
                color_attachments: &[Some(wgpu::RenderPassColorAttachment {
                    view: &layer.view,
                    depth_slice: None,
                    resolve_target: None,
                    ops: wgpu::Operations {
                        load: wgpu::LoadOp::Clear(wgpu::Color::TRANSPARENT),
                        store: wgpu::StoreOp::Store,
                    },
                })],
                depth_stencil_attachment: None,
                timestamp_writes: None,
                occlusion_query_set: None,
                multiview_mask: None,
            });
            self.renderers[layer.renderer]
                .render(&self.atlas, &layer.viewport, &mut pass)
                .map_err(failed)?;
        }

        Ok(())
    }

    /// Draw one prepared text entry in the frame's render pass.
    pub fn draw(&self, draw: TextDraw, pass: &mut wgpu::RenderPass<'_>) -> Result<(), Failure> {
        match draw {
            TextDraw::Direct(index) => self.renderers[index]
                .render(&self.atlas, &self.viewport, pass)
                .map_err(failed)?,
            TextDraw::Layer(index) => {
                let layer = &self.layers[index];
                pass.set_pipeline(&self.compositor);
                pass.set_bind_group(0, &layer.bind_group, &[]);
                pass.set_vertex_buffer(0, layer.quad.slice(..));
                pass.draw(0..4, 0..1);
            }
        }

        Ok(())
    }
}
