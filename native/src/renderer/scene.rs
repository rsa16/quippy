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

#[derive(Clone, Copy, Debug, PartialEq)]
pub struct Fill {
    pub rect: Rect,
    /// Validated but not yet rasterized: corners are square.
    pub radius: f32,
    /// Authored sRGB `[r, g, b, a]`.
    pub color: [f32; 4],
    pub state: PaintState,
}

impl Fill {
    pub fn validate(&self) -> Result<(), String> {
        self.rect.validate("rect")?;
        non_negative(self.radius, "radius")?;

        for channel in self.color {
            unit(channel, "color")?;
        }

        self.state.validate()?;

        self.state
            .transform
            .map(&self.rect)
            .validate_extent("transformed rect")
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
    fn place(&self, fill: Fill) -> Fill {
        let (dx, dy) = self.offset;
        let outer = self.state.transform;
        let inner = fill.state.transform;

        let clip = match fill.state.clip {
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

        Fill {
            rect: Rect {
                x: fill.rect.x + dx,
                y: fill.rect.y + dy,
                ..fill.rect
            },
            state: PaintState {
                clip,
                opacity: self.state.opacity * fill.state.opacity,
                transform: Transform {
                    scale_x: outer.scale_x * inner.scale_x,
                    scale_y: outer.scale_y * inner.scale_y,
                    translate_x: outer.scale_x * (inner.translate_x + dx - inner.scale_x * dx)
                        + outer.translate_x,
                    translate_y: outer.scale_y * (inner.translate_y + dy - inner.scale_y * dy)
                        + outer.translate_y,
                },
            },
            ..fill
        }
    }
}

#[derive(Clone, Copy, Debug)]
pub enum Item {
    Fill(Fill),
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
    /// flattened fills.
    pub fn prepare(&self, update: Update) -> Result<(Cache, Vec<Fill>), String> {
        let next = self.updated(update.upserts, &update.drops)?;

        next.check_references(update.root.as_ref())?;

        let fills = next.flatten(update.root)?;

        Ok((next, fills))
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
                    Item::Fill(fill) => fill.validate()?,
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
                Item::Fill(_) => None,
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
    fn flatten(&self, root: Option<Entry>) -> Result<Vec<Fill>, String> {
        let mut fills = Vec::new();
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
                Item::Fill(mut fill) => {
                    while let Some(index) = enclosing {
                        let (entry, parent) = opened[index];
                        fill = entry.place(fill);
                        enclosing = parent;
                    }

                    // Composition can overflow values that were valid on their own.
                    fill.validate()?;

                    fills
                        .try_reserve(1)
                        .map_err(|error| format!("out of memory: {error}"))?;
                    fills.push(fill);
                }
            }
        }

        Ok(fills)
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

    fn fill(x: f32) -> Fill {
        Fill {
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
            fragment(2, vec![Item::Fill(fill(0.0))]),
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
            Item::Fill(fill(0.0)),
            Item::Entry(half),
            Item::Fill(fill(2.0)),
        ];
        let upserts = vec![fragment(1, items), fragment(2, vec![Item::Fill(fill(1.0))])];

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
            update(vec![fragment(2, vec![Item::Fill(fill(f32::NAN))])], vec![]),
        ];

        for bad in invalid {
            assert!(cache.prepare(bad).is_err());
        }

        let (_, fills) = cache.prepare(update(vec![], vec![])).expect("still valid");
        assert_eq!(fills, [fill(0.0)]);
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
            vec![Item::Fill(Fill {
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
