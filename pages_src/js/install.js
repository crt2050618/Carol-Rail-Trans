(() => {
  if ("serviceWorker" in navigator && window.isSecureContext) {
    navigator.serviceWorker.register("./sw.js", {scope:"./",updateViaCache:"none"}).catch(() => {});
  }
  const install = document.createElement("button");
  install.className = "btn btn-secondary";
  install.textContent = "安装网页版";
  install.hidden = true;
  const guide = document.querySelector(".guide-lines");
  guide.querySelector("p").append(" ",install);
  window.addEventListener("beforeinstallprompt", e => {
    e.preventDefault();
    install.hidden = false;
    install.onclick = async () => {
      install.hidden = true;
      await e.prompt();
    };
  });
  if (location.hash === "#install") {
    document.querySelector('[data-tab="cloud"]').click();
    guide.scrollIntoView({block:"center"});
  }
})();
