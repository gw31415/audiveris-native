//! Image loading, binarization (Audiveris AdaptiveFilter) and basic raster utilities.

use std::path::Path;

use crate::par;

/// Binary raster, row-major, `true` = black (foreground).
#[derive(Clone)]
pub struct Bitmap {
    pub width: usize,
    pub height: usize,
    pub data: Vec<bool>,
}

impl Bitmap {
    pub fn new(width: usize, height: usize) -> Self {
        Self {
            width,
            height,
            data: vec![false; width * height],
        }
    }

    #[inline]
    pub fn get(&self, x: i32, y: i32) -> bool {
        x >= 0
            && y >= 0
            && (x as usize) < self.width
            && (y as usize) < self.height
            && self.data[y as usize * self.width + x as usize]
    }

    #[inline]
    pub fn set(&mut self, x: i32, y: i32, v: bool) {
        if x >= 0 && y >= 0 && (x as usize) < self.width && (y as usize) < self.height {
            self.data[y as usize * self.width + x as usize] = v;
        }
    }

    /// Length of the vertical black run containing (x, y), 0 if white.
    pub fn vrun_at(&self, x: i32, y: i32) -> (i32, i32) {
        if !self.get(x, y) {
            return (y, y - 1);
        }
        let mut a = y;
        while self.get(x, a - 1) {
            a -= 1;
        }
        let mut b = y;
        while self.get(x, b + 1) {
            b += 1;
        }
        (a, b)
    }

    /// Vertical run through (x, y) bridging gaps of at most `gap` pixels
    /// that are black in `faint` (a thin, blurred stroke that binarization
    /// broke into segments; a really white gap is not bridged).
    pub fn vrun_gap_at(&self, x: i32, y: i32, gap: i32, faint: &Bitmap) -> (i32, i32) {
        let (mut a, mut b) = self.vrun_at(x, y);
        if b < a || gap <= 0 {
            return (a, b);
        }
        loop {
            match (1..=gap + 1).find(|d| self.get(x, a - d)) {
                Some(d) if d > 1 && (1..d).all(|k| faint.get(x, a - k)) => a = self.vrun_at(x, a - d).0,
                _ => break,
            }
        }
        loop {
            match (1..=gap + 1).find(|d| self.get(x, b + d)) {
                Some(d) if d > 1 && (1..d).all(|k| faint.get(x, b + k)) => b = self.vrun_at(x, b + d).1,
                _ => break,
            }
        }
        (a, b)
    }

    pub fn hrun_at(&self, x: i32, y: i32) -> (i32, i32) {
        if !self.get(x, y) {
            return (x, x - 1);
        }
        let mut a = x;
        while self.get(a - 1, y) {
            a -= 1;
        }
        let mut b = x;
        while self.get(b + 1, y) {
            b += 1;
        }
        (a, b)
    }

    /// Per-pixel vertical run length (0 for white pixels).
    pub fn vertical_run_lengths(&self) -> Vec<u16> {
        let w = self.width;
        let mut out = vec![0u16; self.data.len()];
        // Downwards: the count of black pixels so far in the run.
        for y in 0..self.height {
            for i in y * w..(y + 1) * w {
                if self.data[i] {
                    let above = if y > 0 { out[i - w] } else { 0 };
                    out[i] = above.saturating_add(1);
                }
            }
        }
        // Upwards: the count at the bottom of each run is its length.
        for y in (0..self.height.saturating_sub(1)).rev() {
            for i in y * w..(y + 1) * w {
                if self.data[i] && self.data[i + w] {
                    out[i] = out[i + w];
                }
            }
        }
        out
    }

    /// Per-pixel horizontal run length (0 for white pixels).
    pub fn horizontal_run_lengths(&self) -> Vec<u16> {
        let width = self.width;
        let mut out = vec![0u16; self.data.len()];
        par::rows(&mut out, width, |first, band| {
            for (dy, line) in band.chunks_mut(width).enumerate() {
                let y = first + dy;
                let row = &self.data[y * width..(y + 1) * width];
                let mut x = 0;
                while x < width {
                    if row[x] {
                        let s = x;
                        while x < width && row[x] {
                            x += 1;
                        }
                        let len = (x - s).min(u16::MAX as usize) as u16;
                        line[s..x].fill(len);
                    } else {
                        x += 1;
                    }
                }
            }
        });
        out
    }

    pub fn count_rect(&self, r: Rect) -> usize {
        let mut n = 0;
        for y in r.y..r.y + r.h {
            for x in r.x..r.x + r.w {
                if self.get(x, y) {
                    n += 1;
                }
            }
        }
        n
    }
}

/// Integer rectangle (x, y, width, height).
#[derive(Clone, Copy, Debug, PartialEq, Eq, Default, serde::Serialize)]
pub struct Rect {
    pub x: i32,
    pub y: i32,
    pub w: i32,
    pub h: i32,
}

impl Rect {
    pub fn new(x: i32, y: i32, w: i32, h: i32) -> Self {
        Self { x, y, w, h }
    }
    pub fn right(&self) -> i32 {
        self.x + self.w
    }
    pub fn bottom(&self) -> i32 {
        self.y + self.h
    }
    pub fn cx(&self) -> f64 {
        self.x as f64 + self.w as f64 / 2.0
    }
    pub fn cy(&self) -> f64 {
        self.y as f64 + self.h as f64 / 2.0
    }
    pub fn intersection(&self, o: &Rect) -> Option<Rect> {
        let x = self.x.max(o.x);
        let y = self.y.max(o.y);
        let r = self.right().min(o.right());
        let b = self.bottom().min(o.bottom());
        (r > x && b > y).then(|| Rect::new(x, y, r - x, b - y))
    }
    pub fn intersects(&self, o: &Rect) -> bool {
        self.intersection(o).is_some()
    }
    pub fn union(&self, o: &Rect) -> Rect {
        let x = self.x.min(o.x);
        let y = self.y.min(o.y);
        Rect::new(
            x,
            y,
            self.right().max(o.right()) - x,
            self.bottom().max(o.bottom()) - y,
        )
    }
    pub fn grow(&self, dx: i32, dy: i32) -> Rect {
        Rect::new(self.x - dx, self.y - dy, self.w + 2 * dx, self.h + 2 * dy)
    }
    pub fn area(&self) -> i32 {
        self.w * self.h
    }
}

/// Gray level of an RGBA pixel composited on white.
fn composite_gray(r: u8, g: u8, b: u8, a: u8) -> u8 {
    let lum = 0.299 * r as f64 + 0.587 * g as f64 + 0.114 * b as f64;
    let a = a as f64 / 255.0;
    (lum * a + 255.0 * (1.0 - a)).round().clamp(0.0, 255.0) as u8
}

/// Load any supported image file as 8-bit gray (alpha composited on white).
pub fn load_gray(path: &Path) -> Result<(usize, usize, Vec<u8>), String> {
    let img = image::open(path).map_err(|e| format!("{}: {e}", path.display()))?;
    let rgba = match img {
        // Compositing keeps every level of an opaque gray image.
        image::DynamicImage::ImageLuma8(g) => {
            let (w, h) = (g.width() as usize, g.height() as usize);
            return Ok((w, h, g.into_raw()));
        }
        other => other.into_rgba8(),
    };
    let (w, h) = (rgba.width() as usize, rgba.height() as usize);
    let raw: &[u8] = rgba.as_raw();
    let mut gray = vec![0u8; w * h];
    par::rows(&mut gray, w, |first, band| {
        for (v, p) in band.iter_mut().zip(raw[first * w * 4..].chunks_exact(4)) {
            *v = composite_gray(p[0], p[1], p[2], p[3]);
        }
    });
    Ok((w, h, gray))
}

/// Audiveris AdaptiveFilter: 37x37 window, threshold = 0.7*mean + 0.9*stddev,
/// pixel is black when value <= threshold.
pub fn binarize(width: usize, height: usize, gray: &[u8]) -> Bitmap {
    let mut out = Bitmap::new(width, height);
    par::rows(&mut out.data, width, |first, band| {
        // Per column, the sums of v and v*v over the window rows.
        let mut sums = vec![0u32; width];
        let mut squares = vec![0u32; width];
        let row = |y: usize| &gray[y * width..(y + 1) * width];
        for y in first.saturating_sub(18)..(first + 19).min(height) {
            for ((s, q), &v) in sums.iter_mut().zip(&mut squares).zip(row(y)) {
                let v = v as u32;
                *s += v;
                *q += v * v;
            }
        }
        for (dy, line) in band.chunks_mut(width).enumerate() {
            let y = first + dy;
            // Slide the column sums down from the previous row.
            if dy > 0 {
                if y + 18 < height {
                    for ((s, q), &v) in sums.iter_mut().zip(&mut squares).zip(row(y + 18)) {
                        let v = v as u32;
                        *s += v;
                        *q += v * v;
                    }
                }
                if y >= 19 {
                    for ((s, q), &v) in sums.iter_mut().zip(&mut squares).zip(row(y - 19)) {
                        let v = v as u32;
                        *s -= v;
                        *q -= v * v;
                    }
                }
            }
            let rows = (y + 19).min(height) - y.saturating_sub(18);
            let mut sum: u64 = sums.iter().take(19).map(|&s| s as u64).sum();
            let mut sq: u64 = squares.iter().take(19).map(|&q| q as u64).sum();
            for (x, (black, &v)) in line.iter_mut().zip(row(y)).enumerate() {
                if x > 0 {
                    if x + 18 < width {
                        sum += sums[x + 18] as u64;
                        sq += squares[x + 18] as u64;
                    }
                    if x >= 19 {
                        sum -= sums[x - 19] as u64;
                        sq -= squares[x - 19] as u64;
                    }
                }
                let area = (((x + 19).min(width) - x.saturating_sub(18)) * rows) as f64;
                let mean = sum as f64 / area;
                let std = (sq as f64 / area - mean * mean).abs().sqrt();
                *black = (v as f64) <= 0.7 * mean + 0.9 * std;
            }
        }
    });
    out
}

/// Pixels visibly darker than the paper (paper: the 95th percentile of the
/// gray levels), however faint: where a blurred stroke continues although
/// the adaptive filter left it white.
pub fn faint(width: usize, height: usize, gray: &[u8]) -> Bitmap {
    let mut hist = [0usize; 256];
    for &v in gray {
        hist[v as usize] += 1;
    }
    let target = gray.len() * 95 / 100;
    let mut acc = 0;
    let paper = (0..256).find(|&v| {
        acc += hist[v];
        acc >= target
    }).unwrap_or(255);
    let mut out = Bitmap::new(width, height);
    for (o, &v) in out.data.iter_mut().zip(gray) {
        *o = (v as usize) + 10 < paper;
    }
    out
}

/// A connected component (8-connectivity), with its pixel list.
#[derive(Clone, Debug)]
pub struct Component {
    pub bounds: Rect,
    pub pixels: Vec<(i32, i32)>,
}

impl Component {
    pub fn weight(&self) -> usize {
        self.pixels.len()
    }
    /// Local boolean mask, row-major, sized to bounds.
    pub fn mask(&self) -> Vec<bool> {
        let b = self.bounds;
        let mut m = vec![false; (b.w * b.h) as usize];
        for &(x, y) in &self.pixels {
            m[((y - b.y) * b.w + (x - b.x)) as usize] = true;
        }
        m
    }
    pub fn merge(parts: &[&Component]) -> Component {
        let mut bounds = parts[0].bounds;
        let mut pixels = Vec::new();
        for p in parts {
            bounds = bounds.union(&p.bounds);
            pixels.extend_from_slice(&p.pixels);
        }
        Component { bounds, pixels }
    }
}

/// Connected components of black pixels within `roi` (whole image if None).
pub fn components(img: &Bitmap, roi: Option<Rect>) -> Vec<Component> {
    let roi = roi
        .and_then(|r| r.intersection(&Rect::new(0, 0, img.width as i32, img.height as i32)))
        .unwrap_or(Rect::new(0, 0, img.width as i32, img.height as i32));
    let mut seen = vec![false; (roi.w * roi.h) as usize];
    let mut out = Vec::new();
    let mut stack = Vec::new();
    for y0 in roi.y..roi.bottom() {
        for x0 in roi.x..roi.right() {
            let i0 = ((y0 - roi.y) * roi.w + (x0 - roi.x)) as usize;
            if seen[i0] || !img.get(x0, y0) {
                continue;
            }
            seen[i0] = true;
            stack.push((x0, y0));
            let mut pixels = Vec::new();
            let (mut minx, mut miny, mut maxx, mut maxy) = (x0, y0, x0, y0);
            while let Some((x, y)) = stack.pop() {
                pixels.push((x, y));
                minx = minx.min(x);
                maxx = maxx.max(x);
                miny = miny.min(y);
                maxy = maxy.max(y);
                for dy in -1..=1 {
                    for dx in -1..=1 {
                        let (nx, ny) = (x + dx, y + dy);
                        if nx < roi.x || ny < roi.y || nx >= roi.right() || ny >= roi.bottom() {
                            continue;
                        }
                        let i = ((ny - roi.y) * roi.w + (nx - roi.x)) as usize;
                        if !seen[i] && img.get(nx, ny) {
                            seen[i] = true;
                            stack.push((nx, ny));
                        }
                    }
                }
            }
            out.push(Component {
                bounds: Rect::new(minx, miny, maxx - minx + 1, maxy - miny + 1),
                pixels,
            });
        }
    }
    out
}

/// Chamfer 3-4 distance to the nearest black pixel. Pixels in `unknown` are
/// treated as background for propagation (they are reported separately).
pub fn chamfer_distance(img: &Bitmap) -> Vec<i32> {
    let (w, h) = (img.width, img.height);
    let inf = i32::MAX / 4;
    let mut d: Vec<i32> = img.data.iter().map(|&b| if b { 0 } else { inf }).collect();
    for y in 0..h {
        for x in 0..w {
            let i = y * w + x;
            let mut v = d[i];
            if x > 0 {
                v = v.min(d[i - 1] + 3);
            }
            if y > 0 {
                v = v.min(d[i - w] + 3);
                if x > 0 {
                    v = v.min(d[i - w - 1] + 4);
                }
                if x + 1 < w {
                    v = v.min(d[i - w + 1] + 4);
                }
            }
            d[i] = v;
        }
    }
    for y in (0..h).rev() {
        for x in (0..w).rev() {
            let i = y * w + x;
            let mut v = d[i];
            if x + 1 < w {
                v = v.min(d[i + 1] + 3);
            }
            if y + 1 < h {
                v = v.min(d[i + w] + 3);
                if x + 1 < w {
                    v = v.min(d[i + w + 1] + 4);
                }
                if x > 0 {
                    v = v.min(d[i + w - 1] + 4);
                }
            }
            d[i] = v;
        }
    }
    d
}

#[cfg(test)]
mod tests {
    use super::*;

    /// Pseudo-random bytes (LCG).
    fn noise(n: usize) -> Vec<u8> {
        let mut state = 1u32;
        (0..n)
            .map(|_| {
                state = state.wrapping_mul(1_664_525).wrapping_add(1_013_904_223);
                (state >> 24) as u8
            })
            .collect()
    }

    /// The adaptive filter, summing each window directly.
    fn binarize_direct(width: usize, height: usize, gray: &[u8]) -> Vec<bool> {
        let mut out = Vec::with_capacity(width * height);
        for y in 0..height {
            for x in 0..width {
                let (mut sum, mut sq, mut n) = (0u64, 0u64, 0u64);
                for v in y.saturating_sub(18)..(y + 19).min(height) {
                    for u in x.saturating_sub(18)..(x + 19).min(width) {
                        let p = gray[v * width + u] as u64;
                        sum += p;
                        sq += p * p;
                        n += 1;
                    }
                }
                let area = n as f64;
                let mean = sum as f64 / area;
                let std = (sq as f64 / area - mean * mean).abs().sqrt();
                out.push((gray[y * width + x] as f64) <= 0.7 * mean + 0.9 * std);
            }
        }
        out
    }

    #[test]
    fn binarize_equals_direct_windows() {
        for (w, h) in [(90, 70), (10, 5), (1, 1), (50, 3), (3, 50)] {
            let gray = noise(w * h);
            assert_eq!(binarize(w, h, &gray).data, binarize_direct(w, h, &gray), "{w}x{h}");
        }
    }

    #[test]
    fn opaque_gray_is_unchanged() {
        for v in 0..=255u8 {
            assert_eq!(composite_gray(v, v, v, 255), v);
        }
    }

    #[test]
    fn vertical_run_lengths_equal_runs() {
        let mut img = Bitmap::new(23, 31);
        for (p, v) in img.data.iter_mut().zip(noise(23 * 31)) {
            *p = v < 180;
        }
        let lengths = img.vertical_run_lengths();
        for y in 0..31 {
            for x in 0..23 {
                let (a, b) = img.vrun_at(x, y);
                assert_eq!(lengths[(y * 23 + x) as usize] as i32, b - a + 1, "({x}, {y})");
            }
        }
    }
}
