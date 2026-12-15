// Bun test preload — exposes a jsdom window as globals (document, window, etc.)
// so DOM-touching modules can be tested without a browser.
//
// jsdom, not happy-dom: DOMPurify misbehaves under happy-dom (a `javascript:` href
// and a <script> tag survived), so the sanitizer tests failed while the sanitizer
// itself worked in real Chromium.
import { JSDOM } from 'jsdom';

const { window } = new JSDOM('<!doctype html><body></body>', {
  url: 'http://localhost/',
  pretendToBeVisual: true, // provides requestAnimationFrame
});

const expose = (name, value) =>
  Object.defineProperty(globalThis, name, { value, configurable: true, writable: true });

// Fill in only what Bun lacks, so its own fetch, timers, URL, etc. stay in place.
for (const name of Object.getOwnPropertyNames(window)) {
  if (!(name in globalThis)) expose(name, window[name]);
}

// Bun has its own versions of these, but jsdom's dispatchEvent rejects them.
for (const name of ['Event', 'CustomEvent', 'EventTarget']) {
  expose(name, window[name]);
}

// jsdom has no CSS global. Enough of CSS.escape for the selectors we build; not the
// full spec (leading digits and NUL are not special-cased).
globalThis.CSS ??= {
  escape: (value) => String(value).replace(/[^\w\u0080-\uffff-]/g, (c) => `\\${c}`),
};
