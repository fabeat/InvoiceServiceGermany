import assert from "node:assert/strict";
import test from "node:test";

globalThis.document = {
  body: { dataset: { uiRoot: "/ui" } },
  getElementById: () => null,
  querySelector: () => null,
  querySelectorAll: () => [],
  addEventListener() {}
};

const { validQuantity, validDiscount } = await import("../../src/invoices/ui/app.js");
const { fieldLabel } = await import("../../src/invoices/ui/http.js");

test("Pauschalen erlauben nur positive ganze Mengen einschließlich Dezimalnullen", () => {
  for (const value of ["1", "1.0000", "2.00", "999999", "999999.0000"]) {
    assert.equal(validQuantity(value, "LS"), true, value);
  }
  for (const value of ["", "0", "0.00", "0.5", "2.01", "1000000", "01", "2.00000", "2\n", 2]) {
    assert.equal(validQuantity(value, "LS"), false, String(value));
  }
});

test("Andere Einheiten erlauben positive Mengen mit bis zu vier Nachkommastellen", () => {
  for (const unit of ["HUR", "C62", "DAY", "WEE", "MON", "ANN", "KMT", "MIN"]) {
    for (const value of ["0.0001", "0.5", "1.0000", "999999.9999"]) {
      assert.equal(validQuantity(value, unit), true, `${unit}: ${value}`);
    }
    for (const value of ["0", "0.0000", "0.00001", "1000000", "-1", "1,5", "01", "1\n"]) {
      assert.equal(validQuantity(value, unit), false, `${unit}: ${value}`);
    }
  }
});

test("Rabatte und Fehlerbezeichnungen entsprechen dem Vertrag", () => {
  for (const value of ["0.01", "0.10", "1", "2.5", "99.99"]) {
    assert.equal(validDiscount(value), true, value);
  }
  for (const value of ["", "0", "0.00", "100", "100.00", "1.234", "1,5", "01", "-1", "1\n", 1, null]) {
    assert.equal(validDiscount(value), false, String(value));
  }
  assert.equal(fieldLabel("body.lines.2.discount_percent"), "Position 3 · Rabatt");
});
