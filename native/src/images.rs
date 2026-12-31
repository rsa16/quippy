//! Decode PNG and JPEG images to RGBA8 and cache them for the lifetime of an app.

use std::collections::HashMap;
use std::io::Cursor;
use std::path::PathBuf;
use std::sync::atomic::{AtomicU64, Ordering};
use std::sync::{Arc, Mutex, PoisonError};

use image::{DynamicImage, ImageDecoder, ImageError, ImageFormat, ImageReader};

/// Maximum size, in bytes, allowed for decoded image data.
const MAX_DECODED_BYTES: u64 = 512 * 1024 * 1024;

/// IDs are unique within this process.
static NEXT_ID: AtomicU64 = AtomicU64::new(1);

fn next_id() -> u64 {
    NEXT_ID.fetch_add(1, Ordering::Relaxed)
}

/// An image's RGBA8 pixels, with straight alpha and rows ordered top to bottom.
/// Embedded color profiles are ignored; channel values are treated as sRGB.
#[derive(Debug)]
pub struct DecodedImage {
    pub id: u64,
    pub width: u32,
    pub height: u32,
    pub rgba: Vec<u8>,
}

/// The input used to identify an image in the decode cache.
#[derive(Clone, Debug, PartialEq, Eq, Hash)]
pub enum Source {
    /// An absolute, normalized filesystem path.
    Path(PathBuf),
    /// Encoded image data.
    Bytes(Vec<u8>),
}

#[derive(Debug)]
pub enum DecodeError {
    Io(std::io::Error),
    Invalid(String),
}

/// Check for a JPEG end marker. The decoder may accept a truncated file and
/// fill in its missing pixels instead of returning an error.
fn jpeg_is_complete(data: &[u8]) -> bool {
    // Skip the start marker, then walk markers and compressed data.
    let mut at = 2;

    while let Some(&[first, marker]) = data.get(at..at + 2) {
        at += match (first, marker) {
            (0xff, 0xd9) => return true,
            // Compressed data, or padding before a marker.
            (0..0xff, _) | (0xff, 0xff) => 1,
            // Escaped data bytes and markers without a length.
            (0xff, 0x00 | 0x01 | 0xd0..=0xd8) => 2,
            // A segment, which may itself contain an end marker (a thumbnail).
            (0xff, _) => match data.get(at + 2..at + 4) {
                Some(&[high, low]) => 2 + usize::from(u16::from_be_bytes([high, low])),
                _ => return false,
            },
        };
    }

    false
}

fn invalid(error: ImageError) -> DecodeError {
    DecodeError::Invalid(match error {
        ImageError::Unsupported(_) => "not a PNG or JPEG image".into(),
        other => other.to_string(),
    })
}

fn decode(data: &[u8]) -> Result<DecodedImage, DecodeError> {
    let reader = ImageReader::new(Cursor::new(data))
        .with_guessed_format()
        .map_err(DecodeError::Io)?;
    let format = reader.format();
    let decoder = reader.into_decoder().map_err(invalid)?;

    let (width, height) = decoder.dimensions();
    let rgba_bytes = u64::from(width) * u64::from(height) * 4;

    if rgba_bytes.max(decoder.total_bytes()) > MAX_DECODED_BYTES {
        return Err(DecodeError::Invalid(format!(
            "image {width}x{height} is too large"
        )));
    }

    if format == Some(ImageFormat::Jpeg) && !jpeg_is_complete(data) {
        return Err(DecodeError::Invalid("truncated JPEG".into()));
    }

    let rgba = DynamicImage::from_decoder(decoder)
        .map_err(invalid)?
        .into_rgba8();

    Ok(DecodedImage {
        id: next_id(),
        width: rgba.width(),
        height: rgba.height(),
        rgba: rgba.into_raw(),
    })
}

/// Cache of decoded images for one app. Entries stay until the store is dropped.
pub struct Store {
    pub id: u64,
    decoded: Mutex<HashMap<Source, Arc<DecodedImage>>>,
}

impl Store {
    pub fn new() -> Self {
        Self {
            id: next_id(),
            decoded: Mutex::default(),
        }
    }

    pub fn decode(&self, source: Source) -> Result<Arc<DecodedImage>, DecodeError> {
        // A panicking decoder cannot leave the map half changed.
        let mut decoded = self.decoded.lock().unwrap_or_else(PoisonError::into_inner);

        if let Some(image) = decoded.get(&source) {
            return Ok(Arc::clone(image));
        }

        let image = Arc::new(match &source {
            Source::Path(path) => decode(&std::fs::read(path).map_err(DecodeError::Io)?)?,
            Source::Bytes(data) => decode(data)?,
        });
        decoded.insert(source, Arc::clone(&image));

        Ok(image)
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    const PNG: &[u8] = include_bytes!("../../tests/images/quadrants.png");
    const JPEG: &[u8] = include_bytes!("../../tests/images/quadrants.jpg");
    const PROGRESSIVE: &[u8] = include_bytes!("../../tests/images/progressive.jpg");

    fn pixel(image: &DecodedImage, x: u32, y: u32) -> [u8; 4] {
        let start = ((y * image.width + x) * 4) as usize;
        image.rgba[start..start + 4].try_into().expect("four bytes")
    }

    #[test]
    fn png_and_both_jpeg_kinds_decode_to_rgba8() {
        // Progressive JPEG uses the SOF2 marker.
        assert!(PROGRESSIVE.windows(2).any(|pair| pair == [0xff, 0xc2]));

        for data in [PNG, JPEG, PROGRESSIVE] {
            let image = decode(data).expect("decoded");
            assert_eq!((image.width, image.height), (24, 16));
            assert_eq!(image.rgba.len(), 24 * 16 * 4);
            let [r, g, b, a] = pixel(&image, 2, 2);
            assert!(r > 200 && g < 60 && b < 60 && a == 255, "{r} {g} {b} {a}");
        }
    }

    #[test]
    fn a_jpeg_is_complete_only_with_its_own_end_marker() {
        // A segment holding an end marker, then a scan with an escaped byte.
        let data = [
            0xff, 0xd8, 0xff, 0xe1, 0x00, 0x04, 0xff, 0xd9, 0xff, 0xda, 0x00, 0x02, 0x12, 0xff,
            0x00, 0xff, 0xd9,
        ];

        assert!(jpeg_is_complete(&data));
        assert!(!jpeg_is_complete(&data[..data.len() - 2]));
        assert!(!jpeg_is_complete(&data[..5]));
    }

    #[test]
    fn equal_sources_share_one_decoded_image() {
        let store = Store::new();
        let first = store.decode(Source::Bytes(PNG.to_vec())).expect("decoded");
        let again = store.decode(Source::Bytes(PNG.to_vec())).expect("cached");
        let other = store.decode(Source::Bytes(JPEG.to_vec())).expect("decoded");

        assert!(Arc::ptr_eq(&first, &again));
        assert_ne!(first.id, other.id);
        assert_ne!(store.id, Store::new().id);
    }

    #[test]
    fn missing_files_and_bad_data_are_different_errors() {
        let store = Store::new();
        let missing = store.decode(Source::Path("/nonexistent/quippy.png".into()));
        let garbage = store.decode(Source::Bytes(b"garbage".to_vec()));

        assert!(matches!(missing, Err(DecodeError::Io(_))), "{missing:?}");
        assert!(
            matches!(garbage, Err(DecodeError::Invalid(_))),
            "{garbage:?}"
        );
    }
}
