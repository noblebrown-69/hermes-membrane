/* Hermes Membrane dashboard — plain IIFE, React from the dashboard SDK. v0.1.3
   Read-only: overview, dry run (writes nothing), artwork. No remote assets. */
(function () {
  "use strict";
  var SDK = window.__HERMES_PLUGIN_SDK__;
  var React = SDK.React;
  var useState = SDK.hooks.useState;
  var useEffect = SDK.hooks.useEffect;
  var useCallback = SDK.hooks.useCallback;
  var C = SDK.components || {};
  var Button = C.Button || "button";
  var fetchJSON = SDK.fetchJSON;
  var API = "/api/plugins/membrane";

  function el(type, props) {
    var kids = Array.prototype.slice.call(arguments, 2);
    return React.createElement.apply(React, [type, props || null].concat(kids));
  }

  function withProfile(path) {
    var profile = "";
    try { profile = (new URLSearchParams(window.location.search || "").get("profile") || "").trim(); }
    catch (e) { profile = ""; }
    if (!profile) return path;
    return path + (path.indexOf("?") >= 0 ? "&" : "?") + "profile=" + encodeURIComponent(profile);
  }

  function fmtAge(hours) {
    if (hours == null) return "n/a";
    if (hours < 1) return Math.max(1, Math.round(hours * 60)) + " min ago";
    if (hours < 48) return hours.toFixed(1) + " h ago";
    return Math.round(hours / 24) + " days ago";
  }

  function fmtWhen(iso) {
    if (!iso) return "never";
    if (SDK.utils && typeof SDK.utils.isoTimeAgo === "function") {
      try { return SDK.utils.isoTimeAgo(iso); } catch (e) { /* fall through */ }
    }
    return String(iso).replace("T", " ").slice(0, 16);
  }

  function Banner() {
    var s = useState(null), src = s[0], setSrc = s[1];
    var f = useState(false), failed = f[0], setFailed = f[1];
    useEffect(function () {
      var url = null, live = true;
      var load = SDK.authedFetch ? SDK.authedFetch(withProfile(API + "/banner")) : fetch(withProfile(API + "/banner"));
      load.then(function (res) {
        if (!res || !res.ok) throw new Error("banner");
        return res.blob();
      }).then(function (blob) {
        if (!live) return;
        url = URL.createObjectURL(blob);
        setSrc(url);
      }).catch(function () { if (live) setFailed(true); });
      return function () { live = false; if (url) URL.revokeObjectURL(url); };
    }, []);
    var showArt = src && !failed;
    return el("figure", { className: "membrane-hero" + (showArt ? " has-art" : "") },
        showArt ? el("img", { className: "membrane-hero-img", src: src, alt: "Hermes Membrane: one shared memory, a membrane in between." })
          : el("div", { className: "membrane-hero-fallback" },
              el("span", { className: "membrane-ring", "aria-hidden": "true" }),
              el("p", { className: "membrane-kicker" }, "Hermes Membrane"),
              el("h2", { className: "membrane-title" }, "One shared memory. A membrane in between.")));
  }

  function Pill(props) {
    return el("div", { className: "membrane-pill" },
      el("span", { className: "membrane-pill-k" }, props.label),
      el("span", { className: "membrane-pill-v" + (props.tone ? " " + props.tone : "") }, props.value),
      props.sub ? el("span", { className: "membrane-pill-s" }, props.sub) : null);
  }

  function Bars(props) {
    var rows = props.rows || [];
    var max = rows.reduce(function (m, r) { return Math.max(m, r[1]); }, 0) || 1;
    if (!rows.length) return el("p", { className: "membrane-muted" }, props.empty || "Nothing yet.");
    return el("ul", { className: "membrane-bars" }, rows.map(function (r) {
      return el("li", { key: r[0] },
        el("span", { className: "membrane-bar-k" }, r[0]),
        el("span", { className: "membrane-bar-track" },
          el("span", { className: "membrane-bar-fill " + (r[2] || ""), style: { width: Math.max(4, Math.round(100 * r[1] / max)) + "%" } })),
        el("span", { className: "membrane-bar-v" }, String(r[1])));
    }));
  }

  function Card(props) {
    return el("section", { className: "membrane-card" + (props.wide ? " wide" : "") },
      el("header", { className: "membrane-card-h" },
        el("h3", null, props.title),
        props.hint ? el("span", { className: "membrane-muted" }, props.hint) : null),
      props.children);
  }

  function MembranePage() {
    var o = useState(null), data = o[0], setData = o[1];
    var e = useState(null), err = e[0], setErr = e[1];
    var b = useState(null), busy = b[0], setBusy = b[1];
    var d = useState(null), dry = d[0], setDry = d[1];

    var refresh = useCallback(function () {
      setBusy("refresh");
      return fetchJSON(withProfile(API + "/overview"))
        .then(function (r) { setData(r); setErr(null); })
        .catch(function (x) { setErr(String((x && x.message) || x)); })
        .finally(function () { setBusy(null); });
    }, []);

    function runDry() {
      setBusy("dry");
      fetchJSON(withProfile(API + "/dry-run"), {
        method: "POST", headers: { "Content-Type": "application/json" }, body: "{}"
      }).then(function (r) { setDry(r); setErr(null); })
        .catch(function (x) { setErr(String((x && x.message) || x)); })
        .finally(function () { setBusy(null); });
    }

    useEffect(function () { refresh(); }, [refresh]);

    if (!data && !err) {
      return el("div", { className: "membrane-page membrane-loading", role: "status" },
        el("span", { className: "membrane-ring small", "aria-hidden": "true" }), " Reading the membrane…");
    }

    var hs = (data && data.hindsight) || {};
    var wiring = (data && data.wiring) || {};
    var prof = wiring.profiles || { total: 0, wired: [], unwired: [], writes_into_shared_bank: [] };
    var counts = (data && data.folders && data.folders.counts) || {};
    var m = (data && data.metrics) || {};
    var dg = m.digest || {};
    var cfg = (data && data.config) || {};
    var rej = m.rejected_by_category || {};
    var rejRows = Object.keys(rej).map(function (k) { return [k, rej[k], "bad"]; });
    var wiredTone = prof.total && !prof.unwired.length ? "good" : (prof.wired.length ? "warn" : "bad");

    return el("div", { className: "membrane-page" },
      el("div", { className: "membrane-top" },
        el(Banner),
        el("div", { className: "membrane-side" },
          el("p", { className: "membrane-kicker" }, "Hermes Membrane"),
          el("h2", { className: "membrane-title" }, "One shared memory. A membrane in between."),
          el("p", { className: "membrane-lede" },
            "Cloud assistants drop curated notes in. A fail-closed gate lets the safe ones through to one shared Hindsight bank that every Hermes agent recalls. A filtered, read-only digest flows back out."),
          el("p", { className: "membrane-meta" },
            "v", (data && data.version) || "?", " · bank ", el("code", null, cfg.shared_bank || "?"),
            " · folder ", el("code", null, cfg.base_dir || "?")),
          el("div", { className: "membrane-actions" },
            el(Button, { className: "membrane-btn", variant: "outline", size: "sm", onClick: runDry, disabled: !!busy,
                         title: "Run ingest and export as a dry run: nothing moves, nothing is retained or written." },
              busy === "dry" ? "Running…" : "Dry run"),
            el(Button, { className: "membrane-btn", variant: "outline", size: "sm", onClick: refresh, disabled: !!busy },
              busy === "refresh" ? "Refreshing…" : "Refresh status")),
          err ? el("p", { className: "membrane-error", role: "alert" }, err) : null)),
      el("div", { className: "membrane-pills" },
        el(Pill, { label: "Hindsight", value: hs.reachable ? "Online" : "Unreachable", tone: hs.reachable ? "good" : "bad",
                   sub: hs.api_version ? "API " + hs.api_version : (cfg.hindsight_url || "") }),
        el(Pill, { label: "Shared bank facts", value: hs.fact_count == null ? (hs.shared_bank_exists === false ? "not created" : "n/a") : String(hs.fact_count),
                   sub: cfg.shared_bank }),
        el(Pill, { label: "Recall wiring", value: prof.total ? prof.wired.length + " / " + prof.total : (wiring.active_profile_wired ? "wired" : "not wired"),
                   tone: prof.total ? wiredTone : (wiring.active_profile_wired ? "good" : "warn"), sub: "recall_additional_banks" }),
        el(Pill, { label: "Digest", value: dg.exists ? (dg.fresh ? "Fresh" : "Stale") : "none yet", tone: dg.exists ? (dg.fresh ? "good" : "warn") : "",
                   sub: dg.exists ? fmtAge(dg.age_hours) : "" }),
        el(Pill, { label: "Last sync", value: fmtWhen(m.last_sync), sub: (m.notes_shared_total || 0) + " notes shared" })),
      el("div", { className: "membrane-grid" },
        el(Card, { title: "Folder", hint: "notes on disk" },
          el(Bars, { rows: [["inbox", counts.inbox || 0, "calm"], ["processed", counts.processed || 0, "good"], ["rejected", counts.rejected || 0, "bad"]],
                     empty: "Folder not created yet." })),
        el(Card, { title: "Rejected by rule", hint: "fail-closed gate" },
          el(Bars, { rows: rejRows, empty: "Nothing rejected. Every note so far was clean." })),
        el(Card, { title: "Digest", hint: "hermes-digest/latest.md" },
          dg.exists ? el("dl", { className: "membrane-dl" },
            el("dt", null, "Lines"), el("dd", null, String(dg.lines)),
            el("dt", null, "Facts shown"), el("dd", null, String(dg.facts)),
            el("dt", null, "Generated"), el("dd", null, dg.generated ? String(dg.generated).replace("T", " ").slice(0, 16) : "?"),
            el("dt", null, "Read-only banks"), el("dd", null, (cfg.export_banks || []).length ? cfg.export_banks.join(", ") : "none"))
            : el("p", { className: "membrane-muted" }, "No digest yet. Run membrane_export_digest or the timer.")),
        el(Card, { title: "Agents recalling the shared bank", hint: prof.total ? prof.total + " profiles" : "active profile", wide: true },
          prof.total ? el("ul", { className: "membrane-chips" },
            prof.wired.map(function (n) { return el("li", { key: "w" + n, className: "chip good" }, "✓ ", n); }),
            prof.unwired.map(function (n) { return el("li", { key: "u" + n, className: "chip bad" }, "✕ ", n); }))
            : el("p", { className: "membrane-muted" }, "No profiles found."),
          prof.writes_into_shared_bank.length ? el("p", { className: "membrane-warn" },
            "Writing into the shared bank as their own bank: ", prof.writes_into_shared_bank.join(", ")) : null,
          wiring.fix ? el("div", { className: "membrane-fix" },
            el("p", { className: "membrane-muted" }, "Merge into ", el("code", null, wiring.fix.file), " for each unwired profile:"),
            el("pre", { className: "membrane-pre" }, wiring.fix.merge_json)) : null),
        dry ? el(Card, { title: "Dry run", hint: "nothing was written", wide: true },
          el("div", { className: "membrane-dry" },
            el("div", null,
              el("h4", null, "Ingest"),
              dry.ingest && dry.ingest.counts ? el("p", { className: "membrane-mono" },
                Object.keys(dry.ingest.counts).map(function (k) { return k + "=" + dry.ingest.counts[k]; }).join("  ")) : null,
              el("ul", { className: "membrane-events" }, ((dry.ingest && dry.ingest.events) || []).filter(function (ev) { return ev.file; }).map(function (ev, i) {
                return el("li", { key: i, className: ev.action === "rejected" ? "bad" : (ev.action === "would_retain" ? "good" : "") },
                  el("span", { className: "membrane-mono" }, ev.action), " ", ev.file, ev.reason ? " — " + ev.reason : "");
              })),
              dry.ingest && dry.ingest.error ? el("p", { className: "membrane-error" }, dry.ingest.error) : null),
            el("div", null,
              el("h4", null, "Export preview"),
              dry.export && dry.export.preview ? el("pre", { className: "membrane-pre" }, dry.export.preview)
                : el("p", { className: "membrane-muted" }, (dry.export && (dry.export.error || (dry.export.warnings || []).join("; "))) || "No preview.")))) : null),
      el("footer", { className: "membrane-footer" }, "CURATED IN · FILTERED BOTH WAYS · ONE SHARED BANK · NOTHING ECHOES"));
  }

  window.__HERMES_PLUGINS__.register("membrane", MembranePage);
})();
