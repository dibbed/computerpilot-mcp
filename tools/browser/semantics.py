"""Bounded semantic browser snapshots and query helpers."""

from __future__ import annotations

import json
from collections import defaultdict
from typing import Any

ANCESTOR_IDS_JS = r"""(el) => {
  const ids = [];
  let depth = 0;
  for (let p = el.parentElement || el.getRootNode().host || null;
       p; p = p.parentElement || p.getRootNode().host || null) {
    if (++depth > 128) return null;
    const id = p.getAttribute("data-testid");
    if (id) {
      if (id.length > 500 || ids.length >= 16) return null;
      ids.unshift(id);
    }
  }
  return ids;
}"""

_SEMANTIC_SNAPSHOT_JS = r"""
(options) => {
  const maxNodes = typeof options === "number" ? options : options.maxNodes;
  const maskEditable = typeof options !== "number" && options.maskEditable === true;
  if (maskEditable && options.allowedOrigin && location.origin !== options.allowedOrigin)
    return {nodes: [], source_node_count: 0, source_origin: location.origin};
  const ancestorIds = __ANCESTOR_IDS_JS__;
  const implicitRole = (el) => {
    const explicit = el.getAttribute("role");
    if (explicit) return explicit.trim().toLowerCase();
    const tag = el.tagName.toLowerCase();
    if (tag === "button") return "button";
    if (tag === "a" && el.hasAttribute("href")) return "link";
    if (tag === "select") return "combobox";
    if (tag === "textarea") return "textbox";
    if (tag === "summary") return "button";
    if (tag === "img") return "img";
    if (tag === "input") {
      const type = (el.getAttribute("type") || "text").toLowerCase();
      if (type === "checkbox") return "checkbox";
      if (type === "radio") return "radio";
      if (["button", "submit", "reset", "image"].includes(type)) return "button";
      if (type === "range") return "slider";
      if (type === "number") return "spinbutton";
      // File pickers have no textbox role in the browser accessibility tree.
      if (type === "file") return null;
      if (type !== "hidden") return "textbox";
    }
    if (/^h[1-6]$/.test(tag)) return "heading";
    if (maskEditable && tag === "p") return "paragraph";
    if (maskEditable && tag === "li") return "listitem";
    if (maskEditable && tag === "td") return "cell";
    if (maskEditable && tag === "th") return "columnheader";
    return null;
  };

  // Do not recover editable text through a parent, associated label, or
  // aria-labelledby reference. This is observation redaction, not a general
  // detector of arbitrary secrets embedded in public page content.
  const editableSelector = [
    "textarea", "select", "[role=textbox]", "[role=combobox]",
    "[contenteditable]:not([contenteditable=false])",
    "input:not([type=button]):not([type=submit]):not([type=reset]):not([type=image])"
  ].join(",");
  const composedMatches = (el, selector) => {
    for (let node = el; node; node = node.parentElement || node.getRootNode().host || null) {
      if (node.matches(selector)) return true;
    }
    return false;
  };
  const isEditable = (el) => Boolean(el.isContentEditable ||
    (maskEditable ? composedMatches(el, editableSelector) : el.closest(editableSelector)));
  const isHiddenTree = (el) => Boolean(maskEditable
    ? composedMatches(el, "[hidden],[aria-hidden=true],[inert]")
    : el.closest("[hidden],[aria-hidden=true],[inert]"));
  const textHidden = (el) => {
    if (isHiddenTree(el)) return true;
    const style = window.getComputedStyle(el);
    return style.display === "none" || style.visibility === "hidden" || style.visibility === "collapse";
  };
  const readText = (el) => {
    if (!maskEditable) return (el.innerText || el.textContent || "").trim();
    if (isEditable(el) || textHidden(el) || el.shadowRoot) return "";
    if (!el.querySelector(editableSelector + ",[hidden],[aria-hidden=true],[inert]")) {
      return (typeof el.innerText === "string" ? el.innerText : (el.textContent || "")).trim();
    }
    const walker = document.createTreeWalker(el, NodeFilter.SHOW_ELEMENT | NodeFilter.SHOW_TEXT, {
      acceptNode(node) {
        if (node.nodeType === Node.ELEMENT_NODE) {
          if (isEditable(node) || textHidden(node) || node.matches("script,style"))
            return NodeFilter.FILTER_REJECT;
          return NodeFilter.FILTER_SKIP;
        }
        return NodeFilter.FILTER_ACCEPT;
      }
    });
    let text = "";
    let current;
    // Keep an over-limit sentinel character so the Python boundary can mark
    // incomplete fields rather than treating truncated identifiers as exact.
    while ((current = walker.nextNode()) && text.length <= 4000) {
      text += (current.nodeValue || "").slice(0, 4001 - text.length);
    }
    return text.trim();
  };

  const associatedLabel = (el) => {
    if (el.id) {
      try {
        const root = maskEditable ? el.getRootNode() : document;
        const label = root.querySelector('label[for="' + CSS.escape(el.id) + '"]');
        if (label) return readText(label);
      } catch (_) {}
    }
    const parent = el.closest("label");
    return parent ? readText(parent) : "";
  };

  const accessibleName = (el, allowContent = true) => {
    const aria = (el.getAttribute("aria-label") || "").trim();
    if (aria) return aria;
    const labelledBy = (el.getAttribute("aria-labelledby") || "").trim();
    if (labelledBy) {
      const text = labelledBy
        .split(/\s+/)
        .map((id) => (maskEditable ? el.getRootNode() : document).getElementById(id))
        .filter(Boolean)
        .map((node) => readText(node))
        .filter(Boolean)
        .join(" ");
      if (text) return text;
    }
    const label = associatedLabel(el);
    if (label) return label;
    const alt = (el.getAttribute("alt") || "").trim();
    if (alt) return alt;
    const title = (el.getAttribute("title") || "").trim();
    if (title) return title;
    const placeholder = (el.getAttribute("placeholder") || "").trim();
    if (placeholder) return placeholder;
    if (el instanceof HTMLInputElement) {
      const type = (el.type || "").toLowerCase();
      if (["button", "submit", "reset"].includes(type) && el.value) return el.value.trim();
    }
    return allowContent ? readText(el) : "";
  };

  const isVisible = (el) => {
    const style = window.getComputedStyle(el);
    if (style.display === "none" || style.visibility === "hidden") return false;
    if (el.hidden || el.getAttribute("aria-hidden") === "true" || (maskEditable && isHiddenTree(el))) return false;
    const rect = el.getBoundingClientRect();
    return rect.width > 0 && rect.height > 0;
  };

  const selector = [
    "button", "a[href]", "input:not([type=hidden])", "select", "textarea",
    "summary", "[role]", "[aria-label]", "[aria-labelledby]", "[data-testid]",
    "[contenteditable=true]", "h1", "h2", "h3", "h4", "h5", "h6"
  ].concat(maskEditable ? ["p", "li", "td", "th"] : []).join(",");

  // Count all visible candidates, but only project the requested prefix.
  // Keep visibility and document order identical to the unbounded snapshot.
  let visible;
  let scanTruncated = false;
  if (!maskEditable) {
    visible = Array.from(document.querySelectorAll(selector)).filter(isVisible);
  } else {
    visible = [];
    // Open roots only. Bound total DOM traversal and signal incomplete scans
    // rather than allowing a partial tree to authorize a unique target.
    const roots = [{root: document, depth: 0}];
    let scanned = 0;
    while (roots.length) {
      const {root, depth} = roots.shift();
      const walker = document.createTreeWalker(root, NodeFilter.SHOW_ELEMENT);
      let el;
      while ((el = walker.nextNode())) {
        if (++scanned > 100000 || visible.length > maxNodes) {
          scanTruncated = true;
          break;
        }
        if (el.matches(selector) && isVisible(el)) visible.push(el);
        if (el.shadowRoot && !textHidden(el) && !isEditable(el)) {
          if (depth >= 8 || roots.length >= 1000) scanTruncated = true;
          else roots.push({root: el.shadowRoot, depth: depth + 1});
        }
      }
      if (scanTruncated) break;
    }
  }
  const nodes = visible.slice(0, maxNodes).map((el) => {
      const role = implicitRole(el);
      const input = el instanceof HTMLInputElement || el instanceof HTMLTextAreaElement || el instanceof HTMLSelectElement;
      const editable = el.isContentEditable || el instanceof HTMLTextAreaElement ||
        (el instanceof HTMLInputElement && !["button", "submit", "reset", "image"].includes(el.type.toLowerCase())) ||
        el instanceof HTMLSelectElement;
      const sensitive = (el instanceof HTMLInputElement && el.type.toLowerCase() === "password") ||
        (maskEditable && (editable || isEditable(el)));
      const name = accessibleName(el, !sensitive);
      const text = sensitive ? "" : readText(el);
      return {
        role,
        name,
        // A file input exposes an accessible label even when it comes from
        // aria-label rather than a visible <label> tag. Refs need this locator.
        label: associatedLabel(el) ||
          (el instanceof HTMLInputElement && el.type.toLowerCase() === "file" ? name || null : null),
        text,
        test_id: el.getAttribute("data-testid"),
        tag: el.tagName.toLowerCase(),
        disabled: Boolean(el.disabled) || el.getAttribute("aria-disabled") === "true",
        selected: el.getAttribute("aria-selected") === "true" || Boolean(el.selected),
        expanded: el.hasAttribute("aria-expanded") ? el.getAttribute("aria-expanded") === "true" : null,
        checked: el.hasAttribute("aria-checked")
          ? el.getAttribute("aria-checked") === "true"
          : (("checked" in el) ? Boolean(el.checked) : null),
        value: input && !sensitive ? String(el.value || "") : null,
        sensitive,
        ...(maskEditable ? {ancestors: ancestorIds(el)} : {})
      };
    });
  return {nodes, source_node_count: scanTruncated ? Math.max(visible.length, maxNodes + 1) : visible.length,
    source_origin: maskEditable ? location.origin : null};
}
""".replace("__ANCESTOR_IDS_JS__", ANCESTOR_IDS_JS)


def _clean_text(value: object, limit: int) -> str | None:
    if value is None:
        return None
    text = " ".join(str(value).split())
    if not text:
        return None
    if len(text) > limit:
        return text[:limit]
    return text


def _target_key(node: dict[str, Any]) -> tuple[str | None, ...]:
    return (
        node.get("role"),
        node.get("name"),
        node.get("label"),
        node.get("text"),
        node.get("test_id"),
        node.get("tag"),
    )


async def build_snapshot(
    page: Any,
    *,
    generation: int,
    page_id: str,
    max_nodes: int,
    max_text_chars: int,
    mask_editable: bool = False,
    allowed_origin: str | None = None,
) -> dict[str, Any]:
    """Collect a bounded semantic representation of the active page."""

    max_nodes = max(1, max_nodes)
    max_text_chars = max(1, max_text_chars)
    options: int | dict[str, Any] = (
        {"maxNodes": max_nodes, "maskEditable": True, "allowedOrigin": allowed_origin} if mask_editable else max_nodes
    )
    snapshot = await page.evaluate(_SEMANTIC_SNAPSHOT_JS, options)
    raw = snapshot.get("nodes") if isinstance(snapshot, dict) else None
    reported_count = snapshot.get("source_node_count") if isinstance(snapshot, dict) else None
    if not isinstance(raw, list):
        raw = []
    source_node_count = (
        max(len(raw), reported_count)
        if isinstance(reported_count, int) and not isinstance(reported_count, bool)
        else len(raw)
    )

    nodes: list[dict[str, Any]] = []
    total_text_chars = 0
    ordinals: defaultdict[tuple[str | None, ...], int] = defaultdict(int)
    truncated = False

    for item in raw:
        if len(nodes) >= max_nodes:
            truncated = True
            break
        if not isinstance(item, dict):
            continue

        node: dict[str, Any] = {
            "ref": f"n{len(nodes) + 1}",
            "role": _clean_text(item.get("role"), 100),
            "name": _clean_text(item.get("name"), 2_000),
            "label": _clean_text(item.get("label"), 2_000),
            "text": _clean_text(item.get("text"), 4_000),
            "test_id": _clean_text(item.get("test_id"), 500),
            "tag": _clean_text(item.get("tag"), 100),
            "disabled": bool(item.get("disabled", False)),
            "selected": bool(item.get("selected", False)),
            "expanded": item.get("expanded") if isinstance(item.get("expanded"), bool) else None,
            "checked": item.get("checked") if isinstance(item.get("checked"), bool) else None,
            "value": _clean_text(item.get("value"), 2_000),
        }
        if mask_editable:
            node["sensitive"] = bool(item.get("sensitive", False))
            ancestors = item.get("ancestors")
            if not isinstance(ancestors, list) or len(ancestors) > 16 or any(
                not isinstance(part, str) or not 1 <= len(part) <= 500 for part in ancestors
            ):
                truncated = True
                ancestors = []
            node["ancestors"] = ancestors
            limits = {"role": 100, "name": 2000, "label": 2000, "text": 4000, "test_id": 500, "tag": 100}
            if any(len(" ".join(str(item.get(key) or "").split())) > limit for key, limit in limits.items()):
                truncated = True
        text_cost = sum(len(value) for value in node.values() if isinstance(value, str)) + sum(map(len, node.get("ancestors", ())))
        if nodes and total_text_chars + text_cost > max_text_chars:
            truncated = True
            break
        if not nodes and text_cost > max_text_chars:
            remaining = max_text_chars
            for field in ("name", "label", "text", "value"):
                value = node.get(field)
                if not isinstance(value, str):
                    continue
                node[field] = value[:remaining]
                remaining = max(0, remaining - len(node[field]))
            truncated = True
            text_cost = sum(len(value) for value in node.values() if isinstance(value, str)) + sum(map(len, node.get("ancestors", ())))
            if mask_editable and text_cost > max_text_chars:
                break

        key = _target_key(node)
        node["ordinal"] = ordinals[key]
        ordinals[key] += 1
        nodes.append(node)
        total_text_chars += text_cost

    if source_node_count > len(nodes):
        truncated = True

    title = await page.title()
    return {
        "ok": True,
        "page_id": page_id,
        "url": str(getattr(page, "url", "")),
        "title": str(title),
        "generation": generation,
        "nodes": nodes,
        "node_count": len(nodes),
        "source_node_count": source_node_count,
        "text_chars": total_text_chars,
        "truncated": truncated,
        **({"source_origin": snapshot.get("source_origin") if isinstance(snapshot, dict) else None} if mask_editable else {}),
    }


def _trim_json_value(value: Any, max_chars: int) -> Any:
    if max_chars <= 0:
        return "" if isinstance(value, str) else value
    if isinstance(value, str):
        return value[:max_chars]
    if isinstance(value, list):
        return [_trim_json_value(item, max_chars) for item in value]
    if isinstance(value, dict):
        return {str(key): _trim_json_value(item, max_chars) for key, item in value.items()}
    if value is None or isinstance(value, (bool, int, float)):
        return value
    return str(value)[:max_chars]


def bound_records(
    records: list[Any],
    *,
    max_items: int,
    max_text_chars: int,
) -> dict[str, Any]:
    """Bound structured extraction records by count and serialized text size."""

    limit_items = max(1, max_items)
    limit_chars = max(1, max_text_chars)
    items: list[Any] = []
    used_chars = 0
    truncated = False

    for record in records:
        if len(items) >= limit_items:
            truncated = True
            break
        normalized = _trim_json_value(record, limit_chars)
        encoded = json.dumps(normalized, ensure_ascii=False, separators=(",", ":"), default=str)
        if items and used_chars + len(encoded) > limit_chars:
            truncated = True
            break
        if not items and len(encoded) > limit_chars:
            normalized = _trim_json_value(record, max(1, limit_chars // 2))
            encoded = json.dumps(normalized, ensure_ascii=False, separators=(",", ":"), default=str)
            if len(encoded) > limit_chars:
                normalized = {"value": encoded[: max(1, limit_chars - 20)]}
                encoded = json.dumps(normalized, ensure_ascii=False, separators=(",", ":"))
            truncated = True
        items.append(normalized)
        used_chars += len(encoded)

    if len(records) > len(items):
        truncated = True
    return {
        "items": items,
        "count": len(items),
        "total_count": len(records),
        "text_chars": used_chars,
        "truncated": truncated,
    }


def query_nodes(
    nodes: list[dict[str, Any]],
    *,
    role: str | None = None,
    name: str | None = None,
    label: str | None = None,
    text: str | None = None,
    test_id: str | None = None,
    max_results: int = 50,
) -> dict[str, Any]:
    """Filter semantic nodes by exact case-insensitive semantic fields."""

    filters = {
        "role": role,
        "name": name,
        "label": label,
        "text": text,
        "test_id": test_id,
    }
    active = {key: value.casefold() for key, value in filters.items() if value is not None}
    if not active:
        raise ValueError("At least one semantic query field is required.")

    matches: list[dict[str, Any]] = []
    total_matches = 0
    limit = max(1, max_results)
    criteria = tuple(active.items())
    for node in nodes:
        for key, expected in criteria:
            if str(node.get(key) or "").casefold() != expected:
                break
        else:
            total_matches += 1
            if len(matches) < limit:
                matches.append(node)

    return {
        "matches": matches,
        "count": total_matches,
        "returned": len(matches),
        "unique": total_matches == 1,
        "truncated": total_matches > len(matches),
    }
