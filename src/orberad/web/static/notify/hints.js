// What the notifications page says about the browser it runs in.

/**
 * How to allow notifications again once the browser blocks them for this site.
 * @param {string} ua the user agent @param {boolean} installed opened as an installed app
 */
export function unblockHint(ua, installed) {
  const phone = /Android|iP(hone|ad|od)/.test(ua);
  if (installed && phone) {
    return "To allow them again: the phone's settings, Notifications, then this app.";
  }
  if (/Firefox\//.test(ua)) {
    return 'To allow them again: the icon beside the address, then the blocked notifications.';
  }
  if (/Safari\//.test(ua) && !/Chrom(e|ium)\/|Edg\//.test(ua)) {
    return phone
      ? 'To allow them again: aA beside the address, Website Settings, then Notifications.'
      : 'To allow them again: Safari, Settings, Websites, then Notifications.';
  }
  return 'To allow them again: the icon beside the address, Site settings, then Notifications.';
}
