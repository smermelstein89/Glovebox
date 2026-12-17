// Small conveniences only. Every page works without this file.
(function () {
  "use strict";
  var $$ = function (sel, root) { return Array.prototype.slice.call((root || document).querySelectorAll(sel)); };
  var num = function (s) {
    s = String(s || "").replace(/[^0-9.,-]/g, "");
    if (/^\d{1,3}(,\d{3})+(\.\d+)?$/.test(s)) s = s.replace(/,/g, "");
    else s = s.replace(",", ".");
    var n = parseFloat(s);
    return isNaN(n) ? null : n;
  };
  var money = function (n) { return n.toLocaleString(undefined, { minimumFractionDigits: 2, maximumFractionDigits: 2 }); };
  var iso = function (d) {
    var p = function (x) { return (x < 10 ? "0" : "") + x; };
    return d.getFullYear() + "-" + p(d.getMonth() + 1) + "-" + p(d.getDate());
  };

  $$(".js-only[hidden]").forEach(function (el) { el.hidden = false; });

  // Today / Yesterday buttons on date fields.
  document.addEventListener("click", function (e) {
    var b = e.target.closest("[data-date]");
    if (b) {
      var d = new Date(); d.setDate(d.getDate() - parseInt(b.dataset.date, 10));
      var input = document.getElementById(b.dataset.for);
      if (input) { input.value = iso(d); input.dispatchEvent(new Event("input", { bubbles: true })); }
    }
    var f = e.target.closest("[data-fill]");
    if (f) {
      var t = document.getElementById(f.dataset.fill);
      if (t) { t.value = f.dataset.value; t.dispatchEvent(new Event("input", { bubbles: true })); }
    }
    var pick = e.target.closest("[data-pick]");
    if (pick) {
      e.preventDefault();
      var rows = $$("[data-item]");
      var row = rows.filter(function (r) {
        return !r.querySelector("[name=item_desc]").value && !r.querySelector("[name=item_cost]").value;
      })[0];
      if (!row) { addItem(); rows = $$("[data-item]"); row = rows[rows.length - 1]; }
      row.querySelector("[name=item_cat]").value = pick.dataset.cat || "";
      row.querySelector("[name=item_desc]").value = pick.dataset.desc || "";
      row.querySelector("[name=item_cost]").focus();
      markDirty();
    }
    var add = e.target.closest("[data-add-item]");
    if (add) { e.preventDefault(); addItem(); }
    if (e.target.closest("[data-print]")) window.print();
    if (e.target.closest("[data-back]")) history.back();
    var copy = e.target.closest("[data-copy]");
    if (copy && navigator.clipboard) {
      navigator.clipboard.writeText(document.getElementById(copy.dataset.copy).textContent).then(function () {
        copy.textContent = "Copied";
      });
    }
  });

  var itemSeq = 1000;
  function addItem() {
    var rows = $$("[data-item]");
    if (!rows.length) return;
    var clone = rows[rows.length - 1].cloneNode(true);
    itemSeq += 1;
    $$("input, select", clone).forEach(function (el) {
      if (el.name === "item_rem") { el.value = "auto"; }
      else if (el.tagName === "SELECT") { el.selectedIndex = 0; }
      else { el.value = ""; }
      if (el.id) { var old = el.id; el.id = old.replace(/\d+$/, "") + itemSeq; var l = clone.querySelector("label[for='" + old + "']"); if (l) l.htmlFor = el.id; }
    });
    $$(".err", clone).forEach(function (x) { x.remove(); });
    rows[rows.length - 1].after(clone);
    clone.querySelector("[name=item_desc]").focus();
  }

  // Live totals.
  function totals() {
    var out = document.querySelector("[data-total-out]");
    if (out) {
      var sum = 0, n = 0;
      $$("[data-cost]").forEach(function (i) { var v = num(i.value); if (v !== null) { sum += v; n += 1; } });
      out.textContent = n > 1 ? "Lines add up to " + money(sum) : "";
    }
    var fo = document.querySelector("[data-fuel-out]");
    if (fo) {
      var vol = num((document.getElementById("volume") || {}).value);
      var cost = num((document.getElementById("cost") || {}).value);
      var trip = num((document.getElementById("trip") || {}).value);
      var bits = [];
      if (vol && cost) bits.push(money(cost / vol) + " per " + fo.dataset.vu);
      if (vol && trip) {
        var econ = fo.dataset.econ === "L/100 km" ? (vol * 100 / trip) : (trip / vol);
        bits.push(econ.toFixed(2) + " " + fo.dataset.econ + " on this tank");
      }
      fo.textContent = bits.join(" · ");
    }
  }
  document.addEventListener("input", totals);
  totals();

  // Filters and sort menus apply as soon as they change.
  document.addEventListener("change", function (e) {
    if (e.target.matches("[data-autosubmit]")) e.target.form.submit();
  });

  // Confirm before deleting or restoring.
  document.addEventListener("submit", function (e) {
    var form = e.target;
    if (form.dataset.confirm && !window.confirm(form.dataset.confirm)) { e.preventDefault(); return; }
    dirty = false;
    // Block double submits (after the browser has read the clicked button's value).
    setTimeout(function () { $$("button", form).forEach(function (b) { b.disabled = true; }); }, 0);
    setTimeout(function () { $$("button", form).forEach(function (b) { b.disabled = false; }); }, 8000);
  });

  // Warn before leaving a form with unsaved changes.
  var dirty = false;
  function markDirty() { dirty = true; }
  $$("form[data-dirty]").forEach(function (f) {
    f.addEventListener("input", markDirty);
    f.addEventListener("change", markDirty);
  });
  window.addEventListener("beforeunload", function (e) {
    if (dirty) { e.preventDefault(); e.returnValue = ""; }
  });
})();
