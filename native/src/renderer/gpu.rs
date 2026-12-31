//! Offscreen Vulkan target: clear, interleaved shapes, images and text, RGBA8
//! readback.

use std::future::Future;
use std::ops::Range;
use std::pin::pin;
use std::sync::{Arc, Mutex, PoisonError};
use std::task::{Context, Poll, Waker};

use super::batch::{instances, linear, Instance};
use super::scene::{Cache, Command, Glyphs, Shape, Update};
use super::session::{reserved, Failure, Resource};
use super::text::{Text, TextDraw, MAX_ATLAS_DIMENSION};
use super::textures::{self, Images, INSTANCE_BYTES};
use crate::engine::Engine;

pub const FORMAT: wgpu::TextureFormat = wgpu::TextureFormat::Rgba8UnormSrgb;
const UNAVAILABLE: &str = "no usable Vulkan adapter: Quippy needs the Vulkan loader (libvulkan1) \
    and a Vulkan driver ICD (a GPU driver, or lavapipe from mesa-vulkan-drivers); \
    there is no CPU or GL fallback";

/// A frame's draws in paint order.
#[derive(Default)]
struct Frame {
    instances: Vec<u8>,
    image_instances: Vec<u8>,
    batches: Vec<Batch>,
}

enum Batch {
    /// Instance indices of consecutive shapes.
    Shapes(Range<u32>),
    Text(TextDraw),
    Image {
        /// Index of the image instance to draw.
        index: u32,
        id: u64,
    },
}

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
    text: Text,
    images: Images,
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

fn create_pipeline(device: &wgpu::Device) -> wgpu::RenderPipeline {
    let shader = device.create_shader_module(wgpu::include_wgsl!("shape.wgsl"));
    let attributes = wgpu::vertex_attr_array![
        0 => Float32x4,
        1 => Float32x4,
        2 => Float32x2,
        3 => Float32x4,
        4 => Float32x3,
    ];

    device.create_render_pipeline(&wgpu::RenderPipelineDescriptor {
        label: Some("quippy shapes"),
        layout: None,
        vertex: wgpu::VertexState {
            module: &shader,
            entry_point: Some("vs"),
            compilation_options: Default::default(),
            buffers: &[Some(wgpu::VertexBufferLayout {
                array_stride: Instance::BYTES as u64,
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
        engine: Arc<Mutex<Engine>>,
    ) -> Result<(Self, AdapterSummary), Failure> {
        Self::with_max_dimension(
            width,
            height,
            scale,
            background,
            engine,
            MAX_ATLAS_DIMENSION,
        )
    }

    /// `max_dimension` caps the side of every texture, and so of glyph atlases.
    fn with_max_dimension(
        width: u32,
        height: u32,
        scale: f32,
        background: [f32; 4],
        engine: Arc<Mutex<Engine>>,
        max_dimension: u32,
    ) -> Result<(Self, AdapterSummary), Failure> {
        if width.max(height) > max_dimension {
            return Err(Failure::Init(format!(
                "render target {width}x{height} exceeds {max_dimension} px per side"
            )));
        }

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
            required_limits: {
                let mut limits = adapter.limits();
                limits.max_texture_dimension_2d =
                    limits.max_texture_dimension_2d.min(max_dimension);
                limits
            },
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
        let text = Text::new(&device, &queue, FORMAT, engine);

        let images = Images::new(&device, FORMAT);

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
            text,
            images,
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

    /// Draw `commands`. Returns false when there is no area to draw into.
    pub fn render(&mut self, commands: &[Command]) -> Result<bool, Failure> {
        for command in commands {
            command.validate().map_err(Failure::Render)?;
        }

        let frame = self.encode(commands)?;

        self.draw(&frame)
    }

    /// Apply one retained transaction, then draw the frame it describes.
    pub fn update(&mut self, update: Update) -> Result<bool, Failure> {
        let (cache, commands) = self.cache.prepare(update).map_err(Failure::Render)?;
        let frame = self.encode(&commands)?;

        self.cache = cache;
        self.draw(&frame)
    }

    /// Release atlas glyphs that recent frames did not use.
    pub fn trim(&mut self) {
        self.text.trim();
    }

    /// Pack shapes into instances and rasterize glyphs, keeping paint order.
    fn encode(&mut self, commands: &[Command]) -> Result<Frame, Failure> {
        let mut frame = Frame::default();
        let Some(target) = &self.target else {
            return Ok(frame);
        };
        let size = (target.width, target.height);
        self.text.begin_frame();

        let same_kind =
            |a: &Command, b: &Command| std::mem::discriminant(a) == std::mem::discriminant(b);

        for run in commands.chunk_by(same_kind) {
            match run[0] {
                Command::Shape(_) => self.encode_shapes(run, size, &mut frame)?,
                Command::Glyphs(_) => self.encode_glyphs(run, size, &mut frame)?,
                Command::Image(_) => self.encode_images(run, size, &mut frame)?,
            }
        }

        Ok(frame)
    }

    /// Append the batch for a run of shape commands.
    fn encode_shapes(
        &self,
        run: &[Command],
        (width, height): (u32, u32),
        frame: &mut Frame,
    ) -> Result<(), Failure> {
        let shapes: Vec<Shape> = run
            .iter()
            .filter_map(|command| match command {
                Command::Shape(shape) => Some(*shape),
                Command::Glyphs(_) | Command::Image(_) => None,
            })
            .collect();
        let first = (frame.instances.len() / Instance::BYTES) as u32;
        let bytes = instances(&shapes, self.scale, width as f32, height as f32)?;
        frame.instances.extend(bytes);
        let end = (frame.instances.len() / Instance::BYTES) as u32;
        frame.batches.push(Batch::Shapes(first..end));

        Ok(())
    }

    /// Append the draws for a run of glyph commands.
    fn encode_glyphs(
        &mut self,
        run: &[Command],
        size: (u32, u32),
        frame: &mut Frame,
    ) -> Result<(), Failure> {
        let glyphs: Vec<&Glyphs> = run
            .iter()
            .filter_map(|command| match command {
                Command::Glyphs(glyphs) => Some(glyphs),
                Command::Shape(_) | Command::Image(_) => None,
            })
            .collect();
        let mut draws = Vec::new();
        self.text.prepare(
            &self.device,
            &self.queue,
            &glyphs,
            self.scale,
            size,
            &mut draws,
        )?;
        frame.batches.extend(draws.into_iter().map(Batch::Text));

        Ok(())
    }

    /// Append the draws for a run of image commands, uploading new textures.
    fn encode_images(
        &mut self,
        run: &[Command],
        (width, height): (u32, u32),
        frame: &mut Frame,
    ) -> Result<(), Failure> {
        let image_draws = run.iter().filter_map(|command| match command {
            Command::Image(draw) => Some(draw),
            Command::Shape(_) | Command::Glyphs(_) => None,
        });

        for draw in image_draws {
            let Some(instance) = textures::instance(draw, self.scale, width as f32, height as f32)
            else {
                continue;
            };

            self.images.upload(&self.device, &self.queue, &draw.image)?;
            let index = (frame.image_instances.len() / INSTANCE_BYTES) as u32;
            frame
                .image_instances
                .extend(instance.into_iter().flat_map(f32::to_ne_bytes));
            frame.batches.push(Batch::Image {
                index,
                id: draw.image.id,
            });
        }

        Ok(())
    }

    /// A vertex buffer holding `bytes`, unless there are none.
    fn vertices(&self, bytes: &[u8]) -> Option<wgpu::Buffer> {
        (!bytes.is_empty()).then(|| {
            let buffer = self.device.create_buffer(&wgpu::BufferDescriptor {
                label: Some("quippy instances"),
                size: bytes.len() as u64,
                usage: wgpu::BufferUsages::VERTEX | wgpu::BufferUsages::COPY_DST,
                mapped_at_creation: false,
            });
            self.queue.write_buffer(&buffer, 0, bytes);
            buffer
        })
    }

    fn draw(&mut self, frame: &Frame) -> Result<bool, Failure> {
        let Some(target) = &self.target else {
            return Ok(false);
        };

        let buffer = self.vertices(&frame.instances);
        let image_buffer = self.vertices(&frame.image_instances);

        let view = target.texture.create_view(&Default::default());
        let mut encoder = self.device.create_command_encoder(&Default::default());
        self.text.encode_layers(&mut encoder)?;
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

            for batch in &frame.batches {
                match (batch, &buffer) {
                    (Batch::Shapes(range), Some(buffer)) => {
                        pass.set_pipeline(&self.pipeline);
                        pass.set_vertex_buffer(0, buffer.slice(..));
                        pass.draw(0..4, range.clone());
                    }
                    // Every shape in the frame was invisible.
                    (Batch::Shapes(_), None) => {}
                    (Batch::Text(draw), _) => self.text.draw(*draw, &mut pass)?,
                    (&Batch::Image { index, id }, _) => {
                        // Every image batch added an instance to this buffer.
                        if let Some(images) = &image_buffer {
                            self.images.draw(id, images, index, &mut pass);
                        }
                    }
                }
            }
        }

        self.queue.submit([encoder.finish()]);
        self.drawn = true;
        Ok(true)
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
    use crate::engine::{params, LayoutParams};
    use crate::images::{Source, Store};
    use crate::renderer::scene::{ImageDraw, PaintState, Rect, Transform};
    use crate::renderer::session::Session;

    /// Without an adapter the test is skipped, unless strict mode requires one.
    fn offscreen(width: u32) -> Option<Session<Offscreen>> {
        let strict = std::env::var("QUIPPY_TEST_STRICT_VULKAN").is_ok_and(|value| value == "1");

        let engine = Arc::new(Mutex::new(Engine::new(false, &[]).expect("engine")));

        match Offscreen::new(width, 1, 1.0, [0.0; 4], engine) {
            Ok((offscreen, _)) => Some(Session::new(offscreen)),
            Err(Failure::Unavailable(message)) if !strict => {
                eprintln!("skipped: {message}");
                None
            }
            Err(failure) => panic!("{failure:?}"),
        }
    }

    #[test]
    fn textures_are_uploaded_once_and_only_when_first_painted() {
        let Some(session) = offscreen(4) else {
            return;
        };
        let store = Store::new();
        let data = include_bytes!("../../../tests/images/quadrants.png");
        let image = store.decode(Source::Bytes(data.to_vec())).expect("decoded");
        let draw = |x: f32| {
            Command::Image(ImageDraw {
                image: Arc::clone(&image),
                source: Rect {
                    x: 0.0,
                    y: 0.0,
                    width: 24.0,
                    height: 16.0,
                },
                rect: Rect {
                    x,
                    y: 0.0,
                    width: 1.0,
                    height: 1.0,
                },
                state: PaintState {
                    clip: None,
                    opacity: 1.0,
                    transform: Transform {
                        scale_x: 1.0,
                        scale_y: 1.0,
                        translate_x: 0.0,
                        translate_y: 0.0,
                    },
                },
            })
        };
        let uploaded = |commands: &[Command]| {
            session.run(|offscreen| {
                offscreen.render(commands)?;
                Ok(offscreen.images.uploaded())
            })
        };

        assert_eq!(uploaded(&[]), Ok(0));
        assert_eq!(uploaded(&[draw(100.0)]), Ok(0));
        assert_eq!(uploaded(&[draw(0.0), draw(1.0)]), Ok(1));
        assert_eq!(uploaded(&[draw(0.0)]), Ok(1));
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

    /// A renderer whose textures, and so glyph atlases, stop at 512 px, with a
    /// paragraph of `text` in 120 px glyphs for each of `texts`.
    fn small_atlas<const N: usize>(texts: [&str; N]) -> Option<(Offscreen, [Command; N])> {
        let strict = std::env::var("QUIPPY_TEST_STRICT_VULKAN").is_ok_and(|value| value == "1");

        let mut engine = Engine::new(false, &[]).expect("engine");
        let commands = texts.map(|text| {
            let paragraph = engine
                .layout(LayoutParams {
                    size: 120.0.into(),
                    line_height: 1.0.into(),
                    width: Some(500.0.into()),
                    ..params(text)
                })
                .expect("layout");

            Command::Glyphs(Glyphs {
                paragraph,
                origin: (0.0, 0.0),
                color: [0.0, 0.0, 0.0, 1.0],
                state: PaintState {
                    clip: None,
                    opacity: 1.0,
                    transform: Transform {
                        scale_x: 1.0,
                        scale_y: 1.0,
                        translate_x: 0.0,
                        translate_y: 0.0,
                    },
                },
            })
        });
        let engine = Arc::new(Mutex::new(engine));

        match Offscreen::with_max_dimension(512, 512, 1.0, [1.0; 4], engine, 512) {
            Ok((offscreen, _)) => Some((offscreen, commands)),
            Err(Failure::Unavailable(message)) if !strict => {
                eprintln!("skipped: {message}");
                None
            }
            Err(failure) => panic!("{failure:?}"),
        }
    }

    // Each set of glyphs fits a 512 px atlas; both together do not.
    const FIRST: &str = "ABCDEFGHIJKLMNOPQR";
    const SECOND: &str = "abdefghkmnpqsuwy234";

    #[test]
    fn atlases_grow_from_their_initial_size_and_keep_drawn_glyphs() {
        let Some((mut offscreen, [first])) = small_atlas([FIRST]) else {
            return;
        };
        let first = std::slice::from_ref(&first);

        assert_eq!(offscreen.render(first), Ok(true));
        let drawn = offscreen.readback().expect("readback");
        assert!(drawn.contains(&0));
        assert_eq!(offscreen.render(first), Ok(true));
        assert_eq!(offscreen.readback().expect("readback"), drawn);
    }

    #[test]
    fn a_full_atlas_is_an_error_until_trim_releases_unused_glyphs() {
        let Some((mut offscreen, [first, second])) = small_atlas([FIRST, SECOND]) else {
            return;
        };
        let (first, second) = ([first], [second]);

        offscreen.render(&first).expect("first set");
        let full = offscreen.render(&second);
        assert!(
            matches!(&full, Err(Failure::Render(message)) if message.contains("atlas")),
            "{full:?}"
        );

        offscreen.trim();
        assert_eq!(offscreen.render(&second), Ok(true));
    }
}
