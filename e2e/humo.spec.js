// Humo end-to-end: primer ingreso -> crear cliente -> cargar una factura de
// compra a mano -> verificar que quedó registrada.  Cubre los flujos donde
// aparecieron bugs esta semana (login/setup, selección de empresa, registrar
// factura en una transacción).
const { test, expect } = require("@playwright/test");

test("primer ingreso, alta de cliente y carga de factura", async ({ page }) => {
  const errores = [];
  page.on("pageerror", e => errores.push(String(e)));
  page.on("console", m => { if (m.type() === "error") errores.push(m.text()); });

  // 1) primer ingreso: crear el administrador
  await page.goto("/ui/");
  await expect(page.getByRole("heading", { name: "Crear administrador" })).toBeVisible();
  await page.fill("#su-nombre", "Tita Contadora");
  await page.fill("#su-pass", "clave-larga-2026");
  await page.fill("#su-pass2", "clave-larga-2026");
  await page.getByRole("button", { name: "Crear y entrar" }).click();

  // 2) no hay clientes: se muestra el alta. Crear uno.
  await expect(page.locator("#en-nom")).toBeVisible();
  await page.fill("#en-nom", "COMERCIAL AURORA SA");
  await page.fill("#en-ruc", "80012345");
  await page.getByRole("button", { name: "Crear empresa" }).click();

  // 3) ya dentro del cliente. Crear un proveedor por API (no es el flujo a probar).
  await expect(page.locator("#nav")).toBeVisible();
  const prov = await page.evaluate(() =>
    window.apiJson("/terceros", { tipo: "PROVEEDOR", nombre: "Distribuidora Sur SA", nif: "80099999-0" })
  );
  expect(prov.id).toBeGreaterThan(0);

  // 4) ir a Facturas -> Nueva compra
  await page.getByRole("button", { name: "Facturas" }).click();
  await page.click("#fb-compra");
  await expect(page.locator("#ff-num")).toBeVisible();

  // 5) completar y registrar
  await page.selectOption("#ff-t", String(prov.id));
  await page.fill("#ff-num", "001-001-0000123");
  await page.fill("#ff-fecha", "2026-03-15");
  await page.fill(".i-d", "Mercadería para reventa");
  await page.fill(".i-c", "1");
  await page.fill(".i-p", "1100000");
  await page.click("#ff-save");

  // 6) la lista de facturas registradas la muestra
  await expect(page.getByText("001-001-0000123")).toBeVisible({ timeout: 10000 });
  await expect(page.getByText("Distribuidora Sur SA")).toBeVisible();

  // y el asiento llegó al libro diario (no quedó a medias)
  await page.getByRole("button", { name: "Libro diario" }).click();
  const diario = page.locator("table tbody");
  await expect(diario).toContainText("Distribuidora Sur SA", { timeout: 10000 });
  await expect(diario).toContainText("5.01.02");  // compras de mercaderías (6000 interno)
  await expect(diario).toContainText("1.01.03.001"); // IVA crédito fiscal (4700 interno)

  expect(errores, "no debería haber errores de consola/JS").toEqual([]);
});
