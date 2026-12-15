use rustfft::{FftPlanner, num_complex::Complex32};

pub fn spectrum(raw: &[u8]) -> (Vec<u8>, Vec<u8>) {
    const RATE: usize = 8000;
    const FPS: usize = 30;
    const N: usize = 512;
    const POINTS: usize = 700;
    let mut pcm: Vec<f32> = raw
        .as_chunks::<2>()
        .0
        .iter()
        .map(|b| i16::from_le_bytes([b[0], b[1]]) as f32)
        .collect();
    let len = pcm.len();
    if len == 0 {
        return (vec![], vec![]);
    }
    let rms: Vec<_> = (0..POINTS)
        .map(|i| {
            let a = i * len / POINTS;
            let b = ((i + 1) * len / POINTS).max(a + 1);
            (pcm[a..b].iter().map(|x| x * x).sum::<f32>() / (b - a) as f32).sqrt()
        })
        .collect();
    let peak = rms.iter().copied().fold(0f32, f32::max);
    let peaks = rms
        .iter()
        .map(|x| (255. * x / if peak == 0. { 1. } else { peak }) as u8)
        .collect();
    let frames = (len * FPS / RATE).max(1);
    pcm.resize(len + N, 0.);
    let hann: Vec<_> = (0..N)
        .map(|i| (0.5 - 0.5 * (std::f64::consts::TAU * i as f64 / (N - 1) as f64).cos()) as f32)
        .collect();
    let edges = [30usize, 130, 320, 800, 1800, 3900].map(|hz| (hz * N).div_ceil(RATE));
    let fft = FftPlanner::<f32>::new().plan_fft_forward(N);
    let mut buf = vec![Complex32::default(); N];
    let mut scratch = vec![Complex32::default(); fft.get_inplace_scratch_len()];
    let mut levels = vec![[0f32; 5]; frames];
    for (i, row) in levels.iter_mut().enumerate() {
        let start = i * RATE / FPS;
        for j in 0..N {
            buf[j] = Complex32::new(pcm[start + j] * hann[j], 0.);
        }
        fft.process_with_scratch(&mut buf, &mut scratch);
        for b in 0..5 {
            let bin = &buf[edges[b]..edges[b + 1]];
            row[b] = bin.iter().map(|x| x.norm()).sum::<f32>() / bin.len() as f32
        }
    }
    let mut bands = vec![0u8; frames * 5];
    for b in 0..5 {
        let mut col: Vec<_> = levels.iter().map(|row| row[b]).collect();
        col.sort_unstable_by(f32::total_cmp);
        let percentile = |p: f64| {
            let f = (frames - 1) as f64 * p;
            let a = col[f.floor() as usize] as f64;
            let z = col[f.ceil() as usize] as f64;
            a + (z - a) * f.fract()
        };
        let lo = percentile(0.20);
        let range = (percentile(0.97) - lo).max(1.);
        for (i, row) in levels.iter().enumerate() {
            bands[i * 5 + b] = (255. * ((row[b] as f64 - lo) / range).clamp(0., 1.).powf(0.8)) as u8
        }
    }
    (peaks, bands)
}
fn pan(m: f64) -> String {
    let a = 1. - m;
    format!("pan=stereo|c0={a:.3}*c0+{m:.3}*c1|c1={m:.3}*c0+{a:.3}*c1")
}
#[allow(clippy::too_many_arguments)]
pub fn graph(
    speed: f64,
    pitch: f64,
    follow: bool,
    reverb: f64,
    bass: f64,
    muffle: f64,
    spin: f64,
    radio: f64,
    karaoke: f64,
    hq: bool,
) -> String {
    let mut g =
        String::from("[0:a]aformat=sample_fmts=fltp:sample_rates=44100:channel_layouts=stereo");
    let ratio = if follow { speed } else { 1. } * 2f64.powf(pitch / 12.);
    let rate = |r: f64| format!(",asetrate={:.2},aresample=44100", 44100. * r);
    if (ratio - speed).abs() < 1e-4 && (speed - 1.).abs() > 1e-4 {
        g += &rate(speed)
    } else if (ratio - 1.).abs() > 1e-4 || (speed - 1.).abs() > 1e-4 {
        if hq {
            g += &format!(
                ",rubberband=tempo={speed:.4}:pitch={ratio:.5}:pitchq=quality:channels=together"
            )
        } else {
            if (ratio - 1.).abs() > 1e-4 {
                g += &rate(ratio)
            }
            let mut left = speed / ratio;
            while left.is_finite() && left > 0. && !(0.5..=2.).contains(&left) {
                let step = if left < 0.5 { 0.5 } else { 2.0 };
                g += &format!(",atempo={step:.1}");
                left /= step;
            }
            g += &format!(",atempo={left:.5}");
        }
    }
    g += "[sp];";
    if karaoke > 0. {
        let k = karaoke / 100.;
        let a = 1. - k / 2.;
        let b = k / 2.;
        g += &format!(
            "[sp]asplit=2[k0][k1];[k0]pan=stereo|c0={a:.4}*c0-{b:.4}*c1|c1={a:.4}*c1-{b:.4}*c0[ks];[k1]pan=mono|c0=0.5*c0+0.5*c1,lowpass=f=150,lowpass=f=150,volume={k:.4},pan=stereo|c0=c0|c1=c0[kb];[ks][kb]amix=inputs=2:weights='1 1':normalize=0[kar];[kar]"
        );
    } else {
        g += "[sp]"
    }
    g += "anull";
    if bass > 0. {
        g += &format!(",bass=g={:.2}:f=95:w=0.7", bass * 0.14)
    }
    if muffle > 0. {
        let cut = 20000. * (380f64 / 20000.).powf(muffle / 100.);
        g += &format!(",lowpass=f={cut:.0},lowpass=f={cut:.0}")
    }
    if radio > 0. {
        let r = radio / 100.;
        g += &format!(
            ",highpass=f={:.0}:poles=2,lowpass=f={:.0}:poles=2,equalizer=f=1700:t=q:w=1.1:g={:.2},{},acompressor=threshold={:.3}:ratio={:.2}:attack=8:release=120:makeup={:.2}",
            20. * 16f64.powf(r),
            20000. * 0.21f64.powf(r),
            3.5 * r,
            pan(0.35 * r),
            0.25 - 0.13 * r,
            1. + 2.5 * r,
            1. + 0.6 * r
        );
    }
    if spin > 0. {
        let s = spin / 100.;
        g += &format!(
            ",{},apulsator=mode=sine:hz={:.3}:amount={:.2}:offset_l=0:offset_r=0.5,volume={:.2}",
            pan(0.5 * (0.4 + s).min(1.)),
            0.06 + 0.16 * s,
            0.6 + 0.38 * s,
            1. + 0.6 * s
        );
    }
    g += "[pre];";
    if reverb > 0. {
        g += &format!(
            "[pre]asplit[d][w];[1:a]aformat=sample_fmts=fltp:channel_layouts=stereo[ir];[w][ir]afir=irnorm=-1[wv];[d][wv]amix=inputs=2:weights='{:.3} {:.3}':normalize=0[mix];[mix]",
            1. - 0.3 * reverb / 100.,
            0.9 * reverb / 100.
        )
    } else {
        g += "[pre]"
    }
    g += "alimiter=limit=0.95:level=disabled[out]";
    g
}
#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn silence() {
        assert_eq!(spectrum(&[0; 16000]), (vec![0; 700], vec![0; 150]));
    }
    #[test]
    fn short() {
        assert_eq!(spectrum(&[1, 0, 2]).0, vec![255; 700]);
    }
}
