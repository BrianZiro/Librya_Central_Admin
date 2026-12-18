(() => {
  const sidebar = document.getElementById("sidebar");
  if (!sidebar) return;

  const closeSidebar = () => sidebar.classList.remove("open");

  sidebar.querySelectorAll("a").forEach((link) => {
    link.addEventListener("click", closeSidebar);
  });

  document.addEventListener("keydown", (event) => {
    if (event.key === "Escape") closeSidebar();
  });

  document.addEventListener("click", (event) => {
    if (
      window.matchMedia("(max-width: 900px)").matches &&
      sidebar.classList.contains("open") &&
      !sidebar.contains(event.target) &&
      !event.target.closest(".menu-btn")
    ) {
      closeSidebar();
    }
  });
})();
