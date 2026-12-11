//! Bounded integer geometry. No window handles or input operations.
use pyo3::exceptions::PyValueError;
use pyo3::prelude::*;
use pyo3::types::PyBytes;

const LIMIT: i64 = 1_000_000;
const MAX_BATCH: usize = 5000;
type Rect = [i64; 4];
type Error = &'static str;

fn valid(r: Rect) -> bool {
    r.iter().all(|v| (-LIMIT..=LIMIT).contains(v)) && r[0] < r[2] && r[1] < r[3]
}

pub(super) fn clip(r: Rect, bounds: Rect) -> Option<Rect> {
    let intersection = [
        r[0].max(bounds[0]),
        r[1].max(bounds[1]),
        r[2].min(bounds[2]),
        r[3].min(bounds[3]),
    ];
    valid(intersection).then_some(intersection)
}

// Input is a fixed-width little-endian i32 packet. The byte limit and record
// count are checked before allocation; all arithmetic uses bounded i64.
fn records<const N: usize>(raw: &[u8]) -> Result<impl Iterator<Item = [i64; N]> + '_, Error> {
    if !raw.len().is_multiple_of(N * 4) || raw.len() / (N * 4) > MAX_BATCH {
        return Err("Invalid geometry packet length");
    }
    Ok(raw.chunks_exact(N * 4).map(|row| {
        std::array::from_fn(|i| {
            let at = i * 4;
            i32::from_le_bytes([row[at], row[at + 1], row[at + 2], row[at + 3]]) as i64
        })
    }))
}

fn intersections(raw: &[u8]) -> Result<Vec<Option<Rect>>, Error> {
    records::<8>(raw)?
        .map(|[l, t, r, b, x, y, w, h]| {
            let first = [l, t, r, b];
            let second = [x, y, w, h];
            if !valid(first) || !valid(second) {
                return Err("Invalid rectangle");
            }
            Ok(clip(first, second))
        })
        .collect()
}

fn transform(row: [i64; 10]) -> Result<Rect, Error> {
    let [l, t, r, b, ox, oy, nx, dx, ny, dy] = row;
    if !valid([l, t, r, b])
        || !(-LIMIT..=LIMIT).contains(&ox)
        || !(-LIMIT..=LIMIT).contains(&oy)
        || [nx, dx, ny, dy].iter().any(|v| !(1..=10_000).contains(v))
    {
        return Err("Invalid geometry transform");
    }
    // Conservative half-open coverage: floor left/top, ceil right/bottom,
    // including negative monitor origins. Exact rational DPI/zoom scaling.
    let result = [
        ox + (l * nx).div_euclid(dx),
        oy + (t * ny).div_euclid(dy),
        ox - (-r * nx).div_euclid(dx),
        oy - (-b * ny).div_euclid(dy),
    ];
    if !valid(result) {
        return Err("Transformed rectangle exceeds coordinate budget");
    }
    Ok(result)
}

#[pyfunction]
pub(crate) fn interaction_clip_rects_v1(
    py: Python<'_>,
    packet: &Bound<'_, PyBytes>,
) -> PyResult<Vec<Option<Rect>>> {
    let raw = packet.as_bytes();
    py.detach(|| intersections(raw))
        .map_err(PyValueError::new_err)
}

#[pyfunction]
pub(crate) fn interaction_transform_rects_v1(
    py: Python<'_>,
    packet: &Bound<'_, PyBytes>,
) -> PyResult<Vec<Rect>> {
    let raw = packet.as_bytes();
    py.detach(|| {
        records::<10>(raw)?
            .map(transform)
            .collect::<Result<Vec<_>, _>>()
    })
    .map_err(PyValueError::new_err)
}

#[cfg(test)]
mod tests {
    use super::{intersections, transform};

    #[test]
    fn rational_transform_negative_origin_and_rounding() {
        assert_eq!(
            transform([-3, -1, 5, 3, -1920, 0, 5, 4, 3, 2]),
            Ok([-1924, -2, -1913, 5])
        );
        assert!(transform([0, 0, 1, 1, 0, 0, 1, 0, 1, 1]).is_err());
        assert!(transform([0, 0, 1_000_000, 1, 0, 0, 2, 1, 1, 1]).is_err());
    }

    #[test]
    fn intersection_is_half_open_and_packet_is_bounded() {
        let row: [i32; 8] = [-10, -5, 2, 5, 0, 0, 4, 4];
        let raw: Vec<u8> = row.into_iter().flat_map(i32::to_le_bytes).collect();
        assert_eq!(intersections(&raw), Ok(vec![Some([0, 0, 2, 4])]));
        assert!(intersections(&raw[..31]).is_err());
    }
}
