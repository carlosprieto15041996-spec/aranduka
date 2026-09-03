// Borra las bases SQLite temporales antes de la corrida, para que cada run
// arranque desde el "primer ingreso" (crear administrador) y sin datos.
const fs = require("fs");
const path = require("path");
const { DB } = require("../playwright.config.js");

const SUF = ["", "-wal", "-shm", "-journal"];
const EMP_DIR = path.join(__dirname, "..", "data", "empresas");

module.exports = async () => {
  for (const s of SUF) { try { fs.rmSync(DB + s); } catch (_) {} }
  // bases de las empresas que crea el test (nombre fijo -> slug fijo)
  try {
    for (const f of fs.readdirSync(EMP_DIR)) {
      if (/^comercial_aurora_sa/.test(f)) { try { fs.rmSync(path.join(EMP_DIR, f)); } catch (_) {} }
    }
  } catch (_) { /* no existe el dir */ }
};
