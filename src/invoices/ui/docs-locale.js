(() => {
  // Restrict translations to viewer controls. Descriptions and examples are API data.
  const labels = new Map([
    ["Authorize", "Autorisieren"],
    ["Logout", "Abmelden"],
    ["Close", "Schließen"],
    ["Available authorizations", "Verfügbare Autorisierungen"],
    ["Value:", "Wert:"],
    ["Try it out", "Ausprobieren"],
    ["Cancel", "Abbrechen"],
    ["Reset", "Zurücksetzen"],
    ["Execute", "Ausführen"],
    ["Clear", "Leeren"],
    ["Parameters", "Parameter"],
    ["Request body", "Anfragetext"],
    ["Responses", "Antworten"],
    ["Callbacks", "Rückrufe"],
    ["Description", "Beschreibung"],
    ["Media type", "Medientyp"],
    ["Request URL", "Anfrage-URL"],
    ["Server response", "Serverantwort"],
    ["Response body", "Antworttext"],
    ["Response headers", "Antwort-Header"],
    ["Request duration", "Anfragedauer"],
    ["Example Value", "Beispielwert"],
    ["Edit Value", "Wert bearbeiten"],
    ["Schemas", "Schemata"],
    ["Models", "Modelle"],
    ["Request samples", "Anfragebeispiele"],
    ["Response samples", "Antwortbeispiele"],
    ["Callback responses", "Rückrufantworten"],
    ["Download", "Herunterladen"],
    ["Copy", "Kopieren"],
    ["Expand all", "Alle erweitern"],
    ["Collapse all", "Alle reduzieren"],
    ["Download OpenAPI specification", "OpenAPI-Spezifikation herunterladen"],
    ["Download OpenAPI specification:", "OpenAPI-Spezifikation herunterladen:"],
    ["No results found", "Keine Ergebnisse gefunden"]
  ]);

  const controls = [
    ".swagger-ui .btn.authorize",
    ".swagger-ui .btn.authorize > span",
    ".swagger-ui .btn.try-out__btn",
    ".swagger-ui .btn.execute",
    ".swagger-ui .btn.btn-clear",
    ".swagger-ui .btn.modal-btn",
    ".swagger-ui .modal-ux-header > h3",
    ".swagger-ui label[for='api_key_value']",
    ".swagger-ui .opblock .tab-header .opblock-title",
    ".swagger-ui .opblock .tab-header .opblock-title > span",
    ".swagger-ui .opblock .opblock-section-header > h4",
    ".swagger-ui .opblock .responses-header > .col_header",
    ".swagger-ui .opblock .parameters > thead .col_header",
    ".swagger-ui .opblock .responses-inner h4",
    ".swagger-ui .opblock .responses-inner h5",
    ".swagger-ui .opblock .request-url > h4",
    ".swagger-ui .opblock .curl-command > h4",
    ".swagger-ui .response-control-media-type__title",
    ".swagger-ui .tablinks[data-name='example']",
    ".swagger-ui .tablinks[data-name='model']",
    ".swagger-ui .models-control > span",
    ".redoc-wrap .api-info > p",
    ".redoc-wrap .api-info > p > a[download]",
    ".redoc-wrap .api-content h3",
    ".redoc-wrap .api-content button",
    ".redoc-wrap [data-role='search:results']"
  ].join(", ");

  const dataAreas = "pre, code, textarea, input, select, option, [contenteditable], " +
    ".redoc-markdown, .redoc-json, .renderedMarkdown, .highlight-code";

  const redocLabels = new Set([
    "Responses", "Callback responses", "Request samples", "Response samples",
    "Download", "Download OpenAPI specification", "Download OpenAPI specification:",
    "Copy", "Expand all", "Collapse all",
    "No results found"
  ]);

  const attributes = [
    [".swagger-ui .filter input", "placeholder", "Filter by tag", "Nach Schlagwort filtern"],
    [".redoc-wrap .search-input", "placeholder", "Search...", "Suchen …"],
    [".redoc-wrap .search-input", "aria-label", "Search", "Suchen"],
    [".swagger-ui .modal-btn", "aria-label", "Apply credentials", "Zugangsdaten anwenden"],
    [".swagger-ui .modal-btn", "aria-label", "Remove authorization", "Autorisierung entfernen"],
    [".swagger-ui .close-modal", "aria-label", "Close", "Schließen"],
    [".swagger-ui .body-param-content-type", "aria-label", "Request content type", "Anfrage-Medientyp"],
    [".swagger-ui .execute-content-type", "aria-label", "Response content type", "Antwort-Medientyp"]
  ];

  // Swagger renders the required marker in a CSS pseudo-element.
  const styles = document.createElement("style");
  styles.textContent = '.swagger-ui .parameter__name.required::after { content: "erforderlich"; }';
  document.head.append(styles);

  function translateText(element) {
    if (element.closest(dataAreas)) return;
    for (const node of element.childNodes) {
      if (node.nodeType !== Node.TEXT_NODE) continue;
      const label = node.data.trim();
      if (element.closest(".redoc-wrap") && !redocLabels.has(label)) continue;
      const translation = labels.get(label);
      if (translation && translation !== label) node.data = node.data.replace(label, translation);
    }
  }

  function translateControls() {
    document.querySelectorAll(controls).forEach(translateText);
    for (const [selector, attribute, original, translation] of attributes) {
      document.querySelectorAll(selector).forEach(element => {
        if (element.getAttribute(attribute) === original) element.setAttribute(attribute, translation);
      });
    }
  }

  // Viewers render controls asynchronously and replace them when an operation is opened.
  let pending = false;
  const observer = new MutationObserver(() => {
    if (pending) return;
    pending = true;
    requestAnimationFrame(() => {
      pending = false;
      translateControls();
    });
  });
  observer.observe(document.documentElement, {
    childList: true,
    subtree: true,
    characterData: true,
    attributes: true,
    attributeFilter: ["aria-label", "placeholder"]
  });
  translateControls();
})();
