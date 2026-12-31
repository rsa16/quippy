//! Private PyO3 boundary for the Quippy native text engine and renderer.

mod engine;
mod images;
mod renderer;

use std::collections::HashMap;
use std::panic::{catch_unwind, AssertUnwindSafe};
use std::path::PathBuf;
use std::sync::{Arc, Mutex};

use pyo3::exceptions::{PyImportError, PyOSError, PyRuntimeError, PyTypeError, PyValueError};
use pyo3::prelude::*;
use pyo3::types::{PyBool, PyBytes, PyDict, PyTuple, PyType};

use engine::{
    CacheStats, Direction, Engine, EngineError, InspectedLine, LayoutParams, ShapedParagraph,
    TextAlign, TextOverflow,
};
use images::{DecodeError, DecodedImage, Source, Store};

const VERSION: &str = env!("CARGO_PKG_VERSION");
const EXCEPTION_NAMES: [&str; 6] = [
    "RendererError",
    "RendererUnavailableError",
    "RendererInitError",
    "DeviceLostError",
    "RendererClosedError",
    "RenderError",
];

fn panic_message(payload: Box<dyn std::any::Any + Send>) -> String {
    if let Some(message) = payload.downcast_ref::<&str>() {
        (*message).to_string()
    } else if let Some(message) = payload.downcast_ref::<String>() {
        message.clone()
    } else {
        "unknown panic".to_string()
    }
}

fn catch_engine<T>(action: impl FnOnce() -> Result<T, EngineError>) -> Result<T, EngineError> {
    match catch_unwind(AssertUnwindSafe(action)) {
        Ok(result) => result,
        Err(payload) => Err(EngineError::Panic(panic_message(payload))),
    }
}

fn native_error(py: Python<'_>, class_name: &str, message: &str) -> PyErr {
    let result: PyResult<PyErr> = (|| {
        let module = py.import("quippy.rendering.backend")?;
        let class = module.getattr(class_name)?;
        let exception_type = class.cast::<PyType>()?.clone();
        Ok(PyErr::from_type(exception_type, (message.to_string(),)))
    })();
    result.unwrap_or_else(|_| PyRuntimeError::new_err(message.to_string()))
}

fn to_py_err(py: Python<'_>, error: EngineError) -> PyErr {
    match error {
        EngineError::Io { path, message } => PyOSError::new_err(format!(
            "failed to read font file '{}': {message}",
            path.display()
        )),
        EngineError::InvalidFont { path, message } => PyValueError::new_err(format!(
            "failed to parse font file '{}': {message}",
            path.display()
        )),
        EngineError::RendererInit(message) => native_error(py, "RendererInitError", &message),
        EngineError::Invalid(message) => PyValueError::new_err(message),
        EngineError::Panic(message) => native_error(py, "RenderError", &message),
    }
}

fn extract_bool(value: &Bound<'_, PyAny>, name: &str) -> PyResult<bool> {
    if !value.is_instance_of::<PyBool>() {
        return Err(PyTypeError::new_err(format!("{name} must be a bool")));
    }
    value.extract::<bool>()
}

fn extract_float(value: &Bound<'_, PyAny>, name: &str) -> PyResult<f32> {
    if value.is_instance_of::<PyBool>() {
        return Err(PyTypeError::new_err(format!("{name} must be a number")));
    }
    let number: f64 = value
        .extract()
        .map_err(|_| PyTypeError::new_err(format!("{name} must be a number")))?;
    if !number.is_finite() {
        return Err(PyValueError::new_err(format!("{name} must be finite")));
    }
    let narrowed = number as f32;
    if !narrowed.is_finite() {
        return Err(PyValueError::new_err(format!("{name} is out of range")));
    }
    Ok(narrowed)
}

fn extract_axis(value: &Bound<'_, PyAny>, name: &str) -> PyResult<f32> {
    if value.is_instance_of::<PyBool>() {
        return Err(PyTypeError::new_err(format!("{name} must be a number")));
    }
    let number: f64 = value
        .extract()
        .map_err(|_| PyTypeError::new_err(format!("{name} must be a number")))?;
    if number.is_nan() || number == f64::NEG_INFINITY || number < 0.0 {
        return Err(PyValueError::new_err(format!(
            "{name} must be non-negative or positive infinity"
        )));
    }
    if number == f64::INFINITY {
        return Ok(f32::INFINITY);
    }
    let narrowed = number as f32;
    if !narrowed.is_finite() {
        return Ok(f32::INFINITY);
    }
    Ok(narrowed)
}

fn extract_optional_width(value: &Bound<'_, PyAny>) -> PyResult<Option<f32>> {
    if value.is_none() {
        return Ok(None);
    }
    Ok(Some(extract_float(value, "width")?))
}

fn extract_weight(value: &Bound<'_, PyAny>) -> PyResult<u16> {
    if value.is_instance_of::<PyBool>() {
        return Err(PyTypeError::new_err("weight must be an int"));
    }
    let weight: i64 = value
        .extract()
        .map_err(|_| PyTypeError::new_err("weight must be an int"))?;
    if !(1..=1000).contains(&weight) {
        return Err(PyValueError::new_err("weight must be in [1, 1000]"));
    }
    Ok(weight as u16)
}

fn extract_max_lines(value: &Bound<'_, PyAny>) -> PyResult<Option<usize>> {
    if value.is_none() {
        return Ok(None);
    }
    if value.is_instance_of::<PyBool>() {
        return Err(PyTypeError::new_err("max_lines must be an int or None"));
    }
    let max_lines: i64 = value
        .extract()
        .map_err(|_| PyTypeError::new_err("max_lines must be an int or None"))?;
    if max_lines < 1 {
        return Err(PyValueError::new_err("max_lines must be at least 1"));
    }
    Ok(Some(max_lines as usize))
}

fn extract_enum_value(value: &Bound<'_, PyAny>, name: &str, allowed: &[&str]) -> PyResult<String> {
    let raw = if let Ok(text) = value.extract::<String>() {
        text
    } else if let Ok(inner) = value.getattr("value") {
        inner
            .extract::<String>()
            .map_err(|_| PyTypeError::new_err(format!("invalid {name}")))?
    } else {
        return Err(PyTypeError::new_err(format!("invalid {name}")));
    };
    if !allowed.contains(&raw.as_str()) {
        return Err(PyValueError::new_err(format!("invalid {name}: {raw:?}")));
    }
    Ok(raw)
}

fn extract_align(value: &Bound<'_, PyAny>) -> PyResult<TextAlign> {
    match extract_enum_value(value, "align", &["start", "center", "end"])?.as_str() {
        "start" => Ok(TextAlign::Start),
        "center" => Ok(TextAlign::Center),
        _ => Ok(TextAlign::End),
    }
}

fn extract_overflow(value: &Bound<'_, PyAny>) -> PyResult<TextOverflow> {
    match extract_enum_value(value, "overflow", &["ellipsis", "clip"])?.as_str() {
        "ellipsis" => Ok(TextOverflow::Ellipsis),
        _ => Ok(TextOverflow::Clip),
    }
}

fn extract_direction(value: &Bound<'_, PyAny>) -> PyResult<Direction> {
    match extract_enum_value(value, "direction", &["ltr", "rtl"])?.as_str() {
        "ltr" => Ok(Direction::Ltr),
        _ => Ok(Direction::Rtl),
    }
}

#[allow(clippy::too_many_arguments)]
fn extract_layout_parts(
    text: String,
    family: String,
    size: &Bound<'_, PyAny>,
    weight: &Bound<'_, PyAny>,
    italic: &Bound<'_, PyAny>,
    line_height: &Bound<'_, PyAny>,
    letter_spacing: &Bound<'_, PyAny>,
    align: &Bound<'_, PyAny>,
    wrap: &Bound<'_, PyAny>,
    max_lines: &Bound<'_, PyAny>,
    overflow: &Bound<'_, PyAny>,
    direction: &Bound<'_, PyAny>,
    width: Option<f32>,
) -> PyResult<LayoutParams> {
    let params = LayoutParams {
        text,
        family,
        size: extract_float(size, "size")?.into(),
        weight: extract_weight(weight)?,
        italic: extract_bool(italic, "italic")?,
        line_height: extract_float(line_height, "line_height")?.into(),
        letter_spacing: extract_float(letter_spacing, "letter_spacing")?.into(),
        align: extract_align(align)?,
        wrap: extract_bool(wrap, "wrap")?,
        max_lines: extract_max_lines(max_lines)?,
        overflow: extract_overflow(overflow)?,
        direction: extract_direction(direction)?,
        width: width.map(Into::into),
    };
    params
        .validate()
        .map_err(|error| PyValueError::new_err(error.to_string()))?;
    Ok(params)
}

#[pyclass(name = "TextCacheStats", frozen)]
#[derive(Clone)]
struct PyTextCacheStats {
    #[pyo3(get)]
    hits: u64,
    #[pyo3(get)]
    misses: u64,
    #[pyo3(get)]
    evictions: u64,
    #[pyo3(get)]
    size: usize,
    #[pyo3(get)]
    capacity: usize,
}

impl From<CacheStats> for PyTextCacheStats {
    fn from(stats: CacheStats) -> Self {
        Self {
            hits: stats.hits,
            misses: stats.misses,
            evictions: stats.evictions,
            size: stats.size,
            capacity: stats.capacity,
        }
    }
}

#[pyclass(name = "NativeShapedParagraph", frozen)]
#[derive(Clone)]
struct PyShapedParagraph {
    inner: Arc<ShapedParagraph>,
    engine_id: u64,
}

#[pymethods]
impl PyShapedParagraph {
    #[getter]
    fn size(&self) -> (f32, f32) {
        self.inner.size
    }
}

#[pyclass(name = "NativeTextEngine", frozen)]
struct PyNativeTextEngine {
    inner: Arc<Mutex<Engine>>,
    engine_id: u64,
}

#[pymethods]
impl PyNativeTextEngine {
    #[new]
    #[pyo3(signature = (system_fonts=true, files=None))]
    fn new(py: Python<'_>, system_fonts: bool, files: Option<Vec<PathBuf>>) -> PyResult<Self> {
        let files = files.unwrap_or_default();
        let built = py.detach(|| catch_engine(|| Engine::new(system_fonts, &files)));
        match built {
            Ok(engine) => {
                let engine_id = engine.id();
                Ok(Self {
                    inner: Arc::new(Mutex::new(engine)),
                    engine_id,
                })
            }
            Err(error) => Err(to_py_err(py, error)),
        }
    }

    #[allow(clippy::too_many_arguments)]
    #[pyo3(signature = (text, family, size, weight, italic, line_height, letter_spacing, align, wrap, max_lines, overflow, direction, width))]
    fn layout(
        &self,
        py: Python<'_>,
        text: String,
        family: String,
        size: &Bound<'_, PyAny>,
        weight: &Bound<'_, PyAny>,
        italic: &Bound<'_, PyAny>,
        line_height: &Bound<'_, PyAny>,
        letter_spacing: &Bound<'_, PyAny>,
        align: &Bound<'_, PyAny>,
        wrap: &Bound<'_, PyAny>,
        max_lines: &Bound<'_, PyAny>,
        overflow: &Bound<'_, PyAny>,
        direction: &Bound<'_, PyAny>,
        width: &Bound<'_, PyAny>,
    ) -> PyResult<PyShapedParagraph> {
        let params = extract_layout_parts(
            text,
            family,
            size,
            weight,
            italic,
            line_height,
            letter_spacing,
            align,
            wrap,
            max_lines,
            overflow,
            direction,
            extract_optional_width(width)?,
        )?;
        let inner = Arc::clone(&self.inner);
        let result = py.detach(move || {
            catch_engine(|| {
                let mut engine = inner.lock().map_err(|_| {
                    EngineError::Panic("native text engine lock is poisoned".into())
                })?;
                engine.layout(params)
            })
        });
        match result {
            Ok(paragraph) => Ok(PyShapedParagraph {
                inner: paragraph,
                engine_id: self.engine_id,
            }),
            Err(error) => Err(to_py_err(py, error)),
        }
    }

    #[pyo3(signature = (*args, **kwargs))]
    fn min_intrinsic_width(
        &self,
        py: Python<'_>,
        args: &Bound<'_, PyTuple>,
        kwargs: Option<&Bound<'_, PyDict>>,
    ) -> PyResult<f32> {
        self.intrinsic(py, args, kwargs, IntrinsicKind::MinWidth)
    }

    #[pyo3(signature = (*args, **kwargs))]
    fn max_intrinsic_width(
        &self,
        py: Python<'_>,
        args: &Bound<'_, PyTuple>,
        kwargs: Option<&Bound<'_, PyDict>>,
    ) -> PyResult<f32> {
        self.intrinsic(py, args, kwargs, IntrinsicKind::MaxWidth)
    }

    #[pyo3(signature = (*args, **kwargs))]
    fn min_intrinsic_height(
        &self,
        py: Python<'_>,
        args: &Bound<'_, PyTuple>,
        kwargs: Option<&Bound<'_, PyDict>>,
    ) -> PyResult<f32> {
        self.intrinsic(py, args, kwargs, IntrinsicKind::MinHeight)
    }

    #[pyo3(signature = (*args, **kwargs))]
    fn max_intrinsic_height(
        &self,
        py: Python<'_>,
        args: &Bound<'_, PyTuple>,
        kwargs: Option<&Bound<'_, PyDict>>,
    ) -> PyResult<f32> {
        self.intrinsic(py, args, kwargs, IntrinsicKind::MaxHeight)
    }

    /// Line and glyph diagnostics, wrapped by `quippy.testing`.
    fn _inspect(
        &self,
        py: Python<'_>,
        paragraph: &PyShapedParagraph,
    ) -> PyResult<Vec<InspectedLine>> {
        if paragraph.engine_id != self.engine_id {
            return Err(PyValueError::new_err(
                "paragraph belongs to a different text engine",
            ));
        }

        let paragraph = Arc::clone(&paragraph.inner);
        let result = py.detach(|| {
            catch_engine(|| {
                let mut engine = self.inner.lock().map_err(|_| {
                    EngineError::Panic("native text engine lock is poisoned".into())
                })?;
                Ok(engine.inspect(&paragraph))
            })
        });
        match result {
            Ok(lines) => Ok(lines),
            Err(error) => Err(to_py_err(py, error)),
        }
    }

    fn cache_stats(&self, py: Python<'_>) -> PyResult<PyTextCacheStats> {
        let result = py.detach(|| {
            catch_engine(|| {
                let engine = self.inner.lock().map_err(|_| {
                    EngineError::Panic("native text engine lock is poisoned".into())
                })?;
                Ok(engine.cache_stats())
            })
        });
        match result {
            Ok(stats) => Ok(stats.into()),
            Err(error) => Err(to_py_err(py, error)),
        }
    }
}

/// A handle to a decoded image that keeps it in memory.
#[pyclass(name = "NativeImageHandle", frozen, eq, hash)]
pub(crate) struct PyImageHandle {
    inner: Arc<DecodedImage>,
    store_id: u64,
}

/// Handles of one decoded image are equal.
impl PartialEq for PyImageHandle {
    fn eq(&self, other: &Self) -> bool {
        self.inner.id == other.inner.id
    }
}

impl std::hash::Hash for PyImageHandle {
    fn hash<H: std::hash::Hasher>(&self, state: &mut H) {
        self.inner.id.hash(state);
    }
}

#[pymethods]
impl PyImageHandle {
    #[getter]
    fn natural_size(&self) -> (u32, u32) {
        (self.inner.width, self.inner.height)
    }
}

/// The app-scoped image cache.
#[pyclass(name = "NativeImageStore", frozen)]
struct PyNativeImageStore {
    store: Store,
}

/// `bytes` are image data; `str` and `os.PathLike` name a file.
fn extract_source(value: &Bound<'_, PyAny>) -> PyResult<Source> {
    if let Ok(data) = value.cast::<PyBytes>() {
        return Ok(Source::Bytes(data.as_bytes().to_vec()));
    }

    let os = value.py().import("os")?;
    let path = os.call_method1("fsdecode", (value,))?;
    // Unlike `abspath`, this resolves symlinks before any `..` after them.
    let path = os.getattr("path")?.call_method1("realpath", (path,))?;

    Ok(Source::Path(path.extract()?))
}

#[pymethods]
impl PyNativeImageStore {
    #[new]
    fn new() -> Self {
        Self {
            store: Store::new(),
        }
    }

    fn decode(&self, py: Python<'_>, source: &Bound<'_, PyAny>) -> PyResult<PyImageHandle> {
        let source = extract_source(source)?;
        let decoded = py.detach(|| catch_unwind(AssertUnwindSafe(|| self.store.decode(source))));

        match decoded {
            Ok(Ok(inner)) => Ok(PyImageHandle {
                inner,
                store_id: self.store.id,
            }),
            // Raises the `OSError` subclass matching the failure.
            Ok(Err(DecodeError::Io(error))) => Err(error.into()),
            Ok(Err(DecodeError::Invalid(message))) => Err(PyValueError::new_err(format!(
                "failed to decode image: {message}"
            ))),
            Err(payload) => Err(native_error(py, "RenderError", &panic_message(payload))),
        }
    }
}

#[derive(Clone, Copy)]
enum IntrinsicKind {
    MinWidth,
    MaxWidth,
    MinHeight,
    MaxHeight,
}

impl IntrinsicKind {
    fn value_name(self) -> &'static str {
        match self {
            Self::MinWidth | Self::MaxWidth => "height",
            Self::MinHeight | Self::MaxHeight => "width",
        }
    }
}

impl PyNativeTextEngine {
    fn intrinsic(
        &self,
        py: Python<'_>,
        args: &Bound<'_, PyTuple>,
        kwargs: Option<&Bound<'_, PyDict>>,
        kind: IntrinsicKind,
    ) -> PyResult<f32> {
        let mut named: HashMap<String, Bound<'_, PyAny>> = HashMap::new();
        if let Some(kwargs) = kwargs {
            for (key, value) in kwargs.iter() {
                named.insert(key.extract::<String>()?, value);
            }
        }

        let value_name = kind.value_name();

        let layout_names = [
            "text",
            "family",
            "size",
            "weight",
            "italic",
            "line_height",
            "letter_spacing",
            "align",
            "wrap",
            "max_lines",
            "overflow",
            "direction",
        ];

        let (layout_positions, value_position) = match args.len() {
            0 => ([None; 12], None),
            1 => {
                let first = args.get_item(0)?;
                if first.extract::<String>().is_ok() {
                    let mut positions = [None; 12];
                    positions[0] = Some(0);
                    (positions, None)
                } else {
                    ([None; 12], Some(0))
                }
            }
            12 => {
                let first = args.get_item(0)?;
                if first.extract::<String>().is_err() {
                    return Err(PyTypeError::new_err(
                        "expected 13 arguments or keyword arguments, got 12",
                    ));
                }
                let mut positions = [None; 12];
                for (index, slot) in positions.iter_mut().enumerate() {
                    *slot = Some(index);
                }
                (positions, None)
            }
            13 => {
                let first = args.get_item(0)?;
                if first.extract::<String>().is_ok() {
                    let mut positions = [None; 12];
                    for (index, slot) in positions.iter_mut().enumerate() {
                        *slot = Some(index);
                    }
                    (positions, Some(12))
                } else {
                    let mut positions = [None; 12];
                    for (index, slot) in positions.iter_mut().enumerate() {
                        *slot = Some(index + 1);
                    }
                    (positions, Some(0))
                }
            }
            other => {
                return Err(PyTypeError::new_err(format!(
                    "expected 13 arguments or keyword arguments, got {other}"
                )));
            }
        };

        let mut take = |name: &str, position: Option<usize>| -> PyResult<Bound<'_, PyAny>> {
            if let Some(value) = named.remove(name) {
                return Ok(value);
            }
            if let Some(position) = position {
                if args.len() > position {
                    return args.get_item(position);
                }
            }
            Err(PyTypeError::new_err(format!(
                "missing required argument {name:?}"
            )))
        };

        let mut objects = Vec::with_capacity(12);
        for (name, position) in layout_names.iter().zip(layout_positions) {
            objects.push(take(name, position)?);
        }
        let value = if let Some(value) = named.remove(value_name) {
            value
        } else if let Some(position) = value_position {
            args.get_item(position)?
        } else {
            return Err(PyTypeError::new_err(format!(
                "missing required argument {value_name:?}"
            )));
        };
        if !named.is_empty() {
            let unexpected = named.keys().next().unwrap().clone();
            return Err(PyTypeError::new_err(format!(
                "unexpected keyword argument {unexpected:?}"
            )));
        }

        let text: String = objects[0].extract()?;
        let family: String = objects[1].extract()?;
        let params = extract_layout_parts(
            text,
            family,
            &objects[2],
            &objects[3],
            &objects[4],
            &objects[5],
            &objects[6],
            &objects[7],
            &objects[8],
            &objects[9],
            &objects[10],
            &objects[11],
            None,
        )?;
        let axis_value = extract_axis(&value, value_name)?;
        let inner = Arc::clone(&self.inner);
        let result = py.detach(move || {
            catch_engine(|| {
                let mut engine = inner.lock().map_err(|_| {
                    EngineError::Panic("native text engine lock is poisoned".into())
                })?;
                match kind {
                    IntrinsicKind::MinWidth => engine.min_intrinsic_width(&params, axis_value),
                    IntrinsicKind::MaxWidth => engine.max_intrinsic_width(&params, axis_value),
                    IntrinsicKind::MinHeight => engine.min_intrinsic_height(&params, axis_value),
                    IntrinsicKind::MaxHeight => engine.max_intrinsic_height(&params, axis_value),
                }
            })
        });
        result.map_err(|error| to_py_err(py, error))
    }
}

#[pymodule]
fn _native(module: &Bound<'_, PyModule>) -> PyResult<()> {
    let py = module.py();
    let package_version: String = py.import("quippy")?.getattr("__version__")?.extract()?;
    if package_version != VERSION {
        return Err(PyImportError::new_err(format!(
            "quippy package version {package_version} does not match native extension version {VERSION}; reinstall the matching quippy-gui build"
        )));
    }

    module.add("__version__", VERSION)?;
    module.add_class::<PyNativeTextEngine>()?;
    module.add_class::<PyShapedParagraph>()?;
    module.add_class::<PyTextCacheStats>()?;
    module.add_class::<PyNativeImageStore>()?;
    module.add_class::<PyImageHandle>()?;
    module.add_class::<renderer::PyNativeRenderer>()?;

    let backend = py.import("quippy.rendering.backend")?;
    for name in EXCEPTION_NAMES {
        module.add(name, backend.getattr(name)?)?;
    }
    Ok(())
}
