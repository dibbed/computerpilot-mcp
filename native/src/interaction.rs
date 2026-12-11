//! Unqualified interaction computation candidates. Never grant action authority.
use std::collections::{HashMap, HashSet};

use pyo3::exceptions::PyValueError;
use pyo3::prelude::*;
use pyo3::types::PyBytes;

pub(crate) mod geometry;
pub(crate) mod image;

const MAX_NODES: usize = 5000;
const MAX_PACKET: usize = 16 * 1024 * 1024;
const MATCH_FIELDS: usize = 9;
type Error = &'static str;

struct Packet<'a> {
    remaining: &'a [u8],
}

impl<'a> Packet<'a> {
    fn new(raw: &'a [u8]) -> Result<Self, Error> {
        if raw.len() > MAX_PACKET {
            return Err("Interaction packet exceeds byte budget");
        }
        Ok(Self { remaining: raw })
    }

    fn take(&mut self, n: usize) -> Result<&'a [u8], Error> {
        if n > self.remaining.len() {
            return Err("Truncated interaction packet");
        }
        let (head, tail) = self.remaining.split_at(n);
        self.remaining = tail;
        Ok(head)
    }

    fn number(&mut self) -> Result<usize, Error> {
        let bytes: [u8; 4] = self.take(4)?.try_into().map_err(|_| "Invalid count")?;
        Ok(u32::from_le_bytes(bytes) as usize)
    }

    fn bounded_count(&mut self, max: usize) -> Result<usize, Error> {
        let n = self.number()?;
        if n > max {
            return Err("Interaction packet exceeds count budget");
        }
        Ok(n)
    }

    fn field(&mut self) -> Result<&'a [u8], Error> {
        let n = self.number()?;
        let value = self.take(n)?;
        std::str::from_utf8(value).map_err(|_| "Invalid UTF-8 interaction field")?;
        Ok(value)
    }

    fn finish(&self) -> Result<(), Error> {
        if self.remaining.is_empty() {
            Ok(())
        } else {
            Err("Trailing interaction packet bytes")
        }
    }
}

fn match_indices(raw: &[u8]) -> Result<Vec<usize>, Error> {
    let mut packet = Packet::new(raw)?;
    let count = packet.bounded_count(MAX_NODES)?;
    let criteria_count = packet.bounded_count(MATCH_FIELDS)?;
    let mut criteria = [None; MATCH_FIELDS];
    for _ in 0..criteria_count {
        let index = packet.number()?;
        if index >= MATCH_FIELDS || criteria[index].is_some() {
            return Err("Invalid or repeated locator field");
        }
        criteria[index] = Some(packet.field()?);
    }
    let mut result = Vec::new();
    for index in 0..count {
        let mut matched = true;
        for expected in criteria {
            let actual = packet.field()?;
            if expected.is_some_and(|value| value != actual) {
                matched = false;
            }
        }
        if matched {
            result.push(index);
        }
    }
    packet.finish()?;
    Ok(result)
}

#[derive(Clone, Copy)]
struct Node<'a> {
    reference: &'a [u8],
    identity: &'a [u8],
    content: &'a [u8],
}

fn nodes<'a>(packet: &mut Packet<'a>) -> Result<Vec<Node<'a>>, Error> {
    let count = packet.bounded_count(MAX_NODES)?;
    let mut result = Vec::with_capacity(count);
    let mut refs = HashSet::with_capacity(count);
    for _ in 0..count {
        let node = Node {
            reference: packet.field()?,
            identity: packet.field()?,
            content: packet.field()?,
        };
        if node.reference.is_empty() || !refs.insert(node.reference) {
            return Err("Missing or repeated snapshot reference");
        }
        result.push(node);
    }
    Ok(result)
}

fn reuse_indices(raw: &[u8]) -> Result<Vec<Option<usize>>, Error> {
    let mut packet = Packet::new(raw)?;
    let old = nodes(&mut packet)?;
    let new = nodes(&mut packet)?;
    packet.finish()?;

    let mut old_by_ref = HashMap::with_capacity(old.len());
    let mut stable = HashMap::with_capacity(old.len());
    for (index, node) in old.iter().enumerate() {
        old_by_ref.insert(node.reference, index);
        stable
            .entry(node.identity)
            .and_modify(|previous| *previous = None)
            .or_insert(Some(index));
    }
    let mut new_counts = HashMap::with_capacity(new.len());
    for node in &new {
        *new_counts.entry(node.identity).or_insert(0_usize) += 1;
    }

    let mut used = vec![false; old.len()];
    let mut result = Vec::with_capacity(new.len());
    for node in &new {
        let prior = if new_counts.get(node.identity) == Some(&1) {
            stable.get(node.identity).copied().flatten()
        } else {
            None
        };
        // Same as the Python reference: reference fallback only if no unique
        // stable candidate exists, not if its content happens to differ.
        let prior = prior.or_else(|| old_by_ref.get(node.reference).copied());
        let index = prior.filter(|&i| !used[i] && old[i].content == node.content);
        if let Some(i) = index {
            used[i] = true;
        }
        result.push(index);
    }
    Ok(result)
}

#[pyfunction]
pub(crate) fn interaction_match_indices_v1(
    py: Python<'_>,
    packet: &Bound<'_, PyBytes>,
) -> PyResult<Vec<usize>> {
    let raw = packet.as_bytes();
    py.detach(|| match_indices(raw))
        .map_err(PyValueError::new_err)
}

#[pyfunction]
pub(crate) fn interaction_reuse_indices_v1(
    py: Python<'_>,
    packet: &Bound<'_, PyBytes>,
) -> PyResult<Vec<Option<usize>>> {
    let raw = packet.as_bytes();
    py.detach(|| reuse_indices(raw))
        .map_err(PyValueError::new_err)
}

// Batch query index. Only equality tokens enter the kernel, never raw UI text.
// Posting lists retain captured order; ambiguity is not resolved here.
fn batch_indices(raw: &[u8]) -> Result<Vec<Vec<usize>>, Error> {
    const MAX_QUERIES: usize = 64;
    let mut packet = Packet::new(raw)?;
    let count = packet.bounded_count(MAX_NODES)?;
    let query_count = packet.bounded_count(MAX_QUERIES)?;
    let mut queries = Vec::with_capacity(query_count);
    let mut postings: HashMap<(usize, &[u8]), Vec<usize>> = HashMap::new();
    for _ in 0..query_count {
        let fields = packet.bounded_count(MATCH_FIELDS)?;
        if fields == 0 {
            return Err("Empty locator");
        }
        let mut seen = [false; MATCH_FIELDS];
        let mut criteria = Vec::with_capacity(fields);
        for _ in 0..fields {
            let field = packet.number()?;
            if field >= MATCH_FIELDS || seen[field] {
                return Err("Invalid or repeated locator field");
            }
            seen[field] = true;
            let value = packet.field()?;
            postings.entry((field, value)).or_default();
            criteria.push((field, value));
        }
        queries.push(criteria);
    }
    let mut rows = Vec::with_capacity(count);
    for index in 0..count {
        let mut row = [&[][..]; MATCH_FIELDS];
        for (field, slot) in row.iter_mut().enumerate() {
            *slot = packet.field()?;
            if let Some(posting) = postings.get_mut(&(field, *slot)) {
                posting.push(index);
            }
        }
        rows.push(row);
    }
    packet.finish()?;
    Ok(queries
        .iter()
        .map(|criteria| {
            let shortest = criteria
                .iter()
                .filter_map(|key| postings.get(key))
                .min_by_key(|items| items.len());
            shortest.map_or_else(Vec::new, |items| {
                items
                    .iter()
                    .copied()
                    .filter(|&i| criteria.iter().all(|&(f, v)| rows[i][f] == v))
                    .collect()
            })
        })
        .collect())
}

#[pyfunction]
pub(crate) fn interaction_batch_indices_v1(
    py: Python<'_>,
    packet: &Bound<'_, PyBytes>,
) -> PyResult<Vec<Vec<usize>>> {
    let raw = packet.as_bytes();
    py.detach(|| batch_indices(raw))
        .map_err(PyValueError::new_err)
}

#[cfg(test)]
mod tests {
    use super::{batch_indices, match_indices, reuse_indices, MATCH_FIELDS, MAX_NODES};

    fn number(out: &mut Vec<u8>, value: usize) {
        out.extend_from_slice(&(value as u32).to_le_bytes());
    }

    fn field(out: &mut Vec<u8>, value: &[u8]) {
        number(out, value.len());
        out.extend_from_slice(value);
    }

    fn rows(out: &mut Vec<u8>, values: &[(&str, &str, &str)]) {
        number(out, values.len());
        for (reference, identity, content) in values {
            for value in [reference, identity, content] {
                field(out, value.as_bytes());
            }
        }
    }

    #[test]
    fn exact_match_keeps_order_and_unicode() {
        let mut raw = Vec::new();
        number(&mut raw, 3);
        number(&mut raw, 1);
        number(&mut raw, 1);
        field(&mut raw, "می‌روم".as_bytes());
        for name in ["می‌روم", "ميروم", "می‌روم"] {
            for i in 0..MATCH_FIELDS {
                field(&mut raw, if i == 1 { name.as_bytes() } else { b"" });
            }
        }
        assert_eq!(match_indices(&raw), Ok(vec![0, 2]));
        for end in 0..raw.len() {
            assert!(match_indices(&raw[..end]).is_err());
        }
        raw.push(0);
        assert!(match_indices(&raw).is_err());
    }

    #[test]
    fn batch_index_preserves_order_and_ambiguity() {
        let mut raw = Vec::new();
        number(&mut raw, 3);
        number(&mut raw, 2);
        // Query 0 matches both repeated names, query 1 matches only one ID.
        for (index, value) in [(1, b"same".as_slice()), (2, b"second".as_slice())] {
            number(&mut raw, 1);
            number(&mut raw, index);
            field(&mut raw, value);
        }
        for (name, id) in [("same", "first"), ("same", "second"), ("other", "third")] {
            for i in 0..MATCH_FIELDS {
                field(
                    &mut raw,
                    match i {
                        1 => name.as_bytes(),
                        2 => id.as_bytes(),
                        _ => b"",
                    },
                );
            }
        }
        assert_eq!(batch_indices(&raw), Ok(vec![vec![0, 1], vec![1]]));
        for end in 0..raw.len() {
            assert!(batch_indices(&raw[..end]).is_err());
        }
        let mut excessive = Vec::new();
        number(&mut excessive, 0);
        number(&mut excessive, 65);
        assert!(batch_indices(&excessive).is_err());
    }

    #[test]
    fn reuse_unique_identity_duplicate_and_changed_content() {
        let mut raw = Vec::new();
        rows(
            &mut raw,
            &[
                ("a", "unique", "one"),
                ("b", "dup", "two"),
                ("c", "dup", "three"),
            ],
        );
        rows(
            &mut raw,
            &[
                ("x", "unique", "one"),
                ("b", "dup", "two"),
                ("y", "dup", "three"),
            ],
        );
        assert_eq!(reuse_indices(&raw), Ok(vec![Some(0), Some(1), None]));
        let mut changed = Vec::new();
        rows(
            &mut changed,
            &[("a", "unique", "one"), ("b", "other", "two")],
        );
        rows(&mut changed, &[("b", "unique", "two")]);
        assert_eq!(reuse_indices(&changed), Ok(vec![None]));
        let mut duplicates = Vec::new();
        rows(&mut duplicates, &[("a", "x", "one"), ("a", "y", "two")]);
        rows(&mut duplicates, &[]);
        assert!(reuse_indices(&duplicates).is_err());
        assert!(reuse_indices(&((MAX_NODES + 1) as u32).to_le_bytes()).is_err());
    }
}
