// Swap <img class="replace-animated"> for the same SVG inline, so its
// animations can run. Without JavaScript, or if the fetch fails, the img stays.
// The animations wait (begin="indefinite") until the pointer enters the logo.

async function inlineSvg(img) {
  if (img.dataset.inlining) return;
  img.dataset.inlining = "1";
  try {
    const response = await fetch(img.src);
    if (!response.ok) return;
    const text = await response.text();
    const doc = new DOMParser().parseFromString(text, "image/svg+xml");
    const svg = document.importNode(doc.documentElement, true);
    svg.setAttribute("class", img.className.replace("replace-animated", "").trim());
    svg.removeAttribute("id"); // the page heading already has id="omnitax"
    svg.setAttribute("role", "img");
    svg.setAttribute("aria-label", img.alt);
    img.replaceWith(svg);
  } catch (error) {
    console.warn("omnitax logo: keeping the static image", error);
  }
}

function inlineAll() {
  document.querySelectorAll("img.replace-animated").forEach(inlineSvg);
}

// Instant navigation swaps page content without a reload, so look again on changes.
new MutationObserver(inlineAll).observe(document.body, { childList: true, subtree: true });
inlineAll();

// Hovering the logo or the page's "omnitax" heading plays the logo animation.
document.addEventListener("mouseover", (event) => {
  const trigger = event.target.closest?.(".omnitax-hero-logo, h1#omnitax");
  const logo = document.querySelector(".omnitax-hero-logo");
  if (!trigger || !logo || trigger.contains(event.relatedTarget)) return;
  logo.querySelectorAll("animate, animateTransform").forEach((a) => a.beginElement());
});
