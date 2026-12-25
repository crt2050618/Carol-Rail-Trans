import assert from "node:assert/strict";
import {readFileSync} from "node:fs";
import test from "node:test";
import vm from "node:vm";

const script = readFileSync(new URL("../frontend/js/library.js", import.meta.url), "utf8");
const key = "aeropattern.flightFavorites.v1";

// Minimal DOM for the shared query history, favorite button and expandable list.
function page(storage = new Map()) {
  const element = () => ({
    children: [], dataset: {},
    append(...items) { this.children.push(...items); },
    replaceChildren(...items) { this.children = items; },
    setAttribute(k, v) { this[k] = v; },
    getAttribute(k) { return this[k]; },
    querySelector() { return this.children[1]; },
  });
  const nodes = {};
  let current;
  const document = {
    currentScript: {src: "https://example.org/js/library.js"},
    createElement: element,
    getElementById: id => nodes[id] ??= element(),
    querySelector: () => current,
  };
  const window = {addEventListener(type, fn) { this[type] = fn; }};
  const localStorage = {getItem: k => storage.get(k), setItem: (k, v) => storage.set(k, v)};
  vm.runInNewContext(script, {window, URL, document, localStorage});
  const lib = window.AeroLibrary;
  const messages = [], visits = [];
  lib.init((fn, leg) => visits.push([fn, leg?.origin, leg?.destination]), null, m => messages.push(m));
  const show = fn => current = lib.favoriteButton({fn, origin:"INC", destination:"TFU"});
  return {show, nodes, messages, visits, lib, window};
}

test("31st favorite evicts the oldest, preserves saved leg and stays independent of history", () => {
  const storage = new Map();
  const {show, messages, lib} = page(storage);
  for (let i = 1; i <= 30; i++) show("CA" + (1000 + i)).onclick();
  lib.remember("CA1001");
  show("3U6352").onclick();
  const stored = JSON.parse(storage.get(key));
  assert.equal(stored.length, 30);
  assert.equal(stored.at(-1).fn, "CA1002");
  assert.match(messages.at(-1), /CA1001/);
  assert.equal(lib.latest(), "CA1001");
  const next = page(storage);
  const button = next.show("3u6352");
  assert.equal(button["aria-pressed"], "true");
  next.nodes.flightFavorites.open = true;
  next.nodes.flightFavorites.ontoggle();
  const [open, remove] = next.nodes.favoriteList.children[0].children;
  open.onclick();
  assert.deepEqual(next.visits, [["3U6352", "INC", "TFU"]]);
  remove.onclick();
  assert.equal(next.nodes.favoriteCount.textContent, "29 / 30");
  assert.equal(button["aria-pressed"], "false");
});

test("storage changes refresh the current button and tolerate corrupt or duplicate entries", () => {
  const storage = new Map([[key, "bad json"]]);
  const {nodes, show, window} = page(storage);
  const button = show("AIC6ZQ");
  assert.equal(nodes.favoriteCount.textContent, "0 / 30");
  storage.set(key, JSON.stringify([null, {fn:"AIC6ZQ"}, {fn:"AIC6ZQ"}]));
  window.storage({key});
  assert.equal(nodes.favoriteCount.textContent, "1 / 30");
  assert.equal(button["aria-pressed"], "true");
  button.onclick();
  assert.equal(storage.get(key), "[]");
});
