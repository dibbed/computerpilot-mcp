//! Experimental pure kernels. No filesystem, subprocess, policy, or MCP state.
use pyo3::exceptions::PyValueError;
use pyo3::prelude::*;
use pyo3::types::PyBytes;

mod interaction;

const SPAN_BLOCK_BYTES: usize = 4096;

fn changed_span(before: &[u8], after: &[u8]) -> usize {
    if before == after {
        return 0;
    }
    let common = before.len().min(after.len());
    let mut prefix = 0;
    // Equal slices use the optimized byte comparison rather than scanning
    // every matching byte. Only the first mismatching block needs refinement.
    while common - prefix >= SPAN_BLOCK_BYTES
        && before[prefix..prefix + SPAN_BLOCK_BYTES] == after[prefix..prefix + SPAN_BLOCK_BYTES]
    {
        prefix += SPAN_BLOCK_BYTES;
    }
    prefix += before[prefix..common]
        .iter()
        .zip(after[prefix..common].iter())
        .take_while(|(left, right)| left == right)
        .count();

    let mut suffix = 0;
    let remaining = common - prefix;
    // Bound suffix comparisons by the remaining common span; repetitive
    // inputs must not count a byte in both the prefix and suffix.
    while remaining - suffix >= SPAN_BLOCK_BYTES {
        let before_end = before.len() - suffix;
        let after_end = after.len() - suffix;
        if before[before_end - SPAN_BLOCK_BYTES..before_end]
            != after[after_end - SPAN_BLOCK_BYTES..after_end]
        {
            break;
        }
        suffix += SPAN_BLOCK_BYTES;
    }
    suffix += before[..before.len() - suffix]
        .iter()
        .rev()
        .zip(after[..after.len() - suffix].iter().rev())
        .take(remaining - suffix)
        .take_while(|(left, right)| left == right)
        .count();
    before.len().max(after.len()) - prefix - suffix
}

// Only ASCII structural characters matter. Input is assumed to be UTF-8;
// the Python transport retains strict decoding and full JSON validation.
fn structural_depth(text: &[u8], max_depth: i64) -> Result<usize, usize> {
    let mut depth = 0_usize;
    let mut max_observed = 0_usize;
    let mut in_string = false;
    let mut escape = false;
    for &byte in text {
        if in_string {
            if escape {
                escape = false;
            } else if byte == b'\\' {
                escape = true;
            } else if byte == b'"' {
                in_string = false;
            }
        } else {
            match byte {
                b'"' => in_string = true,
                b'{' | b'[' => {
                    depth += 1;
                    max_observed = max_observed.max(depth);
                    if max_depth < 0 || depth as u64 > max_depth as u64 {
                        return Err(depth);
                    }
                }
                b'}' | b']' => depth = depth.saturating_sub(1),
                _ => {}
            }
        }
    }
    Ok(max_observed)
}

#[pyfunction]
fn changed_bytes(py: Python<'_>, before: &Bound<'_, PyBytes>, after: &Bound<'_, PyBytes>) -> usize {
    let before = before.as_bytes();
    let after = after.as_bytes();
    py.detach(|| changed_span(before, after))
}

#[pyfunction]
#[pyo3(signature = (text, max_depth = 32))]
fn scan_json_depth_utf8(
    py: Python<'_>,
    text: &Bound<'_, PyBytes>,
    max_depth: i64,
) -> PyResult<usize> {
    let text = text.as_bytes();
    py.detach(|| structural_depth(text, max_depth))
        .map_err(|depth| {
            PyValueError::new_err(format!(
                "JSON structural depth {depth} exceeds ceiling of {max_depth}"
            ))
        })
}

#[pymodule]
fn computerpilot_native(module: &Bound<'_, PyModule>) -> PyResult<()> {
    module.add("API_VERSION", 1)?;
    module.add_function(wrap_pyfunction!(changed_bytes, module)?)?;
    module.add_function(wrap_pyfunction!(scan_json_depth_utf8, module)?)?;
    module.add("INTERACTION_CANDIDATE_API", 1)?;
    for name in [
        "INTERACTION_MATCH_REVISION",
        "INTERACTION_REUSE_REVISION",
        "INTERACTION_BATCH_REVISION",
        "INTERACTION_CLIP_REVISION",
        "INTERACTION_TRANSFORM_REVISION",
        "INTERACTION_REDACTION_REVISION",
    ] {
        module.add(name, 1)?;
    }
    module.add_function(wrap_pyfunction!(
        interaction::interaction_batch_indices_v1,
        module
    )?)?;
    module.add_function(wrap_pyfunction!(
        interaction::geometry::interaction_clip_rects_v1,
        module
    )?)?;
    module.add_function(wrap_pyfunction!(
        interaction::geometry::interaction_transform_rects_v1,
        module
    )?)?;
    module.add_function(wrap_pyfunction!(
        interaction::image::interaction_redaction_mask_v1,
        module
    )?)?;
    module.add_function(wrap_pyfunction!(
        interaction::interaction_match_indices_v1,
        module
    )?)?;
    module.add_function(wrap_pyfunction!(
        interaction::interaction_reuse_indices_v1,
        module
    )?)?;
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::{changed_span, structural_depth, SPAN_BLOCK_BYTES};

    #[test]
    fn byte_span_not_mismatch_count() {
        assert_eq!(changed_span(b"abcde", b"AbcdE"), 5);
        assert_eq!(changed_span(b"abcde", b"abXYZde"), 3);
        assert_eq!(changed_span(b"abc", b"abc"), 0);
        assert_eq!(changed_span(b"", b"abc"), 3);
        assert_eq!(changed_span(b"aaaa", b"aaaaa"), 1);
    }

    fn scalar_span(before: &[u8], after: &[u8]) -> usize {
        let common = before.len().min(after.len());
        let prefix = before
            .iter()
            .zip(after.iter())
            .take_while(|(left, right)| left == right)
            .count();
        let suffix = before
            .iter()
            .rev()
            .zip(after.iter().rev())
            .take(common - prefix)
            .take_while(|(left, right)| left == right)
            .count();
        before.len().max(after.len()) - prefix - suffix
    }

    #[test]
    fn byte_span_matches_scalar_at_block_boundaries() {
        let block = SPAN_BLOCK_BYTES;
        for size in [0, 1, block - 1, block, block + 1, 2 * block, 4 * block + 7] {
            for repeated in [false, true] {
                let before: Vec<u8> = (0..size)
                    .map(|i| if repeated { b'a' } else { (i % 251) as u8 })
                    .collect();
                assert_eq!(changed_span(&before, &before), 0);
                for position in [0, 1, block - 1, block, block + 1, size / 2, size] {
                    let start = position.min(size);
                    for removed in [0, 1, 3, block] {
                        let end = (start + removed).min(size);
                        for inserted in [b"".as_slice(), b"X".as_slice(), b"aaa".as_slice()] {
                            let after = [&before[..start], inserted, &before[end..]].concat();
                            let expected = scalar_span(&before, &after);
                            assert_eq!(changed_span(&before, &after), expected);
                            assert_eq!(changed_span(&after, &before), expected);
                        }
                    }
                }
            }
        }
    }

    #[test]
    fn structural_depth_ignores_quoted_brackets() {
        assert_eq!(structural_depth(br#"{"x":"[{]"}"#, 32), Ok(1));
        assert_eq!(structural_depth(b"[[[]]]", 2), Err(3));
        assert_eq!(structural_depth(b"]]}{{", 32), Ok(2));
        assert_eq!(structural_depth(b"", -1), Ok(0));
        assert_eq!(structural_depth(b"{", -1), Err(1));
    }
}
