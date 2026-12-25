//! Glyph classifier: Audiveris 5.11 BasicClassifier (110 inputs, 149 hidden,
//! 149 sigmoid outputs) applied to MixGlyphDescriptor features.

use std::sync::OnceLock;

use crate::binary::Component;
use crate::features::{self, Geometry, Orientation};
use crate::labels::OUTPUT_LABELS;

#[derive(serde::Deserialize)]
struct ModelFile {
    means: Vec<f64>,
    stds: Vec<f64>,
    hidden_weights: Vec<Vec<f64>>,
    output_weights: Vec<Vec<f64>>,
}

/// Fully connected sigmoid layer, weights stored by input.
struct Layer {
    bias: Vec<f64>,
    /// by_input[i][j]: weight of input i for output j.
    by_input: Vec<Vec<f64>>,
}

impl Layer {
    /// From one row per output: the bias followed by the input weights.
    fn new(rows: &[Vec<f64>]) -> Self {
        let inputs = rows[0].len() - 1;
        Self {
            bias: rows.iter().map(|row| row[0]).collect(),
            by_input: (0..inputs)
                .map(|i| rows.iter().map(|row| row[i + 1]).collect())
                .collect(),
        }
    }
}

struct Model {
    means: Vec<f64>,
    stds: Vec<f64>,
    hidden: Layer,
    output: Layer,
}

static MODEL: OnceLock<Model> = OnceLock::new();

fn model() -> &'static Model {
    MODEL.get_or_init(|| {
        let file: ModelFile = serde_json::from_slice(include_bytes!("../assets/classifier.json"))
            .expect("classifier model");
        Model {
            hidden: Layer::new(&file.hidden_weights),
            output: Layer::new(&file.output_weights),
            means: file.means,
            stds: file.stds,
        }
    })
}

/// Layer outputs; each sums its inputs from last to first, then the bias.
fn forward(input: &[f64], layer: &Layer) -> Vec<f64> {
    assert_eq!(input.len(), layer.by_input.len(), "classifier input length");
    let mut sums = vec![0.0f64; layer.bias.len()];
    for (weights, &v) in layer.by_input.iter().zip(input).rev() {
        for (sum, &w) in sums.iter_mut().zip(weights) {
            *sum += w * v;
        }
    }
    for (sum, &bias) in sums.iter_mut().zip(&layer.bias) {
        *sum += bias;
        *sum = 1.0 / (1.0 + (-*sum).exp());
    }
    sums
}

/// Ranked (shape, grade) evaluations of a glyph, best first.
pub fn classify(glyph: &Component, interline: i32) -> Vec<(&'static str, f64)> {
    let b = glyph.bounds;
    let geo = Geometry {
        width: b.w as usize,
        height: b.h as usize,
        left: b.x,
        top: b.y,
        interline: interline as u32,
        orientation: Orientation::Vertical,
    };
    let Ok(raw) = features::from_bitmap(geo, &glyph.mask()) else {
        return Vec::new();
    };
    let m = model();
    let norm: Vec<f64> = raw
        .iter()
        .zip(&m.means)
        .zip(&m.stds)
        .map(|((v, mu), s)| (v - mu) / s)
        .collect();
    let hidden = forward(&norm, &m.hidden);
    let scores = forward(&hidden, &m.output);
    let mut out: Vec<(&'static str, f64)> = OUTPUT_LABELS.iter().copied().zip(scores).collect();
    out.sort_by(|a, b| b.1.partial_cmp(&a.1).unwrap());
    out
}
