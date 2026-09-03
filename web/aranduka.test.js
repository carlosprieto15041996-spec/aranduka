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
