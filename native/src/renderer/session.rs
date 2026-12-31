//! Renderer lifecycle: panic translation, poisoning and idempotent close.

use std::panic::{catch_unwind, AssertUnwindSafe};
use std::sync::{Mutex, MutexGuard, PoisonError};

/// A renderer failure, one variant per exported exception class.
#[derive(Debug, PartialEq)]
pub enum Failure {
    Unavailable(String),
    Init(String),
    DeviceLost(String),
    Closed,
    Render(String),
    /// A host allocation was refused. Nothing changed, so it does not poison.
    Memory(String),
}

/// An empty vector with room for `len` items, without aborting when refused.
pub fn reserved<T>(len: usize) -> Result<Vec<T>, String> {
    let mut items = Vec::new();
    items
        .try_reserve_exact(len)
        .map_err(|error| format!("out of memory: {error}"))?;

    Ok(items)
}

pub trait Resource {
    /// Why the underlying device is gone, if it is.
    fn lost(&self) -> Option<String>;
}

struct Live<T> {
    resource: T,
    poisoned: bool,
}

/// Owns a live resource until close. A fatal failure poisons it.
pub struct Session<T> {
    live: Mutex<Option<Live<T>>>,
}

/// Run `action`, turning a panic into its message.
pub fn catching<T>(action: impl FnOnce() -> T) -> Result<T, String> {
    catch_unwind(AssertUnwindSafe(action)).map_err(|payload| {
        payload
            .downcast_ref::<&str>()
            .map(|message| (*message).to_string())
            .or_else(|| payload.downcast_ref::<String>().cloned())
            .unwrap_or_else(|| "unknown panic".to_string())
    })
}

impl<T: Resource> Session<T> {
    pub fn new(resource: T) -> Self {
        Self {
            live: Mutex::new(Some(Live {
                resource,
                poisoned: false,
            })),
        }
    }

    pub fn run<R>(&self, action: impl FnOnce(&mut T) -> Result<R, Failure>) -> Result<R, Failure> {
        let mut guard = self.lock();
        let live = guard
            .as_mut()
            .filter(|live| !live.poisoned)
            .ok_or(Failure::Closed)?;

        let mut result = catching(|| action(&mut live.resource))
            .unwrap_or_else(|message| Err(Failure::Render(message)));

        if let Some(reason) = live.resource.lost() {
            result = Err(Failure::DeviceLost(reason));
        }

        live.poisoned = matches!(result, Err(Failure::Render(_) | Failure::DeviceLost(_)));

        result
    }

    /// Release the resource. Later calls do nothing.
    pub fn close(&self) -> Result<(), Failure> {
        let live = self.lock().take();

        catching(|| drop(live)).map_err(Failure::Render)
    }

    fn lock(&self) -> MutexGuard<'_, Option<Live<T>>> {
        self.live.lock().unwrap_or_else(PoisonError::into_inner)
    }
}

impl<T> Drop for Session<T> {
    fn drop(&mut self) {
        let live = self
            .live
            .get_mut()
            .unwrap_or_else(PoisonError::into_inner)
            .take();

        // Nothing can receive an error from a finalizer.
        let _ = catching(|| drop(live));
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[derive(Default)]
    struct Fake {
        lost: Option<String>,
        panic_on_drop: bool,
    }

    impl Resource for Fake {
        fn lost(&self) -> Option<String> {
            self.lost.clone()
        }
    }

    impl Drop for Fake {
        fn drop(&mut self) {
            if self.panic_on_drop {
                panic!("drop failed");
            }
        }
    }

    #[test]
    fn panic_becomes_render_failure_and_poisons() {
        let session = Session::new(Fake::default());

        let failed: Result<(), _> = session.run(|_| panic!("validation error {}", 7));

        assert_eq!(failed, Err(Failure::Render("validation error 7".into())));
        assert_eq!(session.run(|_| Ok(())), Err(Failure::Closed));
        assert_eq!(session.close(), Ok(()));
        assert_eq!(session.close(), Ok(()));
    }

    #[test]
    fn recoverable_failures_do_not_poison() {
        let session = Session::new(Fake::default());

        let _: Result<(), _> = session.run(|_| Err(Failure::Init("x".into())));

        assert_eq!(session.run(|_| Ok(1)), Ok(1));
    }

    #[test]
    fn device_loss_outranks_the_operation_result() {
        let session = Session::new(Fake::default());

        let result = session.run(|fake| {
            fake.lost = Some("gone".into());
            Ok(())
        });

        assert_eq!(result, Err(Failure::DeviceLost("gone".into())));
        assert_eq!(session.run(|_| Ok(())), Err(Failure::Closed));
    }

    #[test]
    fn refused_allocations_are_errors_that_do_not_poison() {
        assert!(reserved::<u8>(usize::MAX).is_err());
        let session = Session::new(Fake::default());

        let _: Result<(), _> = session.run(|_| Err(Failure::Memory("x".into())));

        assert_eq!(session.run(|_| Ok(1)), Ok(1));
    }

    #[test]
    fn drop_panics_are_contained() {
        let fake = || Fake {
            lost: None,
            panic_on_drop: true,
        };

        assert_eq!(
            Session::new(fake()).close(),
            Err(Failure::Render("drop failed".into()))
        );
        drop(Session::new(fake()));
    }
}
