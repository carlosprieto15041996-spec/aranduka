/* Funciones puras del front de Aranduka.
 *
 * Sin DOM, sin fetch, sin estado global: entra un valor, sale un valor. Así se
 * pueden probar con `node --test web/` sin navegador (ver aranduka.test.js).
 *
 * En el navegador se carga con <script src="aranduka.js"> y queda en
 * window.Aranduka. En Node se importa con require().
 */
(function (root, factory) {
  const api = factory();
  if (typeof module === "object" && module.exports) module.exports = api;
  else root.Aranduka = api;
})(typeof self !== "undefined" ? self : this, function () {
  "use strict";

  /** Cabeceras de una petición: agrega Authorization y X-Empresa si hay. */
  function buildHeaders(base, ctx) {
    ctx = ctx || {};
    const h = Object.assign({}, base || {});
    if (ctx.token) h.Authorization = "Bearer " + ctx.token;
    if (ctx.empresa) h["X-Empresa"] = ctx.empresa;
    return h;
  }

  /** Normaliza la tasa de IVA a "0" | "0.05" | "0.10".
   *  Acepta 0, 0.05, 5, 0.1, 10, "10%", "5", null…  */
  function normalizeIvaTasa(iva) {
    if (iva == null || iva === "") return "0.10";
    const t = typeof iva === "string" ? parseFloat(iva.replace("%", "")) : +iva;
    if (!isFinite(t)) return "0.10";
    if (t === 0.05 || t === 5) return "0.05";
    if (t === 0) return "0";
    return "0.10";
  }

  /** ¿El texto de un error 400/409 dice que la empresa elegida ya no está?
   *  Se usa para que el front limpie la selección y muestre el selector. */
  function isEmpresaUnavailable(text) {
    const s = String(text || "");
    return /empresa/i.test(s) && /(disponible|eleg[ií]|operar)/i.test(s);
  }

  /** "400 {\"detail\":\"Ya existe...\"}" -> "Ya existe...".
   *  Saca el código de estado y desanida {detail}. Si no puede, devuelve el texto tal cual. */
  function humanizeError(err) {
    let msg = err && err.message != null ? String(err.message) : String(err == null ? "" : err);
    const m = msg.match(/^\s*(\d{3})\s+([\s\S]+)$/);
    if (m) msg = m[2];
    const t = msg.trim();
    if (t.startsWith("{") || t.startsWith("[")) {
      try {
        const o = JSON.parse(t);
        const d = o && (o.detail !== undefined ? o.detail : o.message);
        if (typeof d === "string") return d;
        if (Array.isArray(d) && d.length && d[0] && d[0].msg) return d.map(x => x.msg).join("; ");
      } catch (_) { /* no era JSON: se devuelve el texto */ }
    }
    return msg.trim();
  }

  /** Número con separador de miles es-PY y `dec` decimales. `x` no numérico -> "". */
  function formatNumber(x, dec) {
    if (x == null || x === "" || isNaN(Number(x))) return "";
    const d = dec == null ? 0 : +dec;
    return Number(x).toLocaleString("es-PY", { minimumFractionDigits: d, maximumFractionDigits: d });
  }

  /** Como formatNumber pero con símbolo de moneda adelante. */
  function formatMoney(x, dec, simbolo) {
    const s = formatNumber(x, dec);
    if (s === "") return "";
    return (simbolo ? simbolo + " " : "") + s;
  }

  /** Filas -> texto CSV (separador ";", CRLF, comillas escapadas, BOM).
   *  cols: [{t:"Título", k:"campo"} | {t, raw:(fila)=>valor}] */
  function toCSV(cols, rows) {
    const esc = v => '"' + String(v == null ? "" : v).replace(/"/g, '""') + '"';
    const val = (c, r) => (c.raw ? c.raw(r) : (r[c.k] != null ? r[c.k] : ""));
    const lines = [cols.map(c => esc(c.t)).join(";")];
    (rows || []).forEach(r => lines.push(cols.map(c => esc(val(c, r))).join(";")));
    return "﻿" + lines.join("\r\n");
  }

  return {
    buildHeaders,
    normalizeIvaTasa,
    isEmpresaUnavailable,
    humanizeError,
    formatNumber,
    formatMoney,
    toCSV,
  };
});
