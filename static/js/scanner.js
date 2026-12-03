/* Balding AI — scanner UI + dashboard interactions */
(function () {
  "use strict";

  // Mobile nav: links are always visible in a scrolling row, so the toggle is gone.
  var navToggle = document.getElementById("navToggle");
  if (navToggle) {
    navToggle.addEventListener("click", function () {
      var nav = document.getElementById("nav");
      var open = nav.classList.toggle("open");
      navToggle.setAttribute("aria-expanded", open ? "true" : "false");
    });
  }

  var csrfMeta = document.querySelector('meta[name="csrf-token"]');
  var csrfHeaders = {};
  if (csrfMeta) csrfHeaders["X-CSRF-Token"] = csrfMeta.getAttribute("content");

  // Every write carries the session's CSRF token; the server refuses one without it.
  var csrfless = { method: "POST", headers: csrfHeaders };

  // Everything the scanner reports is server text built from the uploaded image; escape
  // it before it reaches innerHTML so an odd symbol or OCR line cannot inject markup.
  function esc(value) {
    return String(value == null ? "" : value)
      .replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;").replace(/'/g, "&#39;");
  }

  function announce(el, msg) {
    el.textContent = msg;
    el.hidden = false;
  }

  function confClass(c) {
    if (c <= 40) return "conf-low";
    if (c <= 70) return "conf-mid";
    if (c <= 85) return "conf-high";
    return "conf-top";
  }

  // One rung of the price ladder: label, price, and how far it sits from entry.
  function rung(kind, label, value, note) {
    return '<div class="rung ' + kind + '"><span>' + label + "</span>" +
      "<b>" + esc(value) + "</b><em>" + esc(note || "") + "</em></div>";
  }

  function po3Block(p) {
    if (!p) return "";
    var labels = { accumulation: "Accumulation", manipulation: "Manipulation",
                   distribution: "Distribution", none: "No PO3 read" };
    var phase = labels[p.phase] ? p.phase : "none";
    var html = '<div class="po3-read"><div class="po3-head">' +
      '<span class="po3-phase phase-' + esc(phase) + '">' + esc(labels[phase]) + "</span>" +
      (p.session ? '<span class="mono po3-session">' + esc(p.session.label) + " range " +
        esc(p.session.low) + "–" + esc(p.session.high) + "</span>" : "") + "</div>";
    if (p.sweep) html += '<p class="mono po3-line">Sweep ' + esc(p.sweep.price) +
      " (bar " + esc(p.sweep.bar) + ")</p>";
    if (p.displacement) html += '<p class="mono po3-line">Displacement ' +
      esc(p.displacement.from) + " → " + esc(p.displacement.to) + " (" +
      esc(p.displacement.atrMultiple) + "× ATR)</p>";
    if (p.setup) {
      html += '<div class="ladder">' +
        rung("tp", "Target", p.setup.target, p.setup.rr + "R") +
        rung("entry", p.setup.direction === "short" ? "Sell entry" : "Buy entry",
             p.setup.entry, "") +
        rung("sl", "Stop", p.setup.stop, "") + "</div>";
    }
    if (p.failedRule) html += '<p class="po3-fail"><b>Rule not met:</b> ' +
      esc(p.failedRule) + "</p>";
    if (p.confluences && p.confluences.length) {
      html += '<ul class="reasoning po3-confluences">' + p.confluences.map(function (c) {
        return "<li>" + esc(c) + "</li>";
      }).join("") + "</ul>";
    }
    if (p.sizing && p.sizing.lots_rounded > 0) {
      html += '<p class="hint mono">Size ' + esc(p.sizing.lots_rounded) + " lots · " +
        esc(p.sizing.math[0]) + "</p>";
    }
    return html + "</div>";
  }

  function resultCard(r) {
    var card = document.createElement("div");
    var cls = r.signal === "BUY" ? "buy" : r.signal === "SELL" ? "sell" : "no-trade";
    card.className = "result-card " + cls;

    var metaBits = [];
    if (r.model) metaBits.push(String(r.model).toUpperCase());
    if (r.target_r) metaBits.push(String(r.target_r) + "R");
    if (r.symbol) metaBits.push(r.symbol + (r.timeframe ? " \u00b7 " + r.timeframe : ""));
    if (r.rr_ratio != null) metaBits.push("RR " + r.rr_ratio);
    if (r.scale_source === "estimated") metaBits.push("scale estimated");

    var levels = "";
    if (r.entry != null) {
      var off = function (level) {
        var pct = ((Number(level) - Number(r.entry)) / Number(r.entry)) * 100;
        return (pct > 0 ? "+" : "") + pct.toFixed(1) + "%";
      };
      levels = '<div class="ladder">' +
        rung("tp", "Take profit", r.take_profit,
             (r.rr_ratio != null ? "+" + r.rr_ratio + "R \u00b7 " : "") + off(r.take_profit)) +
        rung("entry", "Entry", r.entry, "") +
        rung("sl", "Stop loss", r.stop_loss, "\u22121R \u00b7 " + off(r.stop_loss)) +
        "</div>";
    }
    var bullets = (r.reasoning || []).map(function (b) { return "<li>" + esc(b) + "</li>"; }).join("");
    var outcomeRow = r.scan_id
      ? '<div class="outcome-row" data-scan="' + esc(r.scan_id) + '">' +
          '<span class="outcome-label">What did it do?</span>' +
          '<button type="button" class="btn btn-ghost btn-sm" data-outcome="tp">Hit TP</button>' +
          '<button type="button" class="btn btn-ghost btn-sm" data-outcome="sl">Hit SL</button>' +
          '<button type="button" class="btn btn-ghost btn-sm" data-outcome="cancelled">Not taken</button>' +
          '<span class="outcome-note" role="status"></span>' +
        "</div>"
      : "";
    var rough = r.scale_source === "estimated"
      ? '<p class="hint">No price axis found on the screenshot, so these levels are approximate — include the price scale for exact numbers.</p>'
      : "";
    card.innerHTML =
      (r.annotated_image_url ? '<img src="' + esc(r.annotated_image_url) + '" alt="Annotated chart with verdict">' : "") +
      '<p class="verdict ' + cls + '">' + esc(r.signal) +
      (r.grade ? '<span class="grade-chip">' + esc(r.grade) + "</span>" : "") + "</p>" +
      (metaBits.length ? '<p class="verdict-meta mono">' + esc(metaBits.join(" \u00b7 ")) + "</p>" : "") +
      (r.components && r.components.length
        ? '<p class="hint">' + r.components.map(esc).join(" \u00b7 ") + "</p>" : "") +
      levels +
      (r.confidence != null
        ? '<div class="confidence-label"><span>Confidence</span><b>' + esc(r.confidence) + "</b></div>" +
          '<div class="confidence-track"><div class="confidence-fill ' + confClass(r.confidence) +
          '" style="width:' + esc(r.confidence) + '%"></div></div>' : "") +
      rough +
      '<ul class="reasoning">' + bullets + "</ul>" +
      (r.short_summary ? '<p class="short-summary">' + esc(r.short_summary) + "</p>" : "") +
      po3Block(r.po3) +
      outcomeRow;
    return card;
  }

  // Dashboard scanner
  var scanBtn = document.getElementById("scanBtn");
  var scanAllBtn = document.getElementById("scanAllBtn");
  var dropZone = document.getElementById("dropZone");
  if (dropZone) {
    var imageInput = document.getElementById("imageInput");
    var imagePreview = document.getElementById("imagePreview");
    var uploadPrompt = document.getElementById("uploadPrompt");
    var spinner = document.getElementById("scanSpinner");
    var errBox = document.getElementById("scanError");
    var detectedHint = document.getElementById("detectedHint");
    var resultPanel = document.getElementById("resultPanel");
    var resultsList = document.getElementById("resultsList");
    var workspace = document.getElementById("workspace");
    var emptyDesk = document.getElementById("emptyDesk");
    var market = null;
    var timeframe = null;
    var modelChip = document.querySelector("#modelGrid .chip.selected");
    var model = modelChip ? modelChip.dataset.value : "smc";
    var targetChip = document.querySelector("#targetGrid .chip.selected");
    var targetR = targetChip ? targetChip.dataset.value : "0.6";

    // PO3 settings: every threshold on the form goes to the server by name.
    var po3Fields = {
      po3_session: "po3Session", po3_entry_mode: "po3EntryMode",
      po3_start: "po3Start", po3_end: "po3End",
      po3_sweep_bars: "po3SweepBars", po3_atr_multiple: "po3AtrMultiple",
      po3_min_pips: "po3MinPips", po3_stop_buffer_pips: "po3StopBufferPips",
      po3_target_r: "po3TargetR", po3_atr_length: "po3AtrLength",
      po3_pip_size: "po3PipSize", po3_risk_pct: "po3RiskPct",
      po3_account: "po3Account", po3_range_high: "po3RangeHigh",
      po3_range_low: "po3RangeLow"
    };
    function appendPo3(body) {
      Object.keys(po3Fields).forEach(function (name) {
        var el = document.getElementById(po3Fields[name]);
        if (el && String(el.value).trim() !== "") body.append(name, el.value);
      });
    }
    var po3Session = document.getElementById("po3Session");
    var po3Times = document.getElementById("po3SessionsData");
    if (po3Session && po3Times) {
      po3Session.addEventListener("change", function () {
        try {
          var spec = JSON.parse(po3Times.textContent)[po3Session.value];
          if (!spec) return;
          document.getElementById("po3Start").value = spec.start;
          document.getElementById("po3End").value = spec.end;
        } catch (e) { /* keep the typed times */ }
      });
    }

    function updateButtons() {
      scanBtn.disabled = !(imageInput.files.length === 1 && market && timeframe);
      scanAllBtn.disabled = !(imageInput.files.length >= 1 && market && timeframe);
    }

    dropZone.addEventListener("click", function () { imageInput.click(); });
    dropZone.addEventListener("keydown", function (e) {
      if (e.key === "Enter" || e.key === " ") { e.preventDefault(); imageInput.click(); }
    });
    imageInput.addEventListener("change", function () {
      if (imageInput.files.length) {
        var file = imageInput.files[0];
        if (file.size > 10 * 1024 * 1024) {
          announce(errBox, "File is larger than 10 MB.");
          imageInput.value = "";
          updateButtons();
          return;
        }
        imagePreview.src = URL.createObjectURL(file);
        imagePreview.hidden = false;
        uploadPrompt.hidden = true;
        readHeader(file);
      }
      updateButtons();
    });

    // The chart prints its own ticker and timeframe: read them and pre-select the
    // chips so a scan cannot be filed under the wrong market.
    function selectChip(gridId, value) {
      var grid = document.getElementById(gridId);
      if (!grid || !value) return false;
      var btn = grid.querySelector('.chip[data-value="' + value + '"]');
      if (!btn) return false;
      btn.click();
      return true;
    }

    function readHeader(file) {
      var body = new FormData();
      body.append("image", file);
      fetch("/api/header", { method: "POST", headers: csrfHeaders, body: body })
        .then(function (res) {
          if (!res.ok) throw res;
          return res.json();
        })
        .then(function (d) {
          var picked = [];
          if (d.symbol && selectChip("marketGrid", d.symbol)) picked.push(d.symbol);
          if (d.timeframe && selectChip("timeframeGrid", d.timeframe)) picked.push(d.timeframe);
          if (!detectedHint) return;
          detectedHint.hidden = !picked.length;
          detectedHint.textContent = picked.length
            ? "Read from the screenshot: " + picked.join(" ") + " — change it if that is wrong."
            : "";
        })
        .catch(function () {
          // Convenience only: the chips still work when the header cannot be read.
          if (detectedHint) detectedHint.hidden = true;
        });
    }

    // Every market carries a backtested best timeframe: mark that chip and say why,
    // so a scan is filed on the timeframe the engine actually performs on.
    var suggestedData = document.getElementById("suggestedData");
    var suggestedMap = {};
    if (suggestedData) {
      try { suggestedMap = JSON.parse(suggestedData.textContent) || {}; } catch (e) { suggestedMap = {}; }
    }

    function showSuggestion(marketName) {
      var grid = document.getElementById("timeframeGrid");
      var hint = document.getElementById("suggestedHint");
      if (grid) {
        grid.querySelectorAll(".chip").forEach(function (c) { c.classList.remove("suggested"); });
      }
      var s = marketName ? suggestedMap[marketName] : null;
      if (!s || !hint) { if (hint) hint.hidden = true; return; }
      var chip = grid && grid.querySelector('.chip[data-value="' + s.tf + '"]');
      if (chip) chip.classList.add("suggested");
      hint.hidden = false;
      hint.textContent = "Backtested best for " + marketName + " (SMC engine): " + s.tf +
        " \u2014 " + s.tp + "% of plans hit take profit, " +
        (s.exp >= 0 ? "+" : "") + s.exp + "R per trade.";
    }

    function wireChips(gridId, cb) {
      var grid = document.getElementById(gridId);
      grid.addEventListener("click", function (e) {
        var btn = e.target.closest(".chip");
        if (!btn) return;
        grid.querySelectorAll(".chip").forEach(function (c) { c.classList.remove("selected"); });
        btn.classList.add("selected");
        cb(btn.dataset.value);
        updateButtons();
      });
    }
    wireChips("marketGrid", function (v) { market = v; showSuggestion(v); });
    wireChips("timeframeGrid", function (v) { timeframe = v; });
    wireChips("modelGrid", function (v) { model = v; });
    wireChips("targetGrid", function (v) { targetR = v; });

    function setBusy(busy) {
      spinner.hidden = !busy;
      scanBtn.disabled = busy;
      scanAllBtn.disabled = busy;
    }

    // fetch() rejects with the Response itself, which has no responseText: read the
    // body so the real reason shows instead of a generic failure.
    function handleError(err) {
      function statusMessage() {
        // The API explains every refusal in its JSON body; this is only the fallback
        // for a reply that carried no readable message.
        return "The scan did not complete. Refresh the page and try again.";
      }
      function show(body, res) {
        var data = {};
        try { data = JSON.parse(body); } catch (e) { /* non-JSON body */ }
        errBox.textContent = data.error || statusMessage(res);
        if (data.redirect) {
          var link = document.createElement("a");
          link.href = data.redirect;
          link.textContent = data.redirect === "/pricing" ? " Buy credits" : " Sign in";
          errBox.appendChild(link);
        }
        errBox.hidden = false;
        setBusy(false);
      }
      if (err && typeof err.text === "function") {
        err.text().then(function (body) { show(body, err); },
                        function () { show("", err); });
      } else {
        show((err && err.responseText) || "", null);
      }
    }

    // Marking a scan's result is what turns the scanner into measurable evidence.
    resultsList.addEventListener("click", function (e) {
      var btn = e.target.closest("[data-outcome]");
      if (!btn) return;
      var row = btn.closest(".outcome-row");
      var id = row && row.dataset.scan;
      if (!id) return;
      var body = new FormData();
      body.append("outcome", btn.dataset.outcome);
      fetch("/api/scan/" + id + "/outcome", { method: "POST", headers: csrfHeaders, body: body })
        .then(function (res) {
          if (!res.ok) throw res;
          return res.json();
        })
        .then(function () {
          row.querySelectorAll("[data-outcome]").forEach(function (b) {
            b.classList.toggle("selected", b === btn);
          });
          var note = row.querySelector(".outcome-note");
          if (note) {
            note.textContent = btn.dataset.outcome === "tp" ? "Marked: target hit"
              : btn.dataset.outcome === "sl" ? "Marked: stopped out"
              : "Marked: not taken";
          }
        })
        .catch(function () { announce(errBox, "Could not save that result. Try again."); });
    });

    function refreshCredits(val, unlimited) {
      var el = document.getElementById("creditBalance");
      if (!el) return;
      if (unlimited) {
        el.dataset.unlimited = "1";
        el.textContent = "\u221e";
        return;
      }
      if (val != null && el.dataset.unlimited !== "1") el.textContent = val;
    }

    scanBtn.addEventListener("click", function () {
      errBox.hidden = true;
      setBusy(true);
      var fd = new FormData();
      fd.append("image", imageInput.files[0]);
      fd.append("symbol", market);
      fd.append("timeframe", timeframe);
      fd.append("model", model);
      fd.append("target_r", targetR);
      appendPo3(fd);
      fetch("/api/scan", Object.assign(csrfless, { body: fd }))
        .then(function (res) {
          if (!res.ok) throw res;
          return res.json();
        })
        .then(function (data) {
          setBusy(false);
          resultPanel.hidden = false;
          if (emptyDesk) emptyDesk.hidden = true;
          if (workspace) workspace.classList.add("has-result");
          resultsList.innerHTML = "";
          resultsList.appendChild(resultCard(data));
          refreshCredits(data.credits, data.unlimited);
          resultPanel.scrollIntoView({ behavior: "smooth", block: "start" });
        })
        .catch(handleError);
    });

    scanAllBtn.addEventListener("click", function () {
      errBox.hidden = true;
      setBusy(true);
      var fd = new FormData();
      Array.from(imageInput.files).slice(0, 18).forEach(function (f) { fd.append("images", f); });
      fd.append("symbol", market);
      fd.append("timeframe", timeframe);
      fd.append("model", model);
      fd.append("target_r", targetR);
      appendPo3(fd);
      fetch("/api/scan-all", Object.assign(csrfless, { body: fd }))
        .then(function (res) { if (!res.ok) throw res; return res.json(); })
        .then(function (data) {
          setBusy(false);
          resultPanel.hidden = false;
          if (emptyDesk) emptyDesk.hidden = true;
          if (workspace) workspace.classList.add("has-result");
          resultsList.innerHTML = "";
          data.results.forEach(function (r) {
            resultsList.appendChild(resultCard(r.error ? { signal: "NO TRADE", reasoning: [r.error + (r.file ? " (" + r.file + ")" : "")] } : r));
          });
          refreshCredits(data.credits, data.unlimited);
        })
        .catch(handleError);
    });
  }

  // Position size calculator
  var calcForm = document.getElementById("calcForm");
  if (calcForm) {
    calcForm.addEventListener("submit", function (e) {
      e.preventDefault();
      var acc = parseFloat(document.getElementById("accSize").value);
      var risk = parseFloat(document.getElementById("riskPct").value);
      var entry = parseFloat(document.getElementById("calcEntry").value);
      var sl = parseFloat(document.getElementById("calcSl").value);
      var out = document.getElementById("calcResult");
      if ([acc, risk, entry, sl].some(isNaN) || entry === sl) {
        out.textContent = "Enter an account size, risk %, entry and stop-loss that differ.";
        return;
      }
      var riskAmount = acc * (risk / 100);
      var pipRisk = Math.abs(entry - sl);
      var size = riskAmount / pipRisk;
      out.textContent = "Risk R" + riskAmount.toFixed(2) +
        " · price risk " + pipRisk.toFixed(5) +
        " · position size " + size.toFixed(2) + " units";
    });
  }

  // Pricing modal
  var payModal = document.getElementById("payModal");
  if (payModal) {
    var modalPkg = document.getElementById("modalPkg");
    var modalAmount = document.getElementById("modalAmount");
    var modalRef = document.getElementById("modalRef");
    var payError = document.getElementById("payError");
    var paySuccess = document.getElementById("paySuccess");
    var currentPkg = null;

    document.querySelectorAll(".buy-btn").forEach(function (btn) {
      btn.addEventListener("click", function () {
        currentPkg = btn.dataset;
        modalPkg.textContent = currentPkg.package;
        modalAmount.textContent = "R" + Number(currentPkg.amount).toLocaleString("en-ZA");
        modalRef.textContent = "BAI-" + Math.random().toString(36).slice(2, 10).toUpperCase();
        payError.hidden = true;
        paySuccess.hidden = true;
        payModal.hidden = false;
      });
    });

    document.getElementById("payClose").addEventListener("click", function () {
      payModal.hidden = true;
    });
    payModal.addEventListener("click", function (e) {
      if (e.target === payModal) payModal.hidden = true;
    });
    document.addEventListener("keydown", function (e) {
      if (e.key === "Escape") payModal.hidden = true;
    });

    document.getElementById("proofForm").addEventListener("submit", function (e) {
      e.preventDefault();
      var fd = new FormData();
      fd.append("package", currentPkg.package);
      fd.append("proof", document.getElementById("proofInput").files[0]);
      fetch("/api/pay", Object.assign({}, csrfless, { body: fd }))
        .then(function (res) { if (!res.ok) throw res; return res.json(); })
        .then(function (data) {
          paySuccess.textContent = "Submitted. Your reference: " + data.reference +
            ". The admin will review your proof of payment.";
          paySuccess.hidden = false;
          payModal.querySelector("form").reset();
        })
        .catch(function (xhr) {
          var data = {};
          try { data = JSON.parse(xhr.responseText); } catch (err) { /* ignore */ }
          announce(payError, data.error || "Upload failed. Try again.");
        });
    });
  }

  // Journal form
  var journalForm = document.getElementById("journalForm");
  if (journalForm) {
    journalForm.addEventListener("submit", function (e) {
      e.preventDefault();
      var errBox = document.getElementById("journalError");
      fetch("/api/journal", Object.assign({}, csrfless, { body: new FormData(journalForm) }))
        .then(function (res) { if (!res.ok) throw res; return res.json(); })
        .then(function () { window.location.reload(); })
        .catch(function (xhr) {
          var data = {};
          try { data = JSON.parse(xhr.responseText); } catch (err) { /* ignore */ }
          announce(errBox, data.error || "Could not save the entry.");
        });
    });
  }

  // Backtest page
  var btZone = document.getElementById("btZone");
  if (btZone) {
    var btInput = document.getElementById("btInput");
    var btPrompt = document.getElementById("btPrompt");
    var btRunBtn = document.getElementById("btRunBtn");
    var btSpinner = document.getElementById("btSpinner");
    var btError = document.getElementById("btError");
    var btSummary = document.getElementById("btSummary");

    btZone.addEventListener("click", function () { btInput.click(); });
    btInput.addEventListener("change", function () {
      btPrompt.textContent = btInput.files.length + " screenshots selected";
      btRunBtn.disabled = btInput.files.length === 0;
    });
    btRunBtn.addEventListener("click", function () {
      btError.hidden = true;
      btSpinner.hidden = false;
      btRunBtn.disabled = true;
      var fd = new FormData();
      Array.from(btInput.files).forEach(function (f) { fd.append("images", f); });
      fetch("/api/backtest", Object.assign({}, csrfless, { body: fd }))
        .then(function (res) { if (!res.ok) throw res; return res.json(); })
        .then(function (data) {
          btSpinner.hidden = true;
          btRunBtn.disabled = false;
          btSummary.hidden = false;
          document.getElementById("btStats").innerHTML =
            '<div class="stat"><span class="stat-label">Signals</span><span class="stat-value">' + data.run.total_signals + "</span></div>" +
            '<div class="stat"><span class="stat-label">Wins</span><span class="stat-value">' + data.run.wins + "</span></div>" +
            '<div class="stat"><span class="stat-label">Losses</span><span class="stat-value">' + data.run.losses + "</span></div>" +
            '<div class="stat"><span class="stat-label">Win rate</span><span class="stat-value">' + data.run.win_rate + "%</span></div>";
          var list = document.getElementById("btResults");
          list.innerHTML = "";
          data.results.forEach(function (r) { list.appendChild(resultCard(r)); });
        })
        .catch(function (xhr) {
          btSpinner.hidden = true;
          btRunBtn.disabled = false;
          var data = {};
          try { data = JSON.parse(xhr.responseText); } catch (err) { /* ignore */ }
          announce(btError, data.error || "Backtest failed.");
        });
    });
  }

  // Admin actions
  document.querySelectorAll(".u-action").forEach(function (btn) {
    btn.addEventListener("click", function () {
      var uid = btn.dataset.uid;
      var fd = new FormData();
      fd.append("action", btn.dataset.action);
      var input = document.querySelector('.credit-input[data-uid="' + uid + '"]');
      if (input && input.value) fd.append("credits", input.value);
      if (btn.dataset.action === "set_unlimited") fd.append("days", 30);
      fetch("/api/admin/user/" + uid, Object.assign({}, csrfless, { body: fd }))
        .then(function (res) { return res.json(); })
        .then(function (data) {
          if (data.ok) window.location.reload();
        });
    });
  });

  document.querySelectorAll("[data-action='approve'], [data-action='reject']").forEach(function (btn) {
    btn.addEventListener("click", function () {
      fetch("/api/admin/payment/" + btn.dataset.id + "/" + btn.dataset.action,
        Object.assign({}, csrfless, { body: new FormData() }))
        .then(function (res) { return res.json(); })
        .then(function (data) { if (data.ok) window.location.reload(); });
    });
  });
})();
