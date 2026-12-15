#[allow(clippy::too_many_arguments)]
pub fn meter(
    dt: f64,
    ms: f64,
    tempo: f64,
    playing: bool,
    energy: f64,
    bands: &[u8],
    mut bars: [f64; 5],
) -> (f64, [f64; 5]) {
    let energy = ease(energy, playing as u8 as f64, dt, 7.);
    let f = (ms * tempo / 1000. * 30.).max(0.);
    let frames = bands.as_chunks::<5>().0;
    for (i, bar) in bars.iter_mut().enumerate() {
        let target = if playing && !frames.is_empty() {
            let at = |n: usize| frames[n.min(frames.len() - 1)][i] as f64;
            (at(f as usize) * (1. - f.fract()) + at((f as usize).saturating_add(1)) * f.fract())
                / 255.
        } else {
            0.
        };
        *bar = ease(*bar, target, dt, if target > *bar { 34. } else { 9. })
    }
    (energy, bars)
}
fn ease(current: f64, target: f64, dt: f64, speed: f64) -> f64 {
    current + (target - current) * (1. - (-dt * speed).exp())
}
#[allow(clippy::too_many_arguments)]
pub fn advance_wave(
    dt: f64,
    width: f64,
    shown: f64,
    pos: f64,
    bass: f64,
    target_bass: f64,
    grow: f64,
    has_peaks: bool,
    hover: f64,
    hovering: bool,
) -> (f64, f64, f64, f64, bool) {
    let gap = (pos - shown).abs();
    let shown = if gap * width < 3. {
        pos
    } else {
        ease(shown, pos, dt, 14.)
    };
    let grow = if has_peaks {
        (grow + dt / 0.9).min(1.)
    } else {
        grow
    };
    let hover = ease(hover, hovering as u8 as f64, dt, 12.);
    let moving = (grow > 0. && grow < 1.) || gap > 0.0005 || (hover > 0.01 && hover < 0.99);
    (shown, ease(bass, target_bass, dt, 6.), grow, hover, moving)
}
pub fn wave_bars(peaks: &[u8], width: usize, height: f64, grow: f64) -> Vec<(usize, f64)> {
    let cols = (width / 5).max(1);
    (0..cols)
        .map(|i| {
            let level = peaks.get(i * peaks.len() / cols).copied().unwrap_or(0) as f64 / 255.;
            let t = (grow * 1.8 - 0.8 * i as f64 / cols as f64).clamp(0., 1.);
            let bar = level * level * (height - 22.) * (1. - (1. - t).powi(3));
            (i * 5, bar.max(3.).min(height - 8.))
        })
        .collect()
}
