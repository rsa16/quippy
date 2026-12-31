//! PyO3 boundary of the renderer: copy arguments into Rust data and
//! release the GIL for native work.

mod batch;
mod gpu;
mod scene;
mod session;
mod text;
mod textures;

use std::sync::Arc;

use pyo3::exceptions::{PyException, PyMemoryError, PyTypeError, PyValueError};
use pyo3::prelude::*;
use pyo3::types::{PyBool, PyBytes, PyInt, PyTuple};

use crate::{
    extract_float, native_error, PyImageHandle, PyNativeImageStore, PyNativeTextEngine,
    PyShapedParagraph,
};
use gpu::Offscreen;
use scene::{
    Command, Effect, Entry, Fragment, Glyphs, ImageDraw, Item, PaintState, Rect, Shape, Transform,
    Update,
};
use session::{catching, reserved, Failure, Session};

#[pyclass(name = "NativeRenderer", frozen)]
pub struct PyNativeRenderer {
    session: Session<Offscreen>,
    info: gpu::AdapterSummary,
    owners: Owners,
}

/// The text engine and image store whose handles a renderer accepts.
#[derive(Clone, Copy)]
struct Owners {
    engine_id: u64,
    store_id: u64,
}

fn raise(py: Python<'_>, failure: Failure) -> PyErr {
    let (class, message) = match failure {
        Failure::Unavailable(message) => ("RendererUnavailableError", message),
        Failure::Init(message) => ("RendererInitError", message),
        Failure::DeviceLost(message) => ("DeviceLostError", message),
        Failure::Closed => ("RendererClosedError", "renderer is closed".to_string()),
        Failure::Render(message) => ("RenderError", message),
        Failure::Memory(message) => return PyMemoryError::new_err(message),
    };
    native_error(py, class, &message)
}

/// Keep a panic in argument handling from surfacing as `PanicException`.
fn boundary<T>(py: Python<'_>, action: impl FnOnce() -> PyResult<T>) -> PyResult<T> {
    catching(action).unwrap_or_else(|message| Err(raise(py, Failure::Render(message))))
}

fn backend_member<'py>(py: Python<'py>, class: &str, member: &str) -> PyResult<Bound<'py, PyAny>> {
    py.import("quippy.rendering.backend")?
        .getattr(class)?
        .getattr(member)
}

fn extract_extent(value: &Bound<'_, PyAny>, name: &str) -> PyResult<u32> {
    if value.is_instance_of::<PyBool>() || !value.is_instance_of::<PyInt>() {
        return Err(PyTypeError::new_err(format!("{name} must be an int")));
    }

    value
        .extract()
        .map_err(|_| PyValueError::new_err(format!("{name} must be in [0, 2**32)")))
}

fn extract_background(value: &Bound<'_, PyAny>) -> PyResult<[f32; 4]> {
    let channels: Vec<Bound<'_, PyAny>> = value
        .cast::<PyTuple>()
        .map_err(|_| PyTypeError::new_err("background must be a tuple of four numbers"))?
        .iter()
        .collect();
    let mut background = [0.0; 4];

    if channels.len() != background.len() {
        return Err(PyValueError::new_err("background must have four channels"));
    }

    for (slot, channel) in background.iter_mut().zip(channels) {
        *slot = extract_float(&channel, "background")?;

        if !(0.0..=1.0).contains(slot) {
            return Err(PyValueError::new_err("background must be in [0, 1]"));
        }
    }

    Ok(background)
}

// The helpers below copy command objects. Range checks live in `scene`.

enum Invalid {
    /// A bad command, reported as `RenderError`.
    Command(String),
    /// An interrupt or memory error raised while reading; passed through.
    Raised(PyErr),
}

impl From<&str> for Invalid {
    fn from(message: &str) -> Self {
        Self::Command(message.to_string())
    }
}

impl From<String> for Invalid {
    fn from(message: String) -> Self {
        Self::Command(message)
    }
}

type Wire<T> = Result<T, Invalid>;

/// Classify an exception raised by a command object.
fn invalid(py: Python<'_>, error: PyErr, message: String) -> Invalid {
    if error.is_instance_of::<PyException>(py) && !error.is_instance_of::<PyMemoryError>(py) {
        Invalid::Command(message)
    } else {
        Invalid::Raised(error)
    }
}

/// Run a copy, leaving a bad command (or a panic) for the session to report.
fn copied<T>(action: impl FnOnce() -> Wire<T>) -> PyResult<Result<T, String>> {
    match catching(action) {
        Ok(Ok(value)) => Ok(Ok(value)),
        Ok(Err(Invalid::Command(message))) | Err(message) => Ok(Err(message)),
        Ok(Err(Invalid::Raised(error))) => Err(error),
    }
}

fn copy_each<T>(
    values: &Bound<'_, PyTuple>,
    copy: impl Fn(&Bound<'_, PyAny>) -> Wire<T>,
) -> Wire<Vec<T>> {
    let mut copies = reserved(values.len())
        .map_err(|message| Invalid::Raised(PyMemoryError::new_err(message)))?;

    for value in values.iter() {
        copies.push(copy(&value)?);
    }

    Ok(copies)
}

fn field<'py>(object: &Bound<'py, PyAny>, name: &str) -> Wire<Bound<'py, PyAny>> {
    object.getattr(name).map_err(|error| {
        let message = format!("command has no usable field {name:?}");
        invalid(object.py(), error, message)
    })
}

fn number(value: &Bound<'_, PyAny>, name: &str) -> Wire<f32> {
    let message = format!("{name} must be a number");

    if value.is_instance_of::<PyBool>() {
        return Err(message.into());
    }

    value
        .extract::<f64>()
        .map(|number| number as f32)
        .map_err(|error| invalid(value.py(), error, message))
}

fn numbers<const N: usize>(object: &Bound<'_, PyAny>, names: [&str; N]) -> Wire<[f32; N]> {
    let mut values = [0.0; N];

    for (slot, name) in values.iter_mut().zip(names) {
        *slot = number(&field(object, name)?, name)?;
    }

    Ok(values)
}

fn tuple<'a, 'py>(value: &'a Bound<'py, PyAny>, name: &str) -> Wire<&'a Bound<'py, PyTuple>> {
    value
        .cast::<PyTuple>()
        .map_err(|_| format!("{name} must be a tuple").into())
}

fn fragment_id(value: &Bound<'_, PyAny>) -> Wire<u64> {
    if value.is_instance_of::<PyBool>() {
        return Err("fragment id must be an int".into());
    }

    value.extract().map_err(|error| {
        let message = "fragment id must be an int in [0, 2**64)".to_string();
        invalid(value.py(), error, message)
    })
}

fn rect(value: &Bound<'_, PyAny>) -> Wire<Rect> {
    let [x, y, width, height] = numbers(value, ["x", "y", "width", "height"])?;
    Ok(Rect {
        x,
        y,
        width,
        height,
    })
}

fn paint_state(object: &Bound<'_, PyAny>) -> Wire<PaintState> {
    let clip = field(object, "clip")?;
    let transform = field(object, "transform")?;
    let transform = tuple(&transform, "transform")?;

    if transform.len() != 4 {
        return Err("transform must have four values".into());
    }

    let mut values = [0.0; 4];

    for (slot, value) in values.iter_mut().zip(transform.iter()) {
        *slot = number(&value, "transform")?;
    }

    let [scale_x, scale_y, translate_x, translate_y] = values;

    Ok(PaintState {
        clip: (!clip.is_none()).then(|| rect(&clip)).transpose()?,
        opacity: number(&field(object, "opacity")?, "opacity")?,
        transform: Transform {
            scale_x,
            scale_y,
            translate_x,
            translate_y,
        },
    })
}

fn kind(object: &Bound<'_, PyAny>) -> Wire<String> {
    object
        .getattr("kind")
        .and_then(|kind| kind.extract())
        .map_err(|error| {
            let message = "unsupported display-list command".to_string();
            invalid(object.py(), error, message)
        })
}

fn shape(object: &Bound<'_, PyAny>, effect: Effect) -> Wire<Shape> {
    Ok(Shape {
        effect,
        rect: rect(&field(object, "rect")?)?,
        radius: number(&field(object, "radius")?, "radius")?,
        color: numbers(&field(object, "color")?, ["r", "g", "b", "a"])?,
        state: paint_state(object)?,
    })
}

fn entry(object: &Bound<'_, PyAny>) -> Wire<Entry> {
    let [x, y] = numbers(&field(object, "offset")?, ["x", "y"])?;
    Ok(Entry {
        fragment_id: fragment_id(&field(object, "fragment_id")?)?,
        state: paint_state(&field(object, "state")?)?,
        offset: (x, y),
    })
}

fn glyphs(object: &Bound<'_, PyAny>, engine_id: u64) -> Wire<Glyphs> {
    let paragraph = field(object, "paragraph")?;
    let paragraph = paragraph
        .cast::<PyShapedParagraph>()
        .map_err(|_| "glyph run paragraph must be a NativeShapedParagraph")?
        .get();

    if paragraph.engine_id != engine_id {
        return Err("glyph run paragraph belongs to a different text engine".into());
    }

    let [x, y] = numbers(&field(object, "origin")?, ["x", "y"])?;

    Ok(Glyphs {
        paragraph: Arc::clone(&paragraph.inner),
        origin: (x, y),
        color: numbers(&field(object, "color")?, ["r", "g", "b", "a"])?,
        state: paint_state(object)?,
    })
}

fn image_draw(object: &Bound<'_, PyAny>, store_id: u64) -> Wire<ImageDraw> {
    let handle = field(object, "handle")?;
    let handle = handle
        .cast::<PyImageHandle>()
        .map_err(|_| "image handle must be a NativeImageHandle")?
        .get();

    if handle.store_id != store_id {
        return Err("image handle belongs to a different image store".into());
    }

    Ok(ImageDraw {
        image: Arc::clone(&handle.inner),
        source: rect(&field(object, "source")?)?,
        rect: rect(&field(object, "rect")?)?,
        state: paint_state(object)?,
    })
}

fn command(object: &Bound<'_, PyAny>, owners: Owners) -> Wire<Command> {
    let effect = match kind(object)?.as_str() {
        "glyph_run" => return glyphs(object, owners.engine_id).map(Command::Glyphs),
        "image" => return image_draw(object, owners.store_id).map(Command::Image),
        "fill" => Effect::Fill,
        "uniform_border" => Effect::Border {
            width: number(&field(object, "width")?, "width")?,
        },
        "drop_shadow" => {
            let [x, y] = numbers(&field(object, "offset")?, ["x", "y"])?;
            Effect::Shadow {
                offset: (x, y),
                blur: number(&field(object, "blur")?, "blur")?,
            }
        }
        other => return Err(format!("unsupported display-list command {other:?}").into()),
    };

    shape(object, effect).map(Command::Shape)
}

fn item(object: &Bound<'_, PyAny>, owners: Owners) -> Wire<Item> {
    if kind(object)? == "scene_entry" {
        entry(object).map(Item::Entry)
    } else {
        command(object, owners).map(Item::Command)
    }
}

fn fragment(object: &Bound<'_, PyAny>, owners: Owners) -> Wire<Fragment> {
    let items = field(object, "items")?;
    Ok(Fragment {
        id: fragment_id(&field(object, "fragment_id")?)?,
        items: copy_each(tuple(&items, "fragment items")?, |value| {
            item(value, owners)
        })?,
    })
}

fn scene_update(object: &Bound<'_, PyAny>, owners: Owners) -> Wire<Update> {
    let root = field(object, "root")?;
    let upserts = field(object, "upserts")?;
    let drops = field(object, "drops")?;
    Ok(Update {
        root: (!root.is_none()).then(|| entry(&root)).transpose()?,
        upserts: copy_each(tuple(&upserts, "upserts")?, |value| fragment(value, owners))?,
        drops: copy_each(tuple(&drops, "drops")?, fragment_id)?,
    })
}

impl PyNativeRenderer {
    /// Run native work with the GIL released.
    fn run<R: Send>(
        &self,
        py: Python<'_>,
        action: impl FnOnce(&mut Offscreen) -> Result<R, Failure> + Send,
    ) -> PyResult<R> {
        py.detach(|| self.session.run(action))
            .map_err(|failure| raise(py, failure))
    }

    fn outcome<'py>(&self, py: Python<'py>, drawn: bool) -> PyResult<Bound<'py, PyAny>> {
        let member = if drawn { "DRAWN" } else { "SKIPPED" };
        backend_member(py, "RenderOutcome", member)
    }
}

#[pymethods]
impl PyNativeRenderer {
    #[staticmethod]
    fn offscreen(
        py: Python<'_>,
        width: &Bound<'_, PyAny>,
        height: &Bound<'_, PyAny>,
        scale: &Bound<'_, PyAny>,
        background: &Bound<'_, PyAny>,
        engine: &PyNativeTextEngine,
        images: &PyNativeImageStore,
    ) -> PyResult<Self> {
        boundary(py, || {
            let width = extract_extent(width, "width")?;
            let height = extract_extent(height, "height")?;
            let scale = extract_float(scale, "scale")?;

            if scale <= 0.0 {
                return Err(PyValueError::new_err("scale must be positive"));
            }

            let background = extract_background(background)?;

            let engine_id = engine.engine_id;
            let engine = Arc::clone(&engine.inner);
            let (offscreen, info) = py
                .detach(|| {
                    catching(|| Offscreen::new(width, height, scale, background, engine))
                        .unwrap_or_else(|message| Err(Failure::Init(message)))
                })
                .map_err(|failure| raise(py, failure))?;

            Ok(Self {
                info,
                session: Session::new(offscreen),
                owners: Owners {
                    engine_id,
                    store_id: images.store.id,
                },
            })
        })
    }

    #[getter]
    fn info<'py>(&self, py: Python<'py>) -> PyResult<Bound<'py, PyAny>> {
        boundary(py, || {
            py.import("quippy.rendering.backend")?
                .getattr("RendererInfo")?
                .call1((
                    &self.info.name,
                    "vulkan",
                    self.info.device_type,
                    format!("{:?}", gpu::FORMAT),
                    py.None(),
                ))
        })
    }

    fn render<'py>(
        &self,
        py: Python<'py>,
        display_list: &Bound<'py, PyAny>,
    ) -> PyResult<Bound<'py, PyAny>> {
        boundary(py, || {
            let owners = self.owners;
            let list = display_list
                .cast::<PyTuple>()
                .map_err(|_| PyTypeError::new_err("display_list must be a tuple"))?;
            let commands = copied(|| copy_each(list, |value| command(value, owners)))?;

            let drawn = self.run(py, move |offscreen| {
                offscreen.render(&commands.map_err(Failure::Render)?)
            })?;

            self.outcome(py, drawn)
        })
    }

    fn update_scene<'py>(
        &self,
        py: Python<'py>,
        update: &Bound<'py, PyAny>,
    ) -> PyResult<Bound<'py, PyAny>> {
        boundary(py, || {
            let class = py.import("quippy.rendering.display_list")?;

            if !update.is_instance(&class.getattr("SceneUpdate")?)? {
                return Err(PyTypeError::new_err("update must be a SceneUpdate"));
            }

            let update = copied(|| scene_update(update, self.owners))?;

            let drawn = self.run(py, move |offscreen| {
                offscreen.update(update.map_err(Failure::Render)?)
            })?;

            self.outcome(py, drawn)
        })
    }

    fn present<'py>(&self, py: Python<'py>) -> PyResult<Bound<'py, PyAny>> {
        boundary(py, || {
            self.run(py, |offscreen| {
                offscreen.trim();
                Ok(())
            })?;

            backend_member(py, "PresentOutcome", "PRESENTED")
        })
    }

    fn readback_rgba<'py>(&self, py: Python<'py>) -> PyResult<Bound<'py, PyBytes>> {
        boundary(py, || {
            let data = self.run(py, |offscreen| offscreen.readback())?;

            // Unlike `PyBytes::new`, this raises `MemoryError` when refused.
            PyBytes::new_with(py, data.len(), |bytes| {
                bytes.copy_from_slice(&data);
                Ok(())
            })
        })
    }

    fn close(&self, py: Python<'_>) -> PyResult<()> {
        boundary(py, || {
            py.detach(|| self.session.close())
                .map_err(|failure| raise(py, failure))
        })
    }
}
