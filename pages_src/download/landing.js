(async () => {
  const stamp = document.getElementById("stamp");
  try {
    const address = location.hostname.endsWith("pages.dev")
      ? "https://crt2050618.github.io/Carol-Rail-Trans/data/preview.json" : "../data/preview.json";
    const res = await fetch(address, {cache: "no-store"});
    if (!res.ok) throw Error();
    const data = await res.json();
    if (data.flight !== "CA1519" || data.days.length !== 7) throw Error();
    for (const [day, code] of data.days) {
      const tile = document.createElement("div");
      tile.textContent = day.slice(8) + "日";
      const b = document.createElement("b");
      b.textContent = code || "—";
      tile.append(b);
      document.getElementById("days").append(tile);
    }
    stamp.textContent = "截至 " + data.days[6][0] + " · 北京时间";
  } catch {
    stamp.textContent = "打开网页版查看最新记录";
  }
})();