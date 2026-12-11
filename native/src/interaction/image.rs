//! Rasterize redaction rectangles, never receive screenshot pixels.
//! Half-open rectangles, exact union, bounded memory and deterministic output.
use pyo3::exceptions::PyValueError;
use pyo3::prelude::*;
use pyo3::types::PyBytes;

const MAX_SIDE: usize = 8192;
const MAX_PIXELS: usize = 4_000_000;
const MAX_MASKS: usize = 5000;

fn rasterize(raw: &[u8]) -> Result<Vec<u8>, &'static str> {
    if raw.len() < 8 || !(raw.len() - 8).is_multiple_of(16) || (raw.len() - 8) / 16 > MAX_MASKS {
        return Err("Invalid redaction packet length");
    }
    let number =
        |bytes: &[u8]| u32::from_le_bytes([bytes[0], bytes[1], bytes[2], bytes[3]]) as usize;
    let width = number(&raw[..4]);
    let height = number(&raw[4..8]);
    let pixels = width.checked_mul(height).ok_or("Redaction area overflow")?;
    if width == 0 || height == 0 || width > MAX_SIDE || height > MAX_SIDE || pixels > MAX_PIXELS {
        return Err("Invalid redaction dimensions");
    }
    // Sweep events update a horizontal difference array. Work is bounded by
    // O(width*height + masks), including heavily overlapping rectangles.
    let mut events = vec![Vec::<(usize, usize, i32)>::new(); height + 1];
    for row in raw[8..].as_chunks::<16>().0 {
        let l = number(&row[0..4]);
        let t = number(&row[4..8]);
        let r = number(&row[8..12]);
        let b = number(&row[12..16]);
        if l >= r || t >= b || r > width || b > height {
            return Err("Redaction rectangle is outside the authorized crop");
        }
        events[t].push((l, r, 1));
        events[b].push((l, r, -1));
    }
    let mut difference = vec![0_i32; width + 1];
    let mut output = vec![0_u8; pixels];
    for (y, changes) in events.iter().take(height).enumerate() {
        for &(l, r, sign) in changes {
            difference[l] += sign;
            difference[r] -= sign;
        }
        let mut coverage = 0_i32;
        for (x, value) in difference.iter().take(width).enumerate() {
            coverage += value;
            if coverage > 0 {
                output[y * width + x] = 255;
            }
        }
    }
    Ok(output)
}

#[pyfunction]
pub(crate) fn interaction_redaction_mask_v1<'py>(
    py: Python<'py>,
    packet: &Bound<'_, PyBytes>,
) -> PyResult<Bound<'py, PyBytes>> {
    let raw = packet.as_bytes();
    let result = py
        .detach(|| rasterize(raw))
        .map_err(PyValueError::new_err)?;
    Ok(PyBytes::new(py, &result))
}

#[cfg(test)]
mod tests {
    use super::rasterize;

    #[test]
    fn overlapping_masks_and_empty_mask() {
        let data: [u32; 10] = [3, 2, 0, 0, 2, 1, 1, 0, 3, 2];
        let raw: Vec<u8> = data.into_iter().flat_map(u32::to_le_bytes).collect();
        assert_eq!(rasterize(&raw), Ok(vec![255, 255, 255, 0, 255, 255]));
        assert_eq!(rasterize(&raw[..8]), Ok(vec![0; 6]));
        assert!(rasterize(&raw[..raw.len() - 1]).is_err());
    }
}
