//! Offscreen Vulkan target: clear, solid quads and RGBA8 readback.

use std::future::Future;
use std::pin::pin;
use std::sync::{Arc, Mutex, PoisonError};
use std::task::{Context, Poll, Waker};

use super::scene::{Cache, Fill, Rect, Update};
use super::session::{reserved, Failure, Resource};

pub const FORMAT: wgpu::TextureFormat = wgpu::TextureFormat::Rgba8UnormSrgb;
/// Position `[x, y]` and color `[r, g, b, a]` as `f32`.
const VERTEX_BYTES: usize = 6 * size_of::<f32>();

const UNAVAILABLE: &str = "no usable Vulkan adapter: Quippy needs the Vulkan loader (libvulkan1) \
    and a Vulkan driver ICD (a GPU driver, or lavapipe from mesa-vulkan-drivers); \
    there is no CPU or GL fallback";

const SHADER: &str = "
struct Vertex {
    @builtin(position) position: vec4<f32>,
    @location(0) color: vec4<f32>,
};

@vertex
fn vs(@location(0) position: vec2<f32>, @location(1) color: vec4<f32>) -> Vertex {
    return Vertex(vec4<f32>(position, 0.0, 1.0), color);
}

@fragment
fn fs(vertex: Vertex) -> @location(0) vec4<f32> {
    return vertex.color;
}
";

struct Target {
    texture: wgpu::Texture,
    width: u32,
    height: u32,
}

/// Device, pipeline, target and the retained cache of one offscreen renderer.
pub struct Offscreen {
    device: wgpu::Device,
    queue: wgpu::Queue,
    pipeline: wgpu::RenderPipeline,
    /// `None` when either extent is zero.
    target: Option<Target>,
    scale: f32,
    background: wgpu::Color,
    cache: Cache,
    drawn: bool,
    lost: Arc<Mutex<Option<String>>>,
}

pub struct AdapterSummary {
    pub name: String,
    pub device_type: &'static str,
}

impl Resource for Offscreen {
    fn lost(&self) -> Option<String> {
        self.lost
            .lock()
            .unwrap_or_else(PoisonError::into_inner)
            .clone()
    }
}

/// Native wgpu futures resolve without an external executor.
fn block_on<F: Future>(future: F) -> F::Output {
    let mut context = Context::from_waker(Waker::noop());
    let mut future = pin!(future);
    loop {
        if let Poll::Ready(output) = future.as_mut().poll(&mut context) {
            return output;
        }

        std::thread::yield_now();
    }
}

fn linear(channel: f32) -> f32 {
    if channel <= 0.04045 {
        channel / 12.92
    } else {
        ((channel + 0.055) / 1.055).powf(2.4)
    }
}

/// Two triangles per visible fill, in normalized device coordinates with
/// premultiplied linear color, as vertex buffer bytes.
fn vertices(fills: &[Fill], scale: f32, width: f32, height: f32) -> Result<Vec<u8>, Failure> {
    // Intersecting in logical pixels keeps every value that gets scaled bounded.
    let viewport = Rect {
        x: 0.0,
        y: 0.0,
        width: width / scale,
        height: height / scale,
    };
    let mut bytes =
        reserved(fills.len().saturating_mul(6 * VERTEX_BYTES)).map_err(Failure::Memory)?;

    for fill in fills {
        let mut rect = fill.state.transform.map(&fill.rect);

        if let Some(clip) = fill.state.clip {
            rect = rect.intersect(&clip);
        }

        let rect = rect.intersect(&viewport);

        if !(rect.width > 0.0 && rect.height > 0.0) {
            continue;
        }

        let left = rect.x * scale / width * 2.0 - 1.0;
        let right = (rect.x + rect.width) * scale / width * 2.0 - 1.0;
        let top = 1.0 - rect.y * scale / height * 2.0;
        let bottom = 1.0 - (rect.y + rect.height) * scale / height * 2.0;
        let [r, g, b, a] = fill.color;
        let alpha = a * fill.state.opacity;
        let color = [
            linear(r) * alpha,
            linear(g) * alpha,
            linear(b) * alpha,
            alpha,
        ];

        for [x, y] in [
            [left, top],
            [left, bottom],
            [right, top],
            [right, top],
            [left, bottom],
            [right, bottom],
        ] {
            for value in [x, y].into_iter().chain(color) {
                bytes.extend(value.to_ne_bytes());
            }
        }
    }

    Ok(bytes)
}

fn create_pipeline(device: &wgpu::Device) -> wgpu::RenderPipeline {
    let shader = device.create_shader_module(wgpu::ShaderModuleDescriptor {
        label: Some("quippy solid fill"),
        source: wgpu::ShaderSource::Wgsl(SHADER.into()),
    });
    let attributes = wgpu::vertex_attr_array![0 => Float32x2, 1 => Float32x4];

    device.create_render_pipeline(&wgpu::RenderPipelineDescriptor {
        label: Some("quippy solid fill"),
        layout: None,
        vertex: wgpu::VertexState {
            module: &shader,
            entry_point: Some("vs"),
            compilation_options: Default::default(),
            buffers: &[Some(wgpu::VertexBufferLayout {
                array_stride: VERTEX_BYTES as u64,
                step_mode: wgpu::VertexStepMode::Vertex,
                attributes: &attributes,
            })],
        },
        primitive: Default::default(),
        depth_stencil: None,
        multisample: Default::default(),
        fragment: Some(wgpu::FragmentState {
            module: &shader,
            entry_point: Some("fs"),
            compilation_options: Default::default(),
            targets: &[Some(wgpu::ColorTargetState {
                format: FORMAT,
                blend: Some(wgpu::BlendState::PREMULTIPLIED_ALPHA_BLENDING),
                write_mask: wgpu::ColorWrites::ALL,
            })],
        }),
        multiview_mask: None,
        cache: None,
    })
}

impl Offscreen {
    pub fn new(
        width: u32,
        height: u32,
        scale: f32,
        background: [f32; 4],
    ) -> Result<(Self, AdapterSummary), Failure> {
        let mut descriptor = wgpu::InstanceDescriptor::new_without_display_handle();
        descriptor.backends = wgpu::Backends::VULKAN;
        let instance = wgpu::Instance::new(descriptor);
        let adapter = block_on(instance.request_adapter(&wgpu::RequestAdapterOptions {
            power_preference: wgpu::PowerPreference::HighPerformance,
            ..Default::default()
        }))
        .map_err(|error| Failure::Unavailable(format!("{UNAVAILABLE} ({error})")))?;
        let (device, queue) = block_on(adapter.request_device(&wgpu::DeviceDescriptor {
            label: Some("quippy"),
            required_limits: adapter.limits(),
            ..Default::default()
        }))
        .map_err(|error| Failure::Init(format!("failed to create the Vulkan device: {error}")))?;

        let lost = Arc::new(Mutex::new(None));
        let slot = Arc::clone(&lost);
        device.set_device_lost_callback(move |reason, message| {
            if reason != wgpu::DeviceLostReason::Destroyed {
                let mut slot = slot.lock().unwrap_or_else(PoisonError::into_inner);
                *slot = Some(format!("GPU device lost: {message}"));
            }
        });

        let pipeline = create_pipeline(&device);

        let target = (width > 0 && height > 0).then(|| Target {
            texture: device.create_texture(&wgpu::TextureDescriptor {
                label: Some("quippy offscreen target"),
                size: wgpu::Extent3d {
                    width,
                    height,
                    depth_or_array_layers: 1,
                },
                mip_level_count: 1,
                sample_count: 1,
                dimension: wgpu::TextureDimension::D2,
                format: FORMAT,
                usage: wgpu::TextureUsages::RENDER_ATTACHMENT | wgpu::TextureUsages::COPY_SRC,
                view_formats: &[],
            }),
            width,
            height,
        });

        let adapter_info = adapter.get_info();
        let device_type = match adapter_info.device_type {
            wgpu::DeviceType::DiscreteGpu => "discrete_gpu",
            wgpu::DeviceType::IntegratedGpu => "integrated_gpu",
            wgpu::DeviceType::VirtualGpu => "virtual_gpu",
            wgpu::DeviceType::Cpu => "software",
            wgpu::DeviceType::Other => "other",
        };
        let [r, g, b, _] = background;

        let offscreen = Self {
            device,
            queue,
            pipeline,
            target,
            scale,
            // The target is opaque, so the background's alpha does not apply.
            background: wgpu::Color {
                r: linear(r).into(),
                g: linear(g).into(),
                b: linear(b).into(),
                a: 1.0,
            },
            cache: Cache::default(),
            drawn: false,
            lost,
        };
        let summary = AdapterSummary {
            name: adapter_info.name,
            device_type,
        };

        Ok((offscreen, summary))
    }

    /// Draw `fills`. Returns false when there is no area to draw into.
    pub fn render(&mut self, fills: &[Fill]) -> Result<bool, Failure> {
        for fill in fills {
            fill.validate().map_err(Failure::Render)?;
        }

        let vertices = self.encode(fills)?;

        Ok(self.draw(&vertices))
    }

    /// Apply one retained transaction, then draw the frame it describes.
    pub fn update(&mut self, update: Update) -> Result<bool, Failure> {
        let (cache, fills) = self.cache.prepare(update).map_err(Failure::Render)?;
        let vertices = self.encode(&fills)?;

        self.cache = cache;
        Ok(self.draw(&vertices))
    }

    fn encode(&self, fills: &[Fill]) -> Result<Vec<u8>, Failure> {
        match &self.target {
            Some(target) => vertices(fills, self.scale, target.width as f32, target.height as f32),
            None => Ok(Vec::new()),
        }
    }

    fn draw(&mut self, vertices: &[u8]) -> bool {
        let Some(target) = &self.target else {
            return false;
        };

        let buffer = (!vertices.is_empty()).then(|| {
            let buffer = self.device.create_buffer(&wgpu::BufferDescriptor {
                label: Some("quippy vertices"),
                size: vertices.len() as u64,
                usage: wgpu::BufferUsages::VERTEX | wgpu::BufferUsages::COPY_DST,
                mapped_at_creation: false,
            });
            self.queue.write_buffer(&buffer, 0, vertices);
            buffer
        });

        let view = target.texture.create_view(&Default::default());
        let mut encoder = self.device.create_command_encoder(&Default::default());
        {
            let mut pass = encoder.begin_render_pass(&wgpu::RenderPassDescriptor {
                label: Some("quippy frame"),
                color_attachments: &[Some(wgpu::RenderPassColorAttachment {
                    view: &view,
                    depth_slice: None,
                    resolve_target: None,
                    ops: wgpu::Operations {
                        load: wgpu::LoadOp::Clear(self.background),
                        store: wgpu::StoreOp::Store,
                    },
                })],
                depth_stencil_attachment: None,
                timestamp_writes: None,
                occlusion_query_set: None,
                multiview_mask: None,
            });

            if let Some(buffer) = &buffer {
                pass.set_pipeline(&self.pipeline);
                pass.set_vertex_buffer(0, buffer.slice(..));
                pass.draw(0..(vertices.len() / VERTEX_BYTES) as u32, 0..1);
            }
        }

        self.queue.submit([encoder.finish()]);
        self.drawn = true;
        true
    }

    /// The last drawn frame as tightly packed, top-left origin RGBA8.
    pub fn readback(&self) -> Result<Vec<u8>, Failure> {
        let Some(target) = self.target.as_ref().filter(|_| self.drawn) else {
            return Err(Failure::Render(
                "readback_rgba() needs a drawn, non-zero-size frame".into(),
            ));
        };

        let row = target.width as usize * 4;
        let padded = row.next_multiple_of(wgpu::COPY_BYTES_PER_ROW_ALIGNMENT as usize);
        let buffer = self.device.create_buffer(&wgpu::BufferDescriptor {
            label: Some("quippy readback"),
            size: (padded * target.height as usize) as u64,
            usage: wgpu::BufferUsages::MAP_READ | wgpu::BufferUsages::COPY_DST,
            mapped_at_creation: false,
        });

        let mut encoder = self.device.create_command_encoder(&Default::default());
        encoder.copy_texture_to_buffer(
            target.texture.as_image_copy(),
            wgpu::TexelCopyBufferInfo {
                buffer: &buffer,
                layout: wgpu::TexelCopyBufferLayout {
                    offset: 0,
                    bytes_per_row: Some(padded as u32),
                    rows_per_image: None,
                },
            },
            target.texture.size(),
        );

        self.queue.submit([encoder.finish()]);

        let failed = |error: String| Failure::Render(format!("readback failed: {error}"));
        let slice = buffer.slice(..);
        let (sender, receiver) = std::sync::mpsc::channel();
        slice.map_async(wgpu::MapMode::Read, move |result| {
            let _ = sender.send(result);
        });
        self.device
            .poll(wgpu::PollType::wait_indefinitely())
            .map_err(|error| failed(error.to_string()))?;
        receiver
            .recv()
            .map_err(|error| failed(error.to_string()))?
            .map_err(|error| failed(error.to_string()))?;

        let mapped = slice
            .get_mapped_range()
            .map_err(|error| failed(error.to_string()))?;

        let mut pixels = reserved(row * target.height as usize).map_err(Failure::Memory)?;

        for line in mapped.chunks(padded) {
            pixels.extend_from_slice(&line[..row]);
        }

        Ok(pixels)
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::renderer::session::Session;

    /// Without an adapter the test is skipped, unless strict mode requires one.
    fn offscreen(width: u32) -> Option<Session<Offscreen>> {
        let strict = std::env::var("QUIPPY_TEST_STRICT_VULKAN").is_ok_and(|value| value == "1");

        match Offscreen::new(width, 1, 1.0, [0.0; 4]) {
            Ok((offscreen, _)) => Some(Session::new(offscreen)),
            Err(Failure::Unavailable(message)) if !strict => {
                eprintln!("skipped: {message}");
                None
            }
            Err(failure) => panic!("{failure:?}"),
        }
    }

    #[test]
    fn wgpu_validation_panic_on_a_live_renderer_is_translated() {
        let Some(session) = offscreen(1) else {
            return;
        };

        let result = session.run(|offscreen| {
            let _ = offscreen.device.create_buffer(&wgpu::BufferDescriptor {
                label: None,
                size: u64::MAX,
                usage: wgpu::BufferUsages::VERTEX,
                mapped_at_creation: false,
            });
            Ok(())
        });

        assert!(matches!(result, Err(Failure::Render(_))), "{result:?}");
        assert_eq!(session.run(|_| Ok(())), Err(Failure::Closed));
    }
}
