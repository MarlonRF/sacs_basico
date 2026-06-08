// apps/panel/www/sacs_map.js
// MapLibre GL JS + PMTiles map for the SACS panel (engine = "maplibre").
// Globals: maplibregl (maplibre-gl.js), pmtiles (pmtiles.js), Shiny (shiny core).
// Page sets: window.SACS_PMTILES_URL, window.SACS_MAP_BASEMAP ("carto-positron" | "none").
(function () {
  "use strict";

  var CONTAINER_ID = "sacs-maplibre";
  var SOURCE_ID = "municipios-src";
  var SOURCE_LAYER = "municipios"; // vector source-layer name inside the .pmtiles
  var FILL_LAYER = "municipios-fill";
  var LINE_LAYER = "municipios-line";
  var DEFAULT_FILL = "#E5E7EB";
  var PROMOTE_KEY = "cod_ibge"; // feature id property used for feature-state

  var coloredCodes = Object.create(null); // codes currently colored (to clear stale ones)
  var theMap = null;
  var theProtocol = null;
  var mapLoaded = false; // becomes true on the map 'load' event
  var readyTries = 0;
  var sentReady = false; // dedupe: send map_ready once per (re)connect

  // Tell the server the map is ready. `window.Shiny` exists early but `Shiny.setInputValue`
  // is only bound once Shiny finishes connecting, and the map 'load' event can fire before
  // that. So retry until setInputValue is available, then send once (event priority).
  // `sentReady` is reset on (re)connect so a new session re-pushes colors.
  function signalMapReady() {
    if (!mapLoaded || sentReady) return;
    if (window.Shiny && Shiny.setInputValue) {
      sentReady = true;
      Shiny.setInputValue("map_ready", true, { priority: "event" });
      return;
    }
    if (readyTries++ < 80) {
      setTimeout(signalMapReady, 150); // ~12s of retries
    }
  }

  function buildStyle() {
    var basemap = window.SACS_MAP_BASEMAP || "carto-positron";
    if (basemap === "carto-positron") {
      return {
        version: 8,
        sources: {
          carto: {
            type: "raster",
            tiles: [
              "https://a.basemaps.cartocdn.com/light_all/{z}/{x}/{y}.png",
              "https://b.basemaps.cartocdn.com/light_all/{z}/{x}/{y}.png",
              "https://c.basemaps.cartocdn.com/light_all/{z}/{x}/{y}.png",
            ],
            tileSize: 256,
            attribution: "© OpenStreetMap, © CARTO",
          },
        },
        layers: [{ id: "carto", type: "raster", source: "carto" }],
      };
    }
    // Plain background (fully offline, no external tiles).
    return {
      version: 8,
      sources: {},
      layers: [{ id: "background", type: "background", paint: { "background-color": "#F8FAFC" } }],
    };
  }

  function buildMap(container) {
    if (!theProtocol) {
      theProtocol = new pmtiles.Protocol();
      maplibregl.addProtocol("pmtiles", theProtocol.tile);
    }

    var map = new maplibregl.Map({
      container: container,
      style: buildStyle(),
      center: [-54.0, -15.0],
      zoom: 3.35,
      attributionControl: { compact: true },
    });
    map.addControl(new maplibregl.NavigationControl({ showCompass: false }), "top-right");

    map.on("load", function () {
      var pmtilesUrl = window.SACS_PMTILES_URL || "geo/municipios.pmtiles";

      map.addSource(SOURCE_ID, {
        type: "vector",
        url: "pmtiles://" + pmtilesUrl,
        promoteId: { municipios: PROMOTE_KEY },
      });

      map.addLayer({
        id: FILL_LAYER,
        type: "fill",
        source: SOURCE_ID,
        "source-layer": SOURCE_LAYER,
        paint: {
          "fill-color": ["coalesce", ["feature-state", "color"], DEFAULT_FILL],
          "fill-opacity": 0.85,
        },
      });

      map.addLayer({
        id: LINE_LAYER,
        type: "line",
        source: SOURCE_ID,
        "source-layer": SOURCE_LAYER,
        paint: { "line-color": "#FFFFFF", "line-width": 0.4 },
      });

      var popup = new maplibregl.Popup({ closeButton: false, closeOnClick: false });
      map.on("mousemove", FILL_LAYER, function (e) {
        map.getCanvas().style.cursor = "pointer";
        var f = e.features && e.features[0];
        if (!f) {
          popup.remove();
          return;
        }
        var p = f.properties || {};
        var nome = p.nome != null ? p.nome : "-";
        var uf = p.uf_sigla != null ? p.uf_sigla : "-";
        popup
          .setLngLat(e.lngLat)
          .setHTML("<strong>" + String(nome) + "</strong><br>UF: " + String(uf))
          .addTo(map);
      });
      map.on("mouseleave", FILL_LAYER, function () {
        map.getCanvas().style.cursor = "";
        popup.remove();
      });

      map.on("click", FILL_LAYER, function (e) {
        var f = e.features && e.features[0];
        if (!f) return;
        var p = f.properties || {};
        var code = p[PROMOTE_KEY] != null ? p[PROMOTE_KEY] : f.id;
        if (code == null) return;
        if (window.Shiny && Shiny.setInputValue) {
          Shiny.setInputValue("map_clicked_code", String(code), { priority: "event" });
        }
      });

      map.resize();
      try {
        var ro = new ResizeObserver(function () {
          map.resize();
        });
        ro.observe(container);
      } catch (err) {
        /* ResizeObserver unsupported: ignore */
      }

      mapLoaded = true;
      signalMapReady();
    });

    return map;
  }

  function applyColors(colors) {
    // setFeatureState needs the source to exist (and the style loaded); defer otherwise.
    if (!theMap || !theMap.isStyleLoaded() || !theMap.getSource(SOURCE_ID)) {
      if (theMap) {
        theMap.once("idle", function () {
          applyColors(colors);
        });
      }
      return;
    }
    colors = colors || {};
    var nextCodes = Object.create(null);

    Object.keys(colors).forEach(function (rawCode) {
      var code = String(rawCode);
      nextCodes[code] = true;
      theMap.setFeatureState(
        { source: SOURCE_ID, sourceLayer: SOURCE_LAYER, id: code },
        { color: colors[rawCode] }
      );
    });

    Object.keys(coloredCodes).forEach(function (code) {
      if (!nextCodes[code]) {
        theMap.removeFeatureState(
          { source: SOURCE_ID, sourceLayer: SOURCE_LAYER, id: String(code) },
          "color"
        );
      }
    });

    coloredCodes = nextCodes;
  }

  function init() {
    var container = document.getElementById(CONTAINER_ID);
    if (!container) {
      // Engine is not maplibre on this page, or div not present yet.
      return;
    }
    if (typeof maplibregl === "undefined" || typeof pmtiles === "undefined") {
      console.warn("[sacs_map] maplibregl/pmtiles globals missing; check script order.");
      return;
    }
    if (theMap) return;
    theMap = buildMap(container);
    window.sacsMap = theMap; // debug/integration hook

    if (window.Shiny && Shiny.addCustomMessageHandler) {
      Shiny.addCustomMessageHandler("sacs-map-colors", function (msg) {
        applyColors(msg && msg.colors ? msg.colors : {});
      });
    }
  }

  function whenReady() {
    if (document.readyState === "loading") {
      document.addEventListener("DOMContentLoaded", init, { once: true });
    } else {
      init();
    }
  }

  // Attach the connect listener UNCONDITIONALLY (harmless if Shiny never connects), so a
  // websocket (re)connect always re-initializes the map and re-signals readiness — even if
  // this script happened to run before Shiny core defined window.Shiny.
  document.addEventListener("shiny:connected", function () {
    whenReady();
    sentReady = false; // (re)connect: let the (new) session receive map_ready again
    readyTries = 0;
    signalMapReady();
  });
  whenReady(); // safety net if shiny:connected already fired / no Shiny (static)
})();
