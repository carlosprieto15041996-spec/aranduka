// Pruebas de las funciones puras del front.  Correr:  node --test web/
const test = require("node:test");
const assert = require("node:assert/strict");
const A = require("./aranduka.js");

test("buildHeaders agrega token y empresa solo si existen", () => {
  assert.deepEqual(A.buildHeaders(null, {}), {});
  assert.deepEqual(A.buildHeaders({ "Content-Type": "application/json" }, { token: "abc" }), {
    "Content-Type": "application/json",
    Authorization: "Bearer abc",
  });
  assert.deepEqual(A.buildHeaders(null, { token: "t", empresa: "acme" }), {
    Authorization: "Bearer t",
    "X-Empresa": "acme",
  });
  // no muta la base
  const base = {};
  A.buildHeaders(base, { token: "t" });
  assert.deepEqual(base, {});
});

test("normalizeIvaTasa cubre las formas que manda el OCR y el usuario", () => {
  assert.equal(A.normalizeIvaTasa(0.1), "0.10");
  assert.equal(A.normalizeIvaTasa(10), "0.10");
  assert.equal(A.normalizeIvaTasa("10%"), "0.10");
  assert.equal(A.normalizeIvaTasa(0.05), "0.05");
  assert.equal(A.normalizeIvaTasa(5), "0.05");
  assert.equal(A.normalizeIvaTasa("5"), "0.05");
  assert.equal(A.normalizeIvaTasa(0), "0");
  assert.equal(A.normalizeIvaTasa("0"), "0");
  assert.equal(A.normalizeIvaTasa(null), "0.10");
  assert.equal(A.normalizeIvaTasa("basura"), "0.10");
});

test("isEmpresaUnavailable reconoce los avisos del backend", () => {
  assert.ok(A.isEmpresaUnavailable("Elegí una empresa para operar."));
  assert.ok(A.isEmpresaUnavailable("La empresa seleccionada ya no está disponible."));
  assert.ok(!A.isEmpresaUnavailable("Ya existe una factura N° 001 para ACME."));
  assert.ok(!A.isEmpresaUnavailable(""));
});

test("humanizeError saca el status y desanida {detail}", () => {
  assert.equal(
    A.humanizeError(new Error('400 {"detail":"Ya existe una factura N° 001-001-0005477 para ACME."}')),
    "Ya existe una factura N° 001-001-0005477 para ACME."
  );
  assert.equal(A.humanizeError(new Error("429 Demasiados intentos fallidos.")), "Demasiados intentos fallidos.");
  assert.equal(A.humanizeError("Sesión expirada"), "Sesión expirada");
  assert.equal(
    A.humanizeError(new Error('422 {"detail":[{"msg":"field required"},{"msg":"value is not a valid integer"}]}')),
    "field required; value is not a valid integer"
  );
});

test("formatNumber / formatMoney", () => {
  assert.equal(A.formatNumber(1234567, 0), "1.234.567");
  assert.equal(A.formatNumber(1234.5, 2), "1.234,50");
  assert.equal(A.formatNumber(null, 0), "");
  assert.equal(A.formatNumber("x", 0), "");
  assert.equal(A.formatMoney(1000, 0, "Gs"), "Gs 1.000");
  assert.equal(A.formatMoney(1000, 0, ""), "1.000");
});

test("toCSV arma filas con comillas escapadas y BOM", () => {
  const cols = [{ t: "N°", k: "num" }, { t: "Detalle", raw: r => r.d.toUpperCase() }];
  const csv = A.toCSV(cols, [{ num: 1, d: 'a "b"' }]);
  assert.equal(csv, '﻿"N°";"Detalle"\r\n"1";"A ""B"""');
  assert.equal(A.toCSV(cols, []), '﻿"N°";"Detalle"');
});

test("makeCache respeta el TTL", () => {
  const c = A.makeCache(50);
  assert.equal(c.get("x"), undefined);
  c.set("x", { v: 1 });
  assert.deepEqual(c.get("x"), { v: 1 });
  assert.equal(c.size, 1);
  c.clear();
  assert.equal(c.get("x"), undefined);
  // un valor null se cachea y se devuelve como null (no undefined)
  c.set("y", null);
  assert.equal(c.get("y"), null);
});

test("periodQuery", () => {
  assert.equal(A.periodQuery({ desde: "2026-01-01", hasta: "2026-03-31" }), "?desde=2026-01-01&hasta=2026-03-31");
  assert.equal(A.periodQuery({ hasta: "2026-03-31" }, "cuenta=6000"), "?hasta=2026-03-31&cuenta=6000");
  assert.equal(A.periodQuery({}), "");
  assert.equal(A.periodQuery(null), "");
});

test("todayISO / monthISO con fecha inyectada", () => {
  const d = new Date("2026-09-03T14:30:00Z");
  assert.equal(A.todayISO(d), "2026-09-03");
  assert.equal(A.monthISO(d), "2026-09");
});

test("cuentaOptionsHTML agrupa por naturaleza y marca la seleccionada", () => {
  const cuentas = [
    { codigo: "7000", nombre: "Ventas", naturaleza: "INGRESO", imputable: 1 },
    { codigo: "7050", nombre: "Servicios", naturaleza: "INGRESO", imputable: 1 },
    { codigo: "6000", nombre: "Mercaderías", naturaleza: "GASTO", imputable: 1 },
    { codigo: "1", nombre: "Título", naturaleza: "GASTO", imputable: 0 },
  ];
  const venta = A.cuentaOptionsHTML(cuentas, "7050", "VENTA");
  assert.ok(venta.includes('<optgroup label="Ingresos">'));
  assert.ok(venta.includes('<option value="7050" selected>7050 · Servicios</option>'));
  assert.ok(!venta.includes("Mercaderías"));            // gasto no va en venta
  const compra = A.cuentaOptionsHTML(cuentas, null, "COMPRA");
  assert.ok(compra.includes("6000 · Mercaderías"));
  assert.ok(!compra.includes("Título"));                // no imputable, fuera
});

test("cuentaLabel", () => {
  const cuentas = [{ codigo: "6000", nombre: "Mercaderías" }];
  assert.equal(A.cuentaLabel(cuentas, "6000"), "6000 · Mercaderías");
  assert.equal(A.cuentaLabel(cuentas, "9999"), "9999");
  assert.equal(A.cuentaLabel(cuentas, ""), "—");
});

test("formatAccounting: cero gris, negativo entre paréntesis en rojo", () => {
  assert.equal(A.formatAccounting(0, 0), '<span class="z">–</span>');
  assert.equal(A.formatAccounting(0.001, 0), '<span class="z">–</span>');   // redondeo a cero
  assert.equal(A.formatAccounting(1234567, 0), "1.234.567");
  assert.equal(A.formatAccounting(-1234, 0), '<span class="neg">(1.234)</span>');
  assert.equal(A.formatAccounting(-1234.5, 2), '<span class="neg">(1.234,50)</span>');
  assert.equal(A.formatAccounting(null, 0), '<span class="z">–</span>');
});

test("tableHTML arma thead/tbody con columnas numéricas y render propio", () => {
  const cols = [{ t: "Código", k: "cod" }, { t: "Debe", k: "debe", num: true },
                { t: "Doble", num: true, f: r => r.debe * 2 }];
  const html = A.tableHTML(cols, [{ cod: "1000", debe: 500 }]);
  assert.ok(html.startsWith("<table><thead><tr>"));
  assert.ok(html.includes('<th class="">Código</th><th class="num">Debe</th><th class="num">Doble</th>'));
  assert.ok(html.includes('<td class="">1000</td><td class="num">500</td><td class="num">1000</td>'));
  assert.equal(A.tableHTML(cols, []), '<table><thead><tr><th class="">Código</th><th class="num">Debe</th>' +
    '<th class="num">Doble</th></tr></thead><tbody></tbody></table>');
});

test("filaCtaHTML: clickeable (drill-down) salvo que traiga clase (subtotal/total)", () => {
  const fila = A.filaCtaHTML("6000", "Mercaderías", -1500, null, 0);
  assert.ok(fila.includes('class=" click"'));
  assert.ok(fila.includes('data-c="6000"'));
  assert.ok(fila.includes('<span class="neg">(1.500)</span>'));
  const total = A.filaCtaHTML(null, "TOTAL", 3000, "total", 0);
  assert.ok(total.includes('class="total "'));
  assert.ok(!total.includes("data-c="));
});

test("barChartHTML: barras proporcionales al máximo, aviso si no hay datos", () => {
  assert.equal(A.barChartHTML([], "n", "v"), '<p class="muted">Sin datos en el período.</p>');
  const html = A.barChartHTML([{ n: "Enero", v: 100 }, { n: "Febrero", v: 50 }], "n", "v", 0, "Gs");
  assert.ok(html.includes("Enero") && html.includes("Febrero"));
  assert.ok(html.includes("width:100%"));   // la barra más alta llega al 100%
  assert.ok(html.includes("width:50%"));
  assert.ok(html.includes("Gs 100") && html.includes("Gs 50"));
});

test("saludo según la hora, con fecha inyectada", () => {
  assert.equal(A.saludo(new Date("2026-09-03T09:00:00")), "Buenos días");
  assert.equal(A.saludo(new Date("2026-09-03T15:00:00")), "Buenas tardes");
  assert.equal(A.saludo(new Date("2026-09-03T21:00:00")), "Buenas noches");
});

test("tableHTML escapa los datos de las columnas k (XSS almacenado)", () => {
  const html = A.tableHTML([{ t: "Nombre", k: "nombre" }],
    [{ nombre: '<img src=x onerror="alert(1)">' }]);
  assert.ok(!html.includes("<img"));
  assert.ok(html.includes("&lt;img src=x onerror=&quot;alert(1)&quot;&gt;"));
  assert.equal(A.escapeHTML(null), "");
  assert.equal(A.escapeHTML("A & B 'x'"), "A &amp; B &#39;x&#39;");
});
