//! Build the vertex instances used to draw validated shapes with `shape.wgsl`.

use super::scene::{Effect, Rect, Shape};
use super::session::{reserved, Failure};

/// Keeps device-space coordinates within a finite range.
const DEVICE_LIMIT: f32 = 1e30;

/// Vertex attributes for one shape, in the order expected by `shape.wgsl`.
#[derive(Clone, Copy, Debug, PartialEq)]
pub struct Instance {
    /// Clipped draw-quad bounds in normalized device coordinates:
    /// `[left, top, right, bottom]`.
    pub quad: [f32; 4],
    /// Transformed shape-outline bounds in device pixels:
    /// `[left, top, right, bottom]`.
    pub edges: [f32; 4],
    /// Device pixels per local unit on the x and y axes.
    pub scale: [f32; 2],
    /// Premultiplied, linear-light `[r, g, b, a]`.
    pub color: [f32; 4],
    /// Corner radius in local units.
    pub radius: f32,
    /// Inside-border width in local units, or zero when no border is drawn.
    pub border: f32,
    /// Shadow blur in local units, or zero when there is no shadow.
    pub blur: f32,
}

impl Instance {
    pub const FLOATS: usize = 17;
    pub const BYTES: usize = Self::FLOATS * size_of::<f32>();

    fn floats(&self) -> impl Iterator<Item = f32> {
        self.quad
            .into_iter()
            .chain(self.edges)
            .chain(self.scale)
            .chain(self.color)
            .chain([self.radius, self.border, self.blur])
    }
}

pub fn linear(channel: f32) -> f32 {
    if channel <= 0.04045 {
        channel / 12.92
    } else {
        ((channel + 0.055) / 1.055).powf(2.4)
    }
}

/// Build the draw instance for `shape` at `scale` on a target of the given size.
/// Returns `None` if the shape cannot touch any pixels.
pub fn instance(shape: &Shape, scale: f32, width: f32, height: f32) -> Option<Instance> {
    let transform = shape.state.transform;
    let (border, blur) = match shape.effect {
        Effect::Fill => (0.0, 0.0),
        Effect::Border { width } => (width, 0.0),
        Effect::Shadow { blur, .. } => (0.0, blur),
    };
    // Keep the shape outline separate from its full painted bounds, including shadow blur.
    let outline = transform.map(&shape.outline());
    let painted = transform.map(&shape.painted());

    if !(outline.width > 0.0 && outline.height > 0.0) {
        return None;
    }

    // Clip in logical pixels before converting the quad to device coordinates.
    // Add one device pixel on each side for antialiasing.
    let margin = 1.0 / scale;
    let mut quad = Rect {
        x: painted.x - margin,
        y: painted.y - margin,
        width: painted.width + 2.0 * margin,
        height: painted.height + 2.0 * margin,
    }
    .intersect(&Rect {
        x: 0.0,
        y: 0.0,
        width: width / scale,
        height: height / scale,
    });

    if let Some(clip) = shape.state.clip {
        quad = quad.intersect(&clip);
    }

    if !(quad.width > 0.0 && quad.height > 0.0) {
        return None;
    }

    let half_side = (shape.rect.width / 2.0).min(shape.rect.height / 2.0);
    // A border at least half the shorter side fills the shape; draw it as a fill.
    let border = if border < half_side { border } else { 0.0 };
    let device = |value: f32| (value * scale).clamp(-DEVICE_LIMIT, DEVICE_LIMIT);
    let [r, g, b, a] = shape.color;
    let alpha = a * shape.state.opacity;

    Some(Instance {
        quad: [
            quad.x * scale / width * 2.0 - 1.0,
            1.0 - quad.y * scale / height * 2.0,
            (quad.x + quad.width) * scale / width * 2.0 - 1.0,
            1.0 - (quad.y + quad.height) * scale / height * 2.0,
        ],
        edges: [
            device(outline.x),
            device(outline.y),
            device(outline.x + outline.width),
            device(outline.y + outline.height),
        ],
        scale: [device(transform.scale_x), device(transform.scale_y)],
        color: [
            linear(r) * alpha,
            linear(g) * alpha,
            linear(b) * alpha,
            alpha,
        ],
        radius: shape.radius.min(half_side),
        border,
        blur,
    })
}

/// Pack visible shapes into instance-buffer bytes, preserving paint order.
pub fn instances(
    shapes: &[Shape],
    scale: f32,
    width: f32,
    height: f32,
) -> Result<Vec<u8>, Failure> {
    let mut bytes =
        reserved(shapes.len().saturating_mul(Instance::BYTES)).map_err(Failure::Memory)?;

    for shape in shapes {
        if let Some(instance) = instance(shape, scale, width, height) {
            bytes.extend(instance.floats().flat_map(f32::to_ne_bytes));
        }
    }

    Ok(bytes)
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::renderer::scene::{PaintState, Transform};

    /// A 10-by-4 box at (5, 5), with no transform.
    fn shape(effect: Effect) -> Shape {
        Shape {
            effect,
            rect: Rect {
                x: 5.0,
                y: 5.0,
                width: 10.0,
                height: 4.0,
            },
            radius: 1.0,
            color: [1.0, 0.0, 0.0, 1.0],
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
        }
    }

    /// Render into a 100-by-50 target at scale 2.
    fn placed(shape: Shape) -> Option<Instance> {
        instance(&shape, 2.0, 100.0, 50.0)
    }

    /// Return the rounded quad bounds in device pixels.
    fn quad_pixels(instance: &Instance) -> [f32; 4] {
        let [left, top, right, bottom] = instance.quad;
        [
            (left + 1.0) * 50.0,
            (1.0 - top) * 25.0,
            (right + 1.0) * 50.0,
            (1.0 - bottom) * 25.0,
        ]
        .map(f32::round)
    }

    #[test]
    fn transform_maps_edges_while_sdf_lengths_stay_local() {
        let mut fill = shape(Effect::Fill);
        fill.state.transform = Transform {
            scale_x: 2.0,
            scale_y: 3.0,
            translate_x: 1.0,
            translate_y: -5.0,
        };

        let instance = placed(fill).expect("visible");

        assert_eq!(instance.edges, [22.0, 20.0, 62.0, 44.0]);
        assert_eq!(instance.scale, [4.0, 6.0]);
        assert_eq!(instance.radius, 1.0);
        // The quad extends one device pixel past the shape for antialiasing.
        assert_eq!(quad_pixels(&instance), [21.0, 19.0, 63.0, 45.0]);
    }

    #[test]
    fn radius_is_clamped_to_half_the_smaller_side() {
        let rounded = Shape {
            radius: 100.0,
            ..shape(Effect::Fill)
        };

        assert_eq!(placed(rounded).expect("visible").radius, 2.0);
    }

    #[test]
    fn border_bands_that_meet_are_drawn_as_a_fill() {
        let border = placed(shape(Effect::Border { width: 2.0 })).expect("visible");

        assert_eq!(border.border, 0.0);
    }

    #[test]
    fn color_is_premultiplied_linear_scaled_by_opacity() {
        let mut fill = shape(Effect::Fill);
        fill.color = [1.0, 0.5, 0.0, 0.5];
        fill.state.opacity = 0.5;

        let [r, g, b, a] = placed(fill).expect("visible").color;

        assert_eq!((r, b, a), (0.25, 0.0, 0.25));
        assert!((g - 0.214_041 * 0.25).abs() < 1e-6, "{g}");
    }

    #[test]
    fn effects_fill_their_own_parameters() {
        let border = placed(shape(Effect::Border { width: 1.5 })).expect("visible");
        let shadow = placed(shape(Effect::Shadow {
            offset: (2.0, 1.0),
            blur: 4.0,
        }))
        .expect("visible");

        assert_eq!((border.border, border.blur), (1.5, 0.0));
        assert_eq!((shadow.border, shadow.blur), (0.0, 4.0));
        // The shadow outline includes its offset; the quad extends by the blur.
        assert_eq!(shadow.edges, [14.0, 12.0, 34.0, 20.0]);
        assert_eq!(quad_pixels(&shadow), [5.0, 3.0, 43.0, 29.0]);
    }

    #[test]
    fn clip_tightens_the_quad_but_not_the_outline() {
        let mut fill = shape(Effect::Fill);
        fill.state.clip = Some(Rect {
            x: 8.0,
            y: 0.0,
            width: 2.0,
            height: 100.0,
        });

        let instance = placed(fill).expect("visible");

        assert_eq!(instance.edges, [10.0, 10.0, 30.0, 18.0]);
        assert_eq!(quad_pixels(&instance), [16.0, 9.0, 20.0, 19.0]);
    }

    #[test]
    fn huge_boxes_keep_finite_device_edges() {
        let mut fill = shape(Effect::Fill);
        fill.rect = Rect {
            x: -1e38,
            y: 0.0,
            width: 2e38,
            height: 4.0,
        };

        let instance = placed(fill).expect("visible");

        assert_eq!(instance.edges[0], -DEVICE_LIMIT);
        assert_eq!(instance.edges[2], DEVICE_LIMIT);
    }

    #[test]
    fn invisible_shapes_are_not_packed() {
        let mut empty = shape(Effect::Fill);
        empty.rect.width = 0.0;
        let mut offscreen = shape(Effect::Fill);
        offscreen.rect.x = 60.0;
        let mut clipped = shape(Effect::Fill);
        clipped.state.clip = Some(Rect {
            x: 0.0,
            y: 0.0,
            width: 1.0,
            height: 1.0,
        });

        let bytes = instances(
            &[empty, offscreen, clipped, shape(Effect::Fill)],
            2.0,
            100.0,
            50.0,
        )
        .expect("packed");

        assert_eq!(bytes.len(), Instance::BYTES);
    }

    #[test]
    fn instances_pack_every_float_in_attribute_order() {
        let fill = shape(Effect::Fill);
        let instance = placed(fill).expect("visible");

        let bytes = instances(&[fill], 2.0, 100.0, 50.0).expect("packed");
        let (words, rest) = bytes.as_chunks::<4>();
        let floats: Vec<f32> = words.iter().map(|word| f32::from_ne_bytes(*word)).collect();
        assert!(rest.is_empty());

        assert_eq!(floats.len(), Instance::FLOATS);
        assert_eq!(floats[0..4], instance.quad);
        assert_eq!(floats[4..8], [10.0, 10.0, 30.0, 18.0]);
        assert_eq!(floats[8..10], [2.0, 2.0]);
        assert_eq!(floats[10..14], [1.0, 0.0, 0.0, 1.0]);
        assert_eq!(floats[14..17], [1.0, 0.0, 0.0]);
    }
}
