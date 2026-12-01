/* The menu button on small screens: opens and closes the page links. No inline script: the content security policy
   allows scripts from the dashboard itself only. Without this file the links simply show, wrapped, at every width. */
(function () {
  document.documentElement.classList.add("js");
  function ready() {
    var button = document.getElementById("menu"), links = document.getElementById("links");
    if (!button || !links) return;
    function set(open) {
      links.classList.toggle("open", open);
      button.setAttribute("aria-expanded", open ? "true" : "false");
      button.setAttribute("aria-label", open ? "Close the menu" : "Open the menu");
    }
    button.addEventListener("click", function () { set(button.getAttribute("aria-expanded") !== "true"); });
    document.addEventListener("keydown", function (e) {
      if (e.key === "Escape" && button.getAttribute("aria-expanded") === "true") { set(false); button.focus(); }
    });
  }
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", ready); else ready();
})();
