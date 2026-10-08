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

  /** Caché en memoria con TTL: get() devuelve undefined si venció o no está. */
  function makeCache(ttlMs) {
    const m = new Map();
    return {
      get: function (k) {
        const hit = m.get(k);
        if (hit && Date.now() - hit.t < ttlMs) return hit.v;
        return undefined;
      },
      set: function (k, v) { m.set(k, { t: Date.now(), v: v }); },
      clear: function () { m.clear(); },
      get size() { return m.size; },
    };
  }

  /** Fecha de hoy en ISO "AAAA-MM-DD" (acepta una fecha inyectada para tests). */
  function todayISO(d) { return (d || new Date()).toISOString().slice(0, 10); }
  /** Mes actual en ISO "AAAA-MM". */
  function monthISO(d) { return (d || new Date()).toISOString().slice(0, 7); }

  /** Query string del período global: "?desde=..&hasta=..&<extra>" o "". */
  function periodQuery(per, extra) {
    per = per || {};
    const p = [];
    if (per.desde) p.push("desde=" + per.desde);
    if (per.hasta) p.push("hasta=" + per.hasta);
    if (extra) p.push(extra);
    return p.length ? "?" + p.join("&") : "";
  }

  /** <optgroup>/<option> del desplegable de cuenta de resultado de una factura.
   *  tipo "VENTA" -> ingresos; compra -> gastos + activo + pasivo. Solo imputables. */
  function cuentaOptionsHTML(cuentas, sel, tipo) {
    const grupos = tipo === "VENTA" ? ["INGRESO"] : ["GASTO", "ACTIVO", "PASIVO"];
    const nom = {
      INGRESO: "Ingresos", GASTO: "Gastos",
      ACTIVO: "Activo (bienes / anticipos)", PASIVO: "Pasivo (documentos a pagar)",
    };
    const esc = escapeHTML;
    return grupos.map(function (nat) {
      const cs = (cuentas || []).filter(c => c.naturaleza === nat && c.imputable);
      if (!cs.length) return "";
      return '<optgroup label="' + nom[nat] + '">' + cs.map(c =>
        '<option value="' + esc(c.codigo) + '"' + (c.codigo === sel ? " selected" : "") + ">" +
        esc(c.codigo) + " · " + esc(c.nombre) + "</option>").join("") + "</optgroup>";
    }).join("");
  }

  /** "6000 · Mercaderías" a partir del código; el código pelado si no está; "—" si es vacío. */
  function cuentaLabel(cuentas, cod) {
    const c = (cuentas || []).find(x => x.codigo === cod);
    return c ? c.codigo + " · " + c.nombre : (cod || "—");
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

  /** Formato contable: 0 -> "–" (gris), negativo -> "(1.234)" en rojo, con `dec` decimales. */
  function formatAccounting(x, dec) {
    const n = Number(x || 0);
    if (Math.abs(n) < 0.005) return '<span class="z">–</span>';
    if (n < 0) return '<span class="neg">(' + formatNumber(-n, dec) + ")</span>";
    return formatNumber(n, dec);
  }

  /** Texto -> HTML seguro (para interpolar datos en plantillas `...${}...`). */
  function escapeHTML(s) {
    return String(s == null ? "" : s).replace(/&/g, "&amp;").replace(/</g, "&lt;")
      .replace(/>/g, "&gt;").replace(/"/g, "&quot;").replace(/'/g, "&#39;");
  }

  /** <table> a partir de columnas y filas. cols: [{t:"Título", k:"campo", num?, f?:(fila)=>html}].
   *  Las columnas `k` son datos y se escapan; las `f` devuelven HTML armado por quien llama. */
  function tableHTML(cols, rows) {
    const th = cols.map(c => '<th class="' + (c.num ? "num" : "") + '">' + c.t + "</th>").join("");
    const tr = (rows || []).map(r => "<tr>" + cols.map(c =>
      '<td class="' + (c.num ? "num" : "") + '">' + (c.f ? c.f(r) : escapeHTML(r[c.k])) + "</td>"
    ).join("") + "</tr>").join("");
    return "<table><thead><tr>" + th + "</tr></thead><tbody>" + tr + "</tbody></table>";
  }

  /** Fila de una cuenta en un reporte: código, nombre e importe contable; clickeable
   *  (drill-down al mayor) salvo que se le pase `cls` (subtotal/total, ya remarcada). */
  function filaCtaHTML(cod, nombre, importe, cls, dec) {
    return '<tr class="' + (cls || "") + " " + (cls ? "" : "click") + '" ' +
      (cls ? "" : 'data-c="' + (cod || "") + '"') + ">" +
      "<td>" + (cod || "") + "</td><td>" + nombre + '</td><td class="num">' +
      formatAccounting(importe, dec) + "</td></tr>";
  }

  /** Barras horizontales simples (tabla) para una serie [{label, valor}]. Sin datos -> aviso. */
  function barChartHTML(rows, labelKey, valKey, dec, simbolo) {
    if (!rows || !rows.length) return '<p class="muted">Sin datos en el período.</p>';
    const max = Math.max.apply(null, rows.map(r => r[valKey])) || 1;
    return '<table class="bars"><tbody>' + rows.map(r =>
      '<tr><td style="width:34%;color:var(--muted)">' + r[labelKey] + "</td>" +
      '<td style="width:44%"><div class="bar" style="width:' + Math.max(3, 100 * r[valKey] / max) + '%"></div></td>' +
      '<td class="num" style="width:22%;font-weight:650">' + formatMoney(r[valKey], dec, simbolo) + "</td></tr>"
    ).join("") + "</tbody></table>";
  }

  /** Saludo según la hora (acepta una fecha inyectada para tests). */
  function saludo(fecha) {
    const h = (fecha || new Date()).getHours();
    return h < 12 ? "Buenos días" : h < 19 ? "Buenas tardes" : "Buenas noches";
  }

  return {
    buildHeaders,
    normalizeIvaTasa,
    isEmpresaUnavailable,
    humanizeError,
    formatNumber,
    formatMoney,
    toCSV,
    makeCache,
    todayISO,
    monthISO,
    periodQuery,
    cuentaOptionsHTML,
    cuentaLabel,
    formatAccounting,
    tableHTML,
    escapeHTML,
    filaCtaHTML,
    barChartHTML,
    saludo,
  };
});
