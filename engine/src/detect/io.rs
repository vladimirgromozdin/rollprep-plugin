#[derive(Debug, Clone)]
struct WorkingImage {
    width: usize,
    height: usize,
    luma: Vec<f64>,
}

impl WorkingImage {
    fn px(&self, x: usize, y: usize) -> f64 {
        self.luma[y * self.width + x]
    }
}

fn load_working_image(path: &Path) -> Result<WorkingImage> {
    let decoded = ImageReader::open(path)
        .with_context(|| format!("failed to open image: {}", path.display()))?
        .decode()
        .with_context(|| format!("failed to decode image: {}", path.display()))?
        .into_rgb8();
    Ok(working_luma(&decoded))
}

fn working_luma(decoded: &image::RgbImage) -> WorkingImage {
    let source_width = decoded.width() as usize;
    let source_height = decoded.height() as usize;
    let step = source_width
        .max(source_height)
        .div_ceil(MAX_WORKING_DIMENSION)
        .max(1);
    let width = (source_width / step).max(1);
    let height = (source_height / step).max(1);
    // Drop partial trailing blocks as before. On a scan thinner than one
    // block along an axis, its only block uses all pixels on that axis.
    let cols = step.min(source_width);
    let rows = step.min(source_height);
    let count = (rows * cols) as f64;
    let stride = source_width * 3;
    let mut luma = vec![0.0; width * height];
    for (out, block) in luma
        .chunks_exact_mut(width)
        .zip(decoded.as_raw().chunks_exact(rows * stride))
    {
        for row in block.chunks_exact(stride) {
            for (value, pixels) in out.iter_mut().zip(row.chunks_exact(cols * 3)) {
                for rgb in pixels.chunks_exact(3) {
                    *value +=
                        (0.2126 * rgb[0] as f64 + 0.7152 * rgb[1] as f64 + 0.0722 * rgb[2] as f64)
                            / 255.0;
                }
            }
        }
        for value in out {
            *value /= count;
        }
    }
    WorkingImage {
        width,
        height,
        luma,
    }
}

#[cfg(test)]
mod io_tests {
    use super::*;

    #[test]
    fn block_luma_matches_row_major_averages_even_at_odd_sizes() {
        for (w, h) in [(7, 5), (1600, 1067), (1, 2401), (2501, 4)] {
            let input = image::RgbImage::from_fn(w, h, |x, y| {
                image::Rgb([x as u8, (3 * y) as u8, (x + 5 * y) as u8])
            });
            let work = working_luma(&input);
            let step = (w.max(h) as usize).div_ceil(MAX_WORKING_DIMENSION);
            assert_eq!(work.width, (w as usize / step).max(1));
            assert_eq!(work.height, (h as usize / step).max(1));
            for y in 0..work.height {
                for x in 0..work.width {
                    let mut sum = 0.0;
                    let mut count = 0;
                    for sy in y * step..((y + 1) * step).min(h as usize) {
                        for sx in x * step..((x + 1) * step).min(w as usize) {
                            let [r, g, b] = input.get_pixel(sx as u32, sy as u32).0;
                            sum +=
                                (0.2126 * r as f64 + 0.7152 * g as f64 + 0.0722 * b as f64) / 255.0;
                            count += 1;
                        }
                    }
                    assert_eq!(work.px(x, y), sum / count as f64);
                }
            }
        }
    }
}
