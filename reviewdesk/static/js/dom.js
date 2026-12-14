// h(tag, attrs, ...children): a DOM element. attrs: class, on<event> handlers,
// dataset, true for a bare attribute; false or null leaves the attribute out.
export function h(tag, attrs, ...children) {
  const el = document.createElement(tag);
  for (const [key, value] of Object.entries(attrs || {})) {
    if (value === false || value == null) continue;
    if (key === 'class') el.className = value;
    else if (key.startsWith('on')) el.addEventListener(key.slice(2), value);
    else if (key === 'dataset') Object.assign(el.dataset, value);
    else if (value === true) el.setAttribute(key, '');
    else el.setAttribute(key, value);
  }
  for (const child of children.flat()) {
    if (child == null || child === false) continue;
    el.append(child.nodeType ? child : document.createTextNode(String(child)));
  }
  return el;
}

// Writes that skip an unchanged value, so a repeated draw touches the DOM (and the screen reader) not at all.
export function setText(el, text) { if (el.textContent !== text) el.textContent = text; }
export function setHidden(el, hidden) { if (el.hidden !== hidden) el.hidden = hidden; }
export function setAttr(el, name, value) { if (el.getAttribute(name) !== value) el.setAttribute(name, value); }
