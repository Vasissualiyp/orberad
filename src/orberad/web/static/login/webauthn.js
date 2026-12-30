// The browser side of passkeys: between the server's JSON and what navigator.credentials takes.

/** @param {string} text base64url @returns {Uint8Array} */
export function b64urlToBytes(text) {
  const plain = text.replace(/-/g, '+').replace(/_/g, '/');
  const binary = atob(plain + '='.repeat((4 - (plain.length % 4)) % 4));
  return Uint8Array.from(binary, (c) => c.charCodeAt(0));
}

/** @param {ArrayBuffer|Uint8Array} bytes @returns {string} base64url */
export function bytesToB64url(bytes) {
  const view = bytes instanceof Uint8Array ? bytes : new Uint8Array(bytes);
  let binary = '';
  for (const byte of view) binary += String.fromCharCode(byte);
  return btoa(binary).replace(/\+/g, '-').replace(/\//g, '_').replace(/=+$/, '');
}

const withIds = (list) => list?.map((item) => ({ ...item, id: b64urlToBytes(item.id) }));

/** @param {any} json the server's creation options @returns {any} for credentials.create */
export function creationOptions(json) {
  const options = json.publicKey ?? json;
  return {
    publicKey: {
      ...options,
      challenge: b64urlToBytes(options.challenge),
      user: { ...options.user, id: b64urlToBytes(options.user.id) },
      excludeCredentials: withIds(options.excludeCredentials),
    },
  };
}

/** @param {any} json the server's request options @returns {any} for credentials.get */
export function requestOptions(json) {
  const options = json.publicKey ?? json;
  return {
    publicKey: {
      ...options,
      challenge: b64urlToBytes(options.challenge),
      allowCredentials: withIds(options.allowCredentials),
    },
  };
}

/** @param {any} credential from the browser @returns {any} what the server takes */
export function credentialJson(credential) {
  const response = {};
  const names = ['clientDataJSON', 'attestationObject', 'authenticatorData', 'signature'];
  for (const name of [...names, 'userHandle']) {
    const value = credential.response[name];
    if (value) response[name] = bytesToB64url(value);
  }
  const transports = credential.response.getTransports?.();
  if (transports) response.transports = transports;
  return {
    id: credential.id,
    rawId: bytesToB64url(credential.rawId),
    type: credential.type,
    response,
    clientExtensionResults: credential.getClientExtensionResults?.() ?? {},
  };
}

/** Whether this browser can use passkeys here. */
export function available() {
  return typeof globalThis.PublicKeyCredential === 'function' && !!navigator.credentials;
}

/**
 * Ask the browser for a passkey of this site.
 * @param {(path: string, body: object) => Promise<any>} send
 * @param {string} begin the path that starts the ceremony @param {object} body its body
 * @returns {Promise<{attempt: string, credential: any}>}
 */
export async function assertion(send, begin, body = {}) {
  const options = await send(begin, body);
  const credential = await navigator.credentials.get(requestOptions(options));
  return { attempt: options.attempt, credential: credentialJson(credential) };
}

/** Add a passkey: the two calls of an enrolment around the browser's own dialog. */
export async function addPasskey(send, label) {
  const options = await send('/api/login/passkey/enrol/begin', { label });
  const credential = await navigator.credentials.create(creationOptions(options));
  return send('/api/login/passkey/enrol', {
    attempt: options.attempt,
    credential: credentialJson(credential),
    label,
  });
}
