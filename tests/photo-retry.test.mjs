import test from "node:test";
import assert from "node:assert/strict";
import vm from "node:vm";
import {readFileSync} from "node:fs";

const code = readFileSync(new URL("../frontend/js/library.js", import.meta.url), "utf8");
function element(tag) {
  return {tag, isConnected:true, dataset:{}, children:[],
    setAttribute(k,v) { this[k] = v; },
    append(...items) { this.children.push(...items); },
    replaceChildren(...items) { this.children = items; }};
}
function app(fetch) {
  const document = {currentScript:{src:"https://example.org/js/library.js"}, createElement:element};
  const context = {document, window:{}, fetch, AbortSignal, URL, URLSearchParams};
  vm.runInNewContext(code, context);
  return async (reg, model = "") => {
    const box = element("aside");
    await context.window.AeroLibrary.mountPhoto(box, reg, "", "registration", model);
    await new Promise(resolve => setImmediate(resolve));
    return box.children[0];
  };
}

test("a verified landing stays next to the right photo and never follows another leg", () => {
  const document = {currentScript:{src:"https://example.org/js/library.js"}, createElement:element};
  const context = {document, window:{}, URL, IntersectionObserver: class { observe() {} disconnect() {} }};
  vm.runInNewContext(code, context);
  const lib = context.window.AeroLibrary;
  const frame = element("aside"), day = "2026-12-24";
  const row = {flight_date:day, origin:"URC", destination:"AKU", registration:"B-229H", actual_aircraft:"B38M"};
  const clocks = [day, "URC", "AKU", "23:48", "00:53(+1)"];
  const render = (r, times) => {
    lib.renderToday(frame, [r], "URC","AKU","",day,times);
    return frame.children[0].children.map(item => item.textContent).join(" ");
  };
  for (const r of [row, {...row,registration:""}]) {
    assert.match(render(r, clocks), /实际起飞 23:48 · 到达 00:53\(\+1\)/);
    assert.doesNotMatch(render(r, [day,"AKU","URC","07:10","09:20"]), /实际起飞/);
    assert.doesNotMatch(render(r, ["2026-12-23",...clocks.slice(1)]), /实际起飞/);
  }
  assert.match(render(row, clocks), /B-229H/);
  assert.equal(frame.children[1].dataset.reg, "B-229H");
  assert.match(render({...row,actual_aircraft:"UNKNOWN",registration:""},clocks), /已落地 · 机型待核/);
});

test("the flight link carries the selected day's model into an early registration lookup", () => {
  const document = {
    currentScript: {src: "https://example.org/js/library.js"}, createElement: element,
    getElementById: element, querySelector: () => null,
  };
  const context = {document, window: {addEventListener() {}}, URL,
    IntersectionObserver: class { observe() {} disconnect() {} }};
  vm.runInNewContext(code, context);
  const lib = context.window.AeroLibrary;
  const calls = [];
  lib.init(() => {}, (reg, type) => calls.push([reg, type]), () => {});
  const frame = element("aside");
  const rows = [
    {flight_date: "2026-12-29", actual_aircraft: "B190", registration: "N124GP"},
    {flight_date: "2026-12-30", actual_aircraft: "C208", registration: "N495SA"},
  ];
  for (const row of rows) {
    lib.renderToday(frame, rows, "", "", "", row.flight_date);
    frame.children[0].children.find(item => item.className === "today-reg mono").onclick();
  }
  assert.deepEqual(calls, [["N124GP", "B190"], ["N495SA", "C208"]]);
});

test("manual retry only repeats the unavailable source and validates the registration", async () => {
  let attempts = 0, requests = 0;
  const mount = app(async url => {
    requests++;
    if (!url.startsWith("/api/aircraft/")) return Response.json({});
    if (!attempts++) return Response.json({upstream:504}, {status:502});
    return Response.json({photos:[{link:"https://www.planespotters.net/photo/1/b-321e-airbus",
      photographer:"Test", thumbnail:{src:"https://t.plnspttrs.net/a.jpg"}}]});
  });
  const photo = await mount("B-321E");
  const [link, retry] = photo.children;
  assert.equal(link.href, "https://www.jetphotos.com/registration/B-321E");
  assert.equal(retry.type, "button");
  await retry.onclick();
  assert.equal(photo.children[0].children[0].alt, "B-321E 注册号照片");
  assert.equal(attempts, 2);
  assert.equal(requests, 4);
});

test("limited sources are not retried and the dated D2-TFE reference is an external link", async () => {
  let requests = 0;
  const mount = app(async () => {
    requests++;
    return Response.json({upstream:429}, {status:429});
  });
  for (let i = 0; i < 2; i++) {
    const {children} = await mount("D2-TFE");
    assert.equal(children.length, 1);
    assert.equal(children[0].href, "https://www.jetphotos.com/photo/12023247");
    assert.match(children[0].title, /Rohan Paliwal/);
  }
  assert.equal(requests, 3);
});

test("no endless reload or substitute aircraft on a failing network", async () => {
  const mount = app(async () => { throw new Error("offline"); });
  const photo = await mount("N241BA");
  await photo.children[1].onclick();
  await new Promise(resolve => setImmediate(resolve));
  assert.equal(photo.children.length, 1);
  assert.equal(photo.children[0].href, "https://www.jetphotos.com/registration/N241BA");
});

test("a reused registration needs a matching type across all three photo services", async () => {
  const mount = app(async url => {
    if (url.startsWith("/api/")) return Response.json({photos:[{
      link:"https://www.planespotters.net/photo/1/n495sa-boeing-737-45d-f",
      thumbnail:{src:"https://t.plnspttrs.net/older.jpg"}}]});
    if (url.includes("adsbdb.com")) return Response.json({response:{aircraft:{
      registration:"N495SA", icao_type:"B734", url_photo:"https://image.airport-data.com/aircraft/991.jpg"}}});
    return Response.json({});
  });
  for (const code of ["C208", ""]) {
    const link = (await mount("N495SA", code)).children[0];
    assert.equal(link.href, "https://www.jetphotos.com/aircraft/manufacturer/Cessna/serial/208B5942");
    assert.match(link.title, /208B5942/);
  }
});

test("keep looking for the correct commuter even if a different type is listed first", async () => {
  const photo = slug => ({link:"https://www.planespotters.net/photo/1/n495sa-" + slug,
    photographer:"Spotter", thumbnail:{src:"https://t.plnspttrs.net/" + slug + ".jpg"}});
  const mount = app(async () => Response.json({
    photos:[photo("operator-only"), photo("boeing-737"), photo("cessna-208b-grand-caravan-ex")]}));
  const image = (await mount("N495SA", "C208")).children[0].children[0];
  assert.match(image.src, /cessna-208b-grand-caravan-ex/);
  assert.equal(image.alt, "N495SA 注册号照片");
});

test("use an exact external photo only for its verified aircraft family", async () => {
  const mount = app(async () => Response.json({}));
  const exact = (await mount("N124GP", "B190")).children[0];
  assert.equal(exact.href, "https://www.jetphotos.com/photo/9742623");
  assert.match(exact.title, /JC/);
  const fallback = (await mount("N124GP", "C208")).children[0];
  assert.equal(fallback.href, "https://www.jetphotos.com/registration/N124GP");
});
