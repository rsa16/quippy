//! Rust-owned paint data: validation, paint-state composition and the retained
//! primitive cache. Mirrors `quippy.rendering.composer`.

use std::collections::{HashMap, HashSet};
use std::sync::Arc;

#[derive(Clone, Copy, Debug, PartialEq)]
pub struct Rect {
    pub x: f32,
    pub y: f32,
    pub width: f32,
    pub height: f32,
}

impl Rect {
    fn validate(&self, name: &str) -> Result<(), String> {
        non_negative(self.width, name)?;
        non_negative(self.height, name)?;
        self.validate_extent(name)
    }

    fn validate_extent(&self, name: &str) -> Result<(), String> {
        let right = self.x + self.width;
        let bottom = self.y + self.height;
        finite(
            &[self.x, self.y, self.width, self.height, right, bottom],
            name,
        )
    }

    pub fn intersect(&self, other: &Rect) -> Rect {
        let left = self.x.max(other.x);
        let top = self.y.max(other.y);
        let right = (self.x + self.width).min(other.x + other.width);
        let bottom = (self.y + self.height).min(other.y + other.height);
        Rect {
            x: left,
            y: top,
            width: (right - left).max(0.0),
            height: (bottom - top).max(0.0),
        }
    }
}

#[derive(Clone, Copy, Debug, PartialEq)]
pub struct Transform {
    pub scale_x: f32,
    pub scale_y: f32,
    pub translate_x: f32,
    pub translate_y: f32,
}

impl Transform {
    pub fn map(&self, rect: &Rect) -> Rect {
        Rect {
            x: self.scale_x * rect.x + self.translate_x,
            y: self.scale_y * rect.y + self.translate_y,
            width: self.scale_x * rect.width,
            height: self.scale_y * rect.height,
        }
    }
}

#[derive(Clone, Copy, Debug, PartialEq)]
pub struct PaintState {
    pub clip: Option<Rect>,
    pub opacity: f32,
    pub transform: Transform,
}

impl PaintState {
    fn validate(&self) -> Result<(), String> {
        if let Some(clip) = &self.clip {
            clip.validate("clip")?;
        }

        unit(self.opacity, "opacity")?;
        let transform = &self.transform;
        finite(&[transform.translate_x, transform.translate_y], "transform")?;

        for scale in [transform.scale_x, transform.scale_y] {
            if !(scale.is_finite() && scale > 0.0) {
                return Err("transform scales must be finite and positive".into());
            }
        }

        Ok(())
    }
}

/// What is painted on a shape's rounded box.
#[derive(Clone, Copy, Debug, PartialEq)]
pub enum Effect {
    Fill,
    /// A band this wide inside the box, in local units.
    Border {
        width: f32,
    },
    /// The box moved by `offset`, fading over `blur` on both sides of its
    /// outline. Both are in local units.
    Shadow {
        offset: (f32, f32),
        blur: f32,
    },
}

#[derive(Clone, Copy, Debug, PartialEq)]
pub struct Shape {
    pub effect: Effect,
    pub rect: Rect,
    /// Clamped to half the smaller side when drawn.
    pub radius: f32,
    /// Authored sRGB `[r, g, b, a]`.
    pub color: [f32; 4],
    pub state: PaintState,
}

impl Shape {
    pub fn validate(&self) -> Result<(), String> {
        self.rect.validate("rect")?;
        non_negative(self.radius, "radius")?;

        match self.effect {
            Effect::Fill => {}
            Effect::Border { width } => {
                if !(width.is_finite() && width > 0.0) {
                    return Err("border width must be finite and positive".into());
                }
            }
            Effect::Shadow { offset, blur } => {
                finite(&[offset.0, offset.1], "shadow offset")?;
                non_negative(blur, "blur")?;
            }
        }

        for channel in self.color {
            unit(channel, "color")?;
        }

        self.state.validate()?;

        self.state
            .transform
            .map(&self.rect)
            .validate_extent("transformed rect")?;

        self.state
            .transform
            .map(&self.painted())
            .validate_extent("transformed shadow")
    }

    /// The local box whose outline is drawn: the rect, moved for a shadow.
    pub fn outline(&self) -> Rect {
        match self.effect {
            Effect::Shadow { offset, .. } => Rect {
                x: self.rect.x + offset.0,
                y: self.rect.y + offset.1,
                ..self.rect
            },
            Effect::Fill | Effect::Border { .. } => self.rect,
        }
    }

    /// The local box the effect covers: the outline, which a soft shadow
    /// reaches `blur` past on every side.
    pub fn painted(&self) -> Rect {
        let outline = self.outline();
        let Effect::Shadow { blur, .. } = self.effect else {
            return outline;
        };

        Rect {
            x: outline.x - blur,
            y: outline.y - blur,
            width: outline.width + 2.0 * blur,
            height: outline.height + 2.0 * blur,
        }
    }
}

/// Places a fragment in its parent frame.
#[derive(Clone, Copy, Debug)]
pub struct Entry {
    pub fragment_id: u64,
    pub state: PaintState,
    pub offset: (f32, f32),
}

impl Entry {
    fn validate(&self) -> Result<(), String> {
        finite(&[self.offset.0, self.offset.1], "offset")?;

        self.state.validate()
    }

    /// Express a command from this entry's fragment in the parent frame.
    fn place(&self, shape: Shape) -> Shape {
        let (dx, dy) = self.offset;
        let outer = self.state.transform;
        let inner = shape.state.transform;

        let clip = match shape.state.clip {
            None => self.state.clip,
            Some(clip) => {
                let mapped = outer.map(&Rect {
                    x: clip.x + dx,
                    y: clip.y + dy,
                    ..clip
                });
                Some(match &self.state.clip {
                    Some(own) => own.intersect(&mapped),
                    None => mapped,
                })
            }
        };

        Shape {
            rect: Rect {
                x: shape.rect.x + dx,
                y: shape.rect.y + dy,
                ..shape.rect
            },
            state: PaintState {
                clip,
                opacity: self.state.opacity * shape.state.opacity,
                transform: Transform {
                    scale_x: outer.scale_x * inner.scale_x,
                    scale_y: outer.scale_y * inner.scale_y,
                    translate_x: outer.scale_x * (inner.translate_x + dx - inner.scale_x * dx)
                        + outer.translate_x,
                    translate_y: outer.scale_y * (inner.translate_y + dy - inner.scale_y * dy)
                        + outer.translate_y,
                },
            },
            ..shape
        }
    }
}

#[derive(Clone, Copy, Debug)]
pub enum Item {
    Shape(Shape),
    Entry(Entry),
}

#[derive(Debug)]
pub struct Fragment {
    pub id: u64,
    pub items: Vec<Item>,
}

/// One retained transaction.
#[derive(Debug)]
pub struct Update {
    pub root: Option<Entry>,
    pub upserts: Vec<Fragment>,
    pub drops: Vec<u64>,
}

/// Boundary-local primitive buffers keyed by fragment id.
#[derive(Clone, Debug, Default)]
pub struct Cache {
    fragments: HashMap<u64, Arc<Vec<Item>>>,
}

impl Cache {
    /// Validate `update` and return the cache it produces with that frame's
    /// flattened shapes.
    pub fn prepare(&self, update: Update) -> Result<(Cache, Vec<Shape>), String> {
        let next = self.updated(update.upserts, &update.drops)?;

        next.check_references(update.root.as_ref())?;

        let shapes = next.flatten(update.root)?;

        Ok((next, shapes))
    }

    fn updated(&self, upserts: Vec<Fragment>, drops: &[u64]) -> Result<Cache, String> {
        let mut next = self.clone();

        for id in drops {
            if next.fragments.remove(id).is_none() {
                return Err(format!("cannot drop unknown fragment {id}"));
            }
        }

        let dropped: HashSet<u64> = drops.iter().copied().collect();
        let mut upserted = HashSet::new();

        for fragment in upserts {
            let id = fragment.id;

            if !upserted.insert(id) || dropped.contains(&id) {
                return Err(format!("fragment {id} is changed twice in one update"));
            }

            for item in &fragment.items {
                match item {
                    Item::Shape(shape) => shape.validate()?,
                    Item::Entry(entry) => entry.validate()?,
                }
            }

            next.fragments.insert(id, Arc::new(fragment.items));
        }

        Ok(next)
    }

    /// Require every entry to resolve and every fragment to have at most one
    /// parent, which makes whatever the root reaches a tree.
    fn check_references(&self, root: Option<&Entry>) -> Result<(), String> {
        if let Some(root) = root {
            root.validate()?;
        }

        let children = self.fragments.values().flat_map(|items| {
            items.iter().filter_map(|item| match item {
                Item::Entry(entry) => Some(entry),
                Item::Shape(_) => None,
            })
        });
        let mut referenced = HashSet::new();

        for entry in root.into_iter().chain(children) {
            let id = entry.fragment_id;

            if !self.fragments.contains_key(&id) {
                return Err(format!("scene entry references unknown fragment {id}"));
            }

            if !referenced.insert(id) {
                return Err(format!("fragment {id} is referenced more than once"));
            }
        }

        Ok(())
    }

    /// Walk the tree without recursion, so depth cannot overflow the stack.
    fn flatten(&self, root: Option<Entry>) -> Result<Vec<Shape>, String> {
        let mut shapes = Vec::new();
        // Entries already opened, each with the index of its enclosing one.
        let mut opened: Vec<(Entry, Option<usize>)> = Vec::new();
        let mut pending: Vec<(Item, Option<usize>)> = root
            .map(|entry| (Item::Entry(entry), None))
            .into_iter()
            .collect();

        while let Some((item, mut enclosing)) = pending.pop() {
            match item {
                Item::Entry(entry) => {
                    opened.push((entry, enclosing));
                    let index = Some(opened.len() - 1);
                    let children = &self.fragments[&entry.fragment_id];
                    pending.extend(children.iter().rev().map(|child| (*child, index)));
                }
                Item::Shape(mut shape) => {
                    while let Some(index) = enclosing {
                        let (entry, parent) = opened[index];
                        shape = entry.place(shape);
                        enclosing = parent;
                    }

                    // Composition can overflow values that were valid on their own.
                    shape.validate()?;

                    shapes
                        .try_reserve(1)
                        .map_err(|error| format!("out of memory: {error}"))?;
                    shapes.push(shape);
                }
            }
        }

        Ok(shapes)
    }
}

fn finite(values: &[f32], name: &str) -> Result<(), String> {
    if values.iter().all(|value| value.is_finite()) {
        Ok(())
    } else {
        Err(format!("{name} must be finite"))
    }
}

fn non_negative(value: f32, name: &str) -> Result<(), String> {
    if value.is_finite() && value >= 0.0 {
        Ok(())
    } else {
        Err(format!("{name} must be finite and non-negative"))
    }
}

fn unit(value: f32, name: &str) -> Result<(), String> {
    if (0.0..=1.0).contains(&value) {
        Ok(())
    } else {
        Err(format!("{name} must be in [0, 1]"))
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    const IDENTITY: PaintState = PaintState {
        clip: None,
        opacity: 1.0,
        transform: Transform {
            scale_x: 1.0,
            scale_y: 1.0,
            translate_x: 0.0,
            translate_y: 0.0,
        },
    };

    fn fill(x: f32) -> Shape {
        Shape {
            effect: Effect::Fill,
            rect: Rect {
                x,
                y: 0.0,
                width: 10.0,
                height: 10.0,
            },
            radius: 0.0,
            color: [1.0, 0.0, 0.0, 1.0],
            state: IDENTITY,
        }
    }

    fn entry(fragment_id: u64) -> Entry {
        Entry {
            fragment_id,
            state: IDENTITY,
            offset: (0.0, 0.0),
        }
    }

    fn update(upserts: Vec<Fragment>, drops: Vec<u64>) -> Update {
        Update {
            root: Some(entry(1)),
            upserts,
            drops,
        }
    }

    fn fragment(id: u64, items: Vec<Item>) -> Fragment {
        Fragment { id, items }
    }

    fn base() -> Cache {
        let upserts = vec![
            fragment(1, vec![Item::Entry(entry(2))]),
            fragment(2, vec![Item::Shape(fill(0.0))]),
        ];
        Cache::default()
            .prepare(update(upserts, vec![]))
            .expect("base scene")
            .0
    }

    #[test]
    fn flatten_keeps_paint_order_and_composes_entry_state() {
        let half = Entry {
            fragment_id: 2,
            state: PaintState {
                opacity: 0.5,
                ..IDENTITY
            },
            offset: (100.0, 20.0),
        };
        let items = vec![
            Item::Shape(fill(0.0)),
            Item::Entry(half),
            Item::Shape(fill(2.0)),
        ];
        let upserts = vec![
            fragment(1, items),
            fragment(2, vec![Item::Shape(fill(1.0))]),
        ];

        let (_, fills) = Cache::default()
            .prepare(update(upserts, vec![]))
            .expect("scene");

        let placed: Vec<_> = fills
            .iter()
            .map(|fill| (fill.rect.x, fill.rect.y, fill.state.opacity))
            .collect();
        assert_eq!(
            placed,
            [(0.0, 0.0, 1.0), (101.0, 20.0, 0.5), (2.0, 0.0, 1.0)]
        );
    }

    #[test]
    fn invalid_updates_leave_the_cache_unchanged() {
        let cache = base();
        let invalid = [
            update(vec![], vec![9]),
            update(vec![], vec![2]),
            update(vec![fragment(3, vec![]), fragment(3, vec![])], vec![]),
            update(vec![fragment(2, vec![])], vec![2]),
            update(vec![fragment(2, vec![Item::Entry(entry(1))])], vec![]),
            update(vec![fragment(2, vec![Item::Shape(fill(f32::NAN))])], vec![]),
        ];

        for bad in invalid {
            assert!(cache.prepare(bad).is_err());
        }

        let (_, fills) = cache.prepare(update(vec![], vec![])).expect("still valid");
        assert_eq!(fills, [fill(0.0)]);
    }

    #[test]
    fn invalid_effect_values_are_rejected() {
        let invalid = [
            Effect::Border { width: 0.0 },
            Effect::Border { width: f32::NAN },
            Effect::Shadow {
                offset: (0.0, 0.0),
                blur: -1.0,
            },
            Effect::Shadow {
                offset: (f32::INFINITY, 0.0),
                blur: 0.0,
            },
            Effect::Shadow {
                offset: (0.0, 0.0),
                blur: f32::MAX,
            },
        ];

        for effect in invalid {
            let shape = Shape {
                effect,
                ..fill(0.0)
            };

            assert!(shape.validate().is_err(), "{effect:?}");
        }
    }

    #[test]
    fn entries_compose_shadow_state_but_keep_its_local_effect() {
        let effect = Effect::Shadow {
            offset: (3.0, 4.0),
            blur: 2.0,
        };
        let outer = Entry {
            fragment_id: 1,
            state: PaintState {
                clip: None,
                opacity: 0.5,
                transform: Transform {
                    scale_x: 2.0,
                    ..IDENTITY.transform
                },
            },
            offset: (10.0, 0.0),
        };

        let placed = outer.place(Shape {
            effect,
            ..fill(1.0)
        });

        assert_eq!(placed.effect, effect);
        assert_eq!(placed.rect.x, 11.0);
        assert_eq!(placed.state.opacity, 0.5);
        assert_eq!(placed.state.transform.map(&placed.rect).x, 22.0);
    }

    #[test]
    fn composed_overflow_is_rejected() {
        let huge = PaintState {
            transform: Transform {
                scale_x: 1e30,
                ..IDENTITY.transform
            },
            ..IDENTITY
        };
        let upserts = vec![fragment(
            1,
            vec![Item::Shape(Shape {
                state: huge,
                ..fill(0.0)
            })],
        )];
        let root = Entry {
            state: huge,
            ..entry(1)
        };

        let result = Cache::default().prepare(Update {
            root: Some(root),
            upserts,
            drops: vec![],
        });

        assert!(result.is_err());
    }

    #[test]
    fn deep_scenes_flatten_without_recursion() {
        let depth = 100_000;
        let mut upserts: Vec<_> = (1..depth)
            .map(|id| fragment(id, vec![Item::Entry(entry(id + 1))]))
            .collect();
        upserts.push(fragment(depth, vec![]));

        let (_, fills) = Cache::default()
            .prepare(update(upserts, vec![]))
            .expect("deep scene");

        assert!(fills.is_empty());
    }
}
