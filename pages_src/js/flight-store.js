// Public observations only. One immutable block per verified day. Keep repeated
// strings once per block and decode full objects only for the selected rows.
window.AeroFlightStore = class AeroFlightStore {
  static pack(part, day, sha256 = "") {
    const ids = new Map([["", 0]]), strings = [""];
    function id(value) {
      let i = ids.get(value);
      if (i === undefined) {
        i = strings.length;
        ids.set(value, i);
        strings.push(value);
      }
      return i;
    }
    const values = new Uint32Array(part.records.length * 7);
    for (let i = 0, j = 0; i < part.records.length; i++) {
      const t = part.records[i];
      values[j++] = id(t[0]);
      values[j++] = id(t[2]);
      values[j++] = id(t[3]);
      values[j++] = id(t[4]);
      values[j++] = id(t[5]);
      values[j++] = id(t[6]);
      values[j++] = id(part.leg_sources?.[i] || "") * 2 + t[7];
    }
    // One low bit in the last column holds the widebody flag.
    return {day, sha256, strings, values:strings.length <= 32768 ? new Uint16Array(values) : values};
  }
  static from(data) {
    if (data.records instanceof AeroFlightStore) return data.records;
    // Legacy single-file cache or a browser without Web Crypto.
    const parts = [];
    for (let start = 0, end; start < data.records.length; start = end) {
      const day = data.records[start][1], leg_sources = {};
      for (end = start; end < data.records.length && data.records[end][1] === day; end++) {
        if (data.leg_sources?.[end]) leg_sources[end-start] = data.leg_sources[end];
      }
      parts.push(this.pack({records:data.records.slice(start, end), leg_sources}, day));
    }
    return new AeroFlightStore(parts);
  }
  constructor(parts = []) {
    this.parts = parts;
    this.length = parts.reduce((n, p) => n + p.values.length / 7, 0);
  }
  forEach(visit, reverse = false) {
    for (const part of reverse ? this.parts.slice().reverse() : this.parts) {
      const {strings:s, values:v} = part;
      for (let i = reverse ? v.length-7 : 0; i >= 0 && i < v.length; i += reverse ? -7 : 7) {
        visit(s[v[i]], s[v[i+1]], s[v[i+2]], s[v[i+3]], s[v[i+4]], s[v[i+5]], v[i+6] & 1);
      }
    }
  }
  select(matches, start = "", end = "9999-12-31") {
    const rows = [];
    for (const {day, strings:s, values:v} of this.parts) {
      if (day < start || day > end) continue;
      for (let i = 0; i < v.length; i += 7) {
        const fn = s[v[i]], origin = s[v[i+1]], destination = s[v[i+2]], registration = s[v[i+4]];
        if (matches(fn, origin, destination, registration)) {
          rows.push({
            flight_no:fn, flight_date:day, origin, destination, actual_aircraft:s[v[i+3]],
            registration, airline_iata:s[v[i+5]], is_widebody:Boolean(v[i+6] & 1),
            source:s[v[i+6] >>> 1] || undefined
          });
        }
      }
    }
    return rows;
  }
};
