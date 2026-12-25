//! Data parallelism on scoped threads. Results never depend on the thread count.

use std::cell::Cell;
use std::panic::resume_unwind;
use std::sync::OnceLock;
use std::sync::atomic::{AtomicUsize, Ordering};

thread_local! {
    /// Thread budget of the current thread, 0 while not set.
    static BUDGET: Cell<usize> = const { Cell::new(0) };
}

/// Threads of the whole process.
fn total() -> usize {
    static TOTAL: OnceLock<usize> = OnceLock::new();
    *TOTAL.get_or_init(|| {
        std::env::var("OMR_THREADS")
            .ok()
            .and_then(|v| v.parse().ok())
            .filter(|&n| n > 0)
            .or_else(|| std::thread::available_parallelism().ok().map(|n| n.get()))
            .unwrap_or(1)
    })
}

/// Threads this thread may use: its share of the machine (OMR_THREADS, or the available parallelism).
pub fn threads() -> usize {
    match BUDGET.get() {
        0 => total(),
        n => n,
    }
}

/// f(0), ..., f(n - 1) in index order, computed on up to threads() threads.
pub fn map<T: Send>(n: usize, f: impl Fn(usize) -> T + Sync) -> Vec<T> {
    let budget = threads();
    let workers = budget.min(n);
    if workers <= 1 {
        return (0..n).map(f).collect();
    }
    let share = (budget / workers).max(1);
    let next = AtomicUsize::new(0);
    let mut done: Vec<(usize, T)> = Vec::with_capacity(n);
    std::thread::scope(|s| {
        let handles: Vec<_> = (0..workers)
            .map(|_| {
                s.spawn(|| {
                    BUDGET.set(share);
                    let mut out = Vec::new();
                    loop {
                        let i = next.fetch_add(1, Ordering::Relaxed);
                        if i >= n {
                            break out;
                        }
                        out.push((i, f(i)));
                    }
                })
            })
            .collect();
        for h in handles {
            match h.join() {
                Ok(out) => done.extend(out),
                Err(e) => resume_unwind(e),
            }
        }
    });
    done.sort_unstable_by_key(|d| d.0);
    done.into_iter().map(|d| d.1).collect()
}

/// Splits data into bands of whole rows of width items, one band per thread, and calls f(first_row, band) on each.
pub fn rows<T: Send>(data: &mut [T], width: usize, f: impl Fn(usize, &mut [T]) + Sync) {
    if width == 0 || data.is_empty() {
        return;
    }
    let count = data.len().div_ceil(width);
    let budget = threads();
    let bands = budget.min(count);
    if bands <= 1 {
        f(0, data);
        return;
    }
    let per_band = count.div_ceil(bands);
    let share = (budget / count.div_ceil(per_band)).max(1);
    std::thread::scope(|s| {
        let f = &f;
        let handles: Vec<_> = data
            .chunks_mut(per_band * width)
            .enumerate()
            .map(|(i, band)| {
                s.spawn(move || {
                    BUDGET.set(share);
                    f(i * per_band, band);
                })
            })
            .collect();
        for h in handles {
            if let Err(e) = h.join() {
                resume_unwind(e);
            }
        }
    });
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn map_keeps_index_order() {
        BUDGET.set(4);
        for n in [0, 1, 1000] {
            assert_eq!(map(n, |i| 2 * i), (0..n).map(|i| 2 * i).collect::<Vec<_>>());
        }
    }

    #[test]
    fn map_nests() {
        BUDGET.set(4);
        let got = map(3, |i| map(5, |j| 10 * i + j));
        let want: Vec<Vec<usize>> = (0..3).map(|i| (0..5).map(|j| 10 * i + j).collect()).collect();
        assert_eq!(got, want);
    }

    #[test]
    fn rows_cover_every_row_once() {
        for budget in [1, 3, 4, 64] {
            BUDGET.set(budget);
            let width = 7;
            let mut data = vec![0usize; 10 * width];
            rows(&mut data, width, |first, band| {
                for (i, row) in band.chunks_mut(width).enumerate() {
                    for v in row {
                        *v += first + i + 1;
                    }
                }
            });
            for (y, row) in data.chunks(width).enumerate() {
                assert!(row.iter().all(|&v| v == y + 1), "budget {budget}, row {y}: {row:?}");
            }
        }
    }
}
