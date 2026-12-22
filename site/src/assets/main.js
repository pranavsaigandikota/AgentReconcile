(() => {
  const reduced = matchMedia("(prefers-reduced-motion: reduce)").matches;

  const nav = document.querySelector(".nav");
  const onScroll = () => nav.classList.toggle("is-scrolled", scrollY > 8);
  addEventListener("scroll", onScroll, { passive: true });
  onScroll();

  const io = new IntersectionObserver(
    (entries) => {
      for (const e of entries) {
        if (!e.isIntersecting) continue;
        e.target.classList.add("is-in");
        io.unobserve(e.target);
      }
    },
    { rootMargin: "0px 0px -8% 0px" },
  );
  document.querySelectorAll(".reveal").forEach((n) => io.observe(n));

  // Product shot settles from a slight tilt as it scrolls into view.
  const shot = document.querySelector(".shot");
  if (shot && !reduced) {
    const tilt = () => {
      const p = Math.min(1, Math.max(0, shot.getBoundingClientRect().top / innerHeight));
      shot.style.transform = `perspective(1600px) rotateX(${p * 12}deg) scale(${1 - p * 0.04})`;
    };
    addEventListener("scroll", tilt, { passive: true });
    tilt();
  }

  document.querySelectorAll(".copy").forEach((btn) => {
    btn.addEventListener("click", async () => {
      await navigator.clipboard.writeText(btn.nextElementSibling.textContent.trim());
      btn.textContent = "Copied";
      setTimeout(() => (btn.textContent = "Copy"), 1600);
    });
  });
})();
