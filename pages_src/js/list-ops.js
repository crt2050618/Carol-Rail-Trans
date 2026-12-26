// This same reducer runs in the browser and in the account Worker.
globalThis.AeroLists = (() => {
  const flight = x => typeof x === "string" && /^[A-Z0-9]{2,12}$/.test(x);
  function favorite(value) {
    if (!flight(value?.fn)) throw Error("Invalid flight");
    const clean = {fn:value.fn};
    for (const key of ["origin", "destination", "iata", "icao"]) {
      if (typeof value[key] === "string" && /^[A-Z0-9]{2,4}$/.test(value[key])) clean[key] = value[key];
    }
    return clean;
  }
  function apply(data, op) {
    let {favorites, history} = data;
    if (op.kind === "import") {
      if (!Array.isArray(op.favorites) || op.favorites.length > 30 ||
          !Array.isArray(op.history) || op.history.length > 25 || !op.history.every(flight)) throw Error();
      favorites = favorites.slice();
      for (const item of op.favorites.map(favorite)) {
        if (!favorites.some(x => x.fn === item.fn)) favorites.push(item);
      }
      history = [...new Set([...history, ...op.history])];
    } else if (op.kind === "forget") {
      if (!Array.isArray(op.items) || op.items.length > 25 || !op.items.every(flight)) throw Error();
      history = history.filter(x => !op.items.includes(x));
    } else if (op.kind === "search" && flight(op.fn)) {
      history = [op.fn, ...history.filter(x => x !== op.fn)];
    } else if (op.kind === "add" || op.kind === "remove") {
      const item = favorite(op.item);
      favorites = favorites.filter(x => x.fn !== item.fn);
      if (op.kind === "add") favorites.unshift(item);
    } else throw Error("Invalid operation");
    return {favorites:favorites.slice(0,30), history:history.slice(0,25)};
  }
  return {apply, empty: () => ({favorites:[], history:[]})};
})();
