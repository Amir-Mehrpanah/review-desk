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

// Ctrl+Enter (Cmd+Enter on a Mac) in a chat or comment box: send, as its submit button does
// (the form's submit handler checks the text; a form marked busy is sending already).
// Plain Enter keeps inserting a newline. Use as the box's onkeydown.
export function sendOnCtrlEnter(ev) {
  if (ev.key !== 'Enter' || !(ev.ctrlKey || ev.metaKey) || ev.isComposing) return;
  ev.preventDefault();
  const form = ev.target.form;
  if (form && !form.dataset.busy) form.requestSubmit();
}
