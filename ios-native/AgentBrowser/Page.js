// Executed in the active tab's isolated world. Never pass the model token here.
function pageAction(origin, action) {
  if (location.protocol !== "https:" || location.origin !== origin)
    return {error: "The site changed. Return to the original site to continue."};
  const visible = el => el.getClientRects().length && getComputedStyle(el).visibility !== "hidden";
  if (/\/(ap|login|signin|sign-in|auth|checkout|payment|captcha)(\/|$)/i.test(location.pathname)
      || [...document.querySelectorAll('input[type=password],input[autocomplete*="one-time-code"],input[autocomplete^="cc-"]')].some(visible)) {
    return {error: "Finish sign-in, verification or checkout directly in the browser, then run the task again."};
  }
  const nodes = [...document.querySelectorAll('a[href],button,[role="button"],input[type=search],input[name="field-keywords"],input[role=searchbox]')]
    .filter(el => visible(el) && !el.disabled && (el.tagName !== "INPUT" || ["text","search"].includes(el.type)));
  const label = el => (el.getAttribute("aria-label") || el.innerText || el.placeholder || el.title || el.querySelector("img")?.alt || "").trim().replace(/\s+/g," ").slice(0,110);
  const kind = el => el.tagName === "INPUT" ? "search" : el.tagName === "A" ? "link" : "button";
  if (!action) {
    // Keep DOM references in the isolated content world, never in page attributes.
    const refs = new Map();
    const controls = [];
    for (const el of nodes) {
      const name = label(el);
      if (!name && kind(el) !== "search") continue;
      const id = controls.length + 1;
      const item = {id, kind:kind(el), label:name || "Search"};
      refs.set(id, {el, name, href:el.href});
      controls.push(item);
      if (controls.length >= 160) break;
    }
    globalThis.__agentBrowserRefs = refs;
    return {title:document.title.slice(0,160), text:document.body.innerText.slice(0,6000), controls};
  }
  const ref = globalThis.__agentBrowserRefs?.get(action.id);
  if (!ref || !nodes.includes(ref.el) || ref.name !== label(ref.el) || ref.href !== ref.el.href)
    return {error:"The page changed. Run again to refresh the available actions."};
  const el = ref.el;
  if (action.type === "search" && kind(el) === "search" && el.form && new URL(el.form.action).origin === origin) {
    if (el.type !== "search" && el.name !== "field-keywords" && el.getAttribute("role") !== "searchbox")
      return {error:"Search control changed."};
    el.value = action.text;
    el.dispatchEvent(new Event("input", {bubbles:true}));
    el.form.requestSubmit();
  } else if (action.type === "click" && kind(el) !== "search") {
    if (kind(el) === "link" && (!el.href.startsWith(origin + "/") || (el.target && el.target !== "_self")))
      return {error:"Open this external link or new tab yourself."};
    el.click();
  } else return {error:"Unsupported action. Continue in the browser."};
  return {ok:true};
}
