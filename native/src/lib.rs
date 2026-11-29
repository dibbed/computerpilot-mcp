//! Experimental pure kernels. No filesystem, subprocess, policy, or MCP state.
use pyo3::exceptions::PyValueError;
use pyo3::prelude::*;
use pyo3::types::PyBytes;

fn changed_span(before: &[u8], after: &[u8]) -> usize {
    if before == after {
        return 0;
    }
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
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::{changed_span, structural_depth};

    #[test]
    fn byte_span_not_mismatch_count() {
        assert_eq!(changed_span(b"abcde", b"AbcdE"), 5);
        assert_eq!(changed_span(b"abcde", b"abXYZde"), 3);
        assert_eq!(changed_span(b"abc", b"abc"), 0);
        assert_eq!(changed_span(b"", b"abc"), 3);
        assert_eq!(changed_span(b"aaaa", b"aaaaa"), 1);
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
