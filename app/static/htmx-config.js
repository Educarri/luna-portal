// Endurecimiento de htmx (CSP sin 'unsafe-eval').
document.addEventListener("DOMContentLoaded", function () {
  if (window.htmx) {
    htmx.config.allowEval = false;
    htmx.config.allowScriptTags = false;
    htmx.config.includeIndicatorStyles = false;
  }
});
