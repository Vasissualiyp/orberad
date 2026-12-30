// The only place where markup is parsed. It takes nothing but HTML made by the server renderer,
// which escapes every character of agent text.

/** @param {Element} el @param {string} serverHtml */
export function setHtml(el, serverHtml) {
  el.innerHTML = serverHtml;
}
