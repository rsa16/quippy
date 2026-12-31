//! GPU textures for decoded images, uploaded on first paint and kept until the
//! renderer is dropped. This module also prepares the quads used to draw them.

use std::borrow::Cow;
use std::collections::HashMap;

use super::batch::linear;
use super::scene::{ImageDraw, Rect};
use super::session::Failure;
use crate::images::DecodedImage;

/// An image instance stores its bounds as `[left, top, right, bottom]` in
/// normalized device coordinates, then the matching texture coordinates, and
/// finally its opacity.
pub type Instance = [f32; 9];

pub const INSTANCE_BYTES: usize = size_of::<Instance>();

/// The image quad for `draw`, scaled and clipped to the target. Returns `None`
/// when there are no visible pixels to draw.
pub fn instance(draw: &ImageDraw, scale: f32, width: f32, height: f32) -> Option<Instance> {
    let state = draw.state;
    let placed = state.transform.map(&draw.rect);
    let source = draw.source;

    let mut visible = placed.intersect(&Rect {
        x: 0.0,
        y: 0.0,
        width: width / scale,
        height: height / scale,
    });

    if let Some(clip) = state.clip {
        visible = visible.intersect(&clip);
    }

    let empty = |rect: &Rect| !(rect.width > 0.0 && rect.height > 0.0);

    if empty(&visible) || empty(&source) || state.opacity == 0.0 {
        return None;
    }

    let image = &draw.image;
    let u = |x: f32| (source.x + (x - placed.x) / placed.width * source.width) / image.width as f32;
    let v =
        |y: f32| (source.y + (y - placed.y) / placed.height * source.height) / image.height as f32;
    let (right, bottom) = (visible.x + visible.width, visible.y + visible.height);

    Some([
        visible.x * scale / width * 2.0 - 1.0,
        1.0 - visible.y * scale / height * 2.0,
        right * scale / width * 2.0 - 1.0,
        1.0 - bottom * scale / height * 2.0,
        u(visible.x),
        v(visible.y),
        u(right),
        v(bottom),
        state.opacity,
    ])
}

fn encoded(channel: f32) -> f32 {
    if channel <= 0.003_130_8 {
        channel * 12.92
    } else {
        1.055 * channel.powf(1.0 / 2.4) - 0.055
    }
}

/// Convert pixels so their RGB is premultiplied in linear light before they
/// are stored as sRGB. This keeps transparent pixels from tinting filtered edges.
fn premultiplied(rgba: &[u8]) -> Cow<'_, [u8]> {
    let (pixels, _) = rgba.as_chunks::<4>();

    if pixels.iter().all(|pixel| pixel[3] == u8::MAX) {
        return Cow::Borrowed(rgba);
    }

    let scaled = |channel: u8, alpha: u8| {
        let value = linear(f32::from(channel) / 255.0) * (f32::from(alpha) / 255.0);
        (encoded(value) * 255.0).round() as u8
    };

    Cow::Owned(
        pixels
            .iter()
            .flat_map(|&[r, g, b, a]| match a {
                u8::MAX => [r, g, b, a],
                _ => [scaled(r, a), scaled(g, a), scaled(b, a), a],
            })
            .collect(),
    )
}

pub struct Images {
    pipeline: wgpu::RenderPipeline,
    sampler: wgpu::Sampler,
    /// Textures keyed by decoded image id.
    textures: HashMap<u64, wgpu::BindGroup>,
}

impl Images {
    pub fn new(device: &wgpu::Device, format: wgpu::TextureFormat) -> Self {
        let shader = device.create_shader_module(wgpu::include_wgsl!("textures.wgsl"));
        let attributes = wgpu::vertex_attr_array![0 => Float32x4, 1 => Float32x4, 2 => Float32];

        let pipeline = device.create_render_pipeline(&wgpu::RenderPipelineDescriptor {
            label: Some("quippy images"),
            layout: None,
            vertex: wgpu::VertexState {
                module: &shader,
                entry_point: Some("vs"),
                compilation_options: Default::default(),
                buffers: &[Some(wgpu::VertexBufferLayout {
                    array_stride: INSTANCE_BYTES as u64,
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
        });
        // The default address mode is clamp-to-edge.
        let sampler = device.create_sampler(&wgpu::SamplerDescriptor {
            mag_filter: wgpu::FilterMode::Linear,
            min_filter: wgpu::FilterMode::Linear,
            ..Default::default()
        });

        Self {
            pipeline,
            sampler,
            textures: HashMap::new(),
        }
    }

    /// Upload `image` if its texture has not already been cached.
    pub fn upload(
        &mut self,
        device: &wgpu::Device,
        queue: &wgpu::Queue,
        image: &DecodedImage,
    ) -> Result<(), Failure> {
        if self.textures.contains_key(&image.id) {
            return Ok(());
        }

        let (width, height) = (image.width, image.height);
        let limit = device.limits().max_texture_dimension_2d;

        if width.max(height) > limit {
            return Err(Failure::Render(format!(
                "image {width}x{height} exceeds {limit} px per side"
            )));
        }

        let size = wgpu::Extent3d {
            width,
            height,
            depth_or_array_layers: 1,
        };
        let texture = device.create_texture(&wgpu::TextureDescriptor {
            label: Some("quippy image"),
            size,
            mip_level_count: 1,
            sample_count: 1,
            dimension: wgpu::TextureDimension::D2,
            format: wgpu::TextureFormat::Rgba8UnormSrgb,
            usage: wgpu::TextureUsages::TEXTURE_BINDING | wgpu::TextureUsages::COPY_DST,
            view_formats: &[],
        });
        queue.write_texture(
            texture.as_image_copy(),
            &premultiplied(&image.rgba),
            wgpu::TexelCopyBufferLayout {
                offset: 0,
                bytes_per_row: Some(width * 4),
                rows_per_image: None,
            },
            size,
        );

        let view = texture.create_view(&Default::default());
        let bind_group = device.create_bind_group(&wgpu::BindGroupDescriptor {
            label: Some("quippy image"),
            layout: &self.pipeline.get_bind_group_layout(0),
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
        self.textures.insert(image.id, bind_group);

        Ok(())
    }

    /// Draw instance `index` from `buffer` using image `id`'s texture.
    pub fn draw(
        &self,
        id: u64,
        buffer: &wgpu::Buffer,
        index: u32,
        pass: &mut wgpu::RenderPass<'_>,
    ) {
        pass.set_pipeline(&self.pipeline);
        pass.set_bind_group(0, &self.textures[&id], &[]);
        pass.set_vertex_buffer(0, buffer.slice(..));
        pass.draw(0..4, index..index + 1);
    }

    /// How many textures have been uploaded.
    #[cfg(test)]
    pub fn uploaded(&self) -> usize {
        self.textures.len()
    }
}

#[cfg(test)]
mod tests {
    use std::sync::Arc;

    use super::*;
    use crate::renderer::scene::{PaintState, Transform};

    /// The right half of a 4-by-2 image in a 10-by-10 box at (5, 5).
    fn draw() -> ImageDraw {
        ImageDraw {
            image: Arc::new(DecodedImage {
                id: 1,
                width: 4,
                height: 2,
                rgba: vec![255; 32],
            }),
            source: Rect {
                x: 2.0,
                y: 0.0,
                width: 2.0,
                height: 2.0,
            },
            rect: Rect {
                x: 5.0,
                y: 5.0,
                width: 10.0,
                height: 10.0,
            },
            state: PaintState {
                clip: None,
                opacity: 0.5,
                transform: Transform {
                    scale_x: 1.0,
                    scale_y: 1.0,
                    translate_x: 0.0,
                    translate_y: 0.0,
                },
            },
        }
    }

    #[test]
    fn clipping_crops_the_quad_and_its_texture_coordinates_together() {
        let mut clipped = draw();
        clipped.state.clip = Some(Rect {
            x: 10.0,
            y: 0.0,
            width: 100.0,
            height: 100.0,
        });

        let quad = instance(&clipped, 1.0, 20.0, 20.0).expect("visible");

        assert_eq!(quad, [0.0, 0.5, 0.5, -0.5, 0.75, 0.0, 1.0, 1.0, 0.5]);
    }

    #[test]
    fn invisible_images_have_no_quad() {
        let mut outside = draw();
        outside.rect.x = 100.0;
        let mut empty = draw();
        empty.source.width = 0.0;
        let mut transparent = draw();
        transparent.state.opacity = 0.0;

        for draw in [outside, empty, transparent] {
            assert_eq!(instance(&draw, 1.0, 20.0, 20.0), None);
        }
    }

    #[test]
    fn texels_are_premultiplied_in_linear_light() {
        let opaque = [10, 20, 30, 255];

        assert!(matches!(premultiplied(&opaque), Cow::Borrowed(_)));

        let mixed = [255, 255, 255, 128, 200, 100, 50, 0, 10, 20, 30, 255];

        assert_eq!(
            premultiplied(&mixed)[..],
            [188, 188, 188, 128, 0, 0, 0, 0, 10, 20, 30, 255]
        );
    }
}
