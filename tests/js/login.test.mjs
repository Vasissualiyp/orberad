/// <reference path="./node-shim.d.ts" />
import assert from 'node:assert/strict';
import test from 'node:test';

const root = '../../src/agentctl_core/web/static/login';
const common = await import(`${root}/common.js`);
const main = await import(`${root}/main.js`);
const webauthn = await import(`${root}/webauthn.js`);

const HOME = '/app/agents';

test('next leads only to a page of this app', () => {
  for (const good of ['/app/agents', '/app/devices', '/app/agents/box1/abc?x=1#y']) {
    assert.equal(main.safeNext(good), good);
  }
  const bad = [
    '//evil.example',
    'https://evil.example/app/x',
    'javascript:alert(1)',
    '/app/../login',
    '/app/%2e%2e/login',
    '/app/./x',
    '/app/a//b',
    '/app/a\\..\\b',
    '/app/\t/x',
    '/app/x\n',
    '/login',
    '/apps',
    'app/agents',
    `/app/${'a'.repeat(300)}`,
    '',
    null,
    undefined,
    7,
  ];
  for (const value of bad) assert.equal(main.safeNext(value), HOME, String(value));
});

test('codes are shown in two groups of four', () => {
  assert.equal(main.formatCode('abcd efgh'), 'ABCD-EFGH');
  assert.equal(main.formatCode('abc'), 'ABC');
  assert.equal(main.formatCode('abcd-efgh-ij'), 'ABCD-EFGH');
});

test('a code is read from its own fragment only', () => {
  assert.equal(main.fragmentCode('#pair=abcdefgh'), 'ABCD-EFGH');
  assert.equal(main.fragmentCode('#setup=abcdefgh'), '');
  assert.equal(main.fragmentCode('#setup=abcdefgh', 'setup'), 'ABCD-EFGH');
  assert.equal(main.fragmentCode('#x#pair=abcdefgh'), '');
});

test('refusals say one thing, and waiting says how long', () => {
  const of = (status, message = '', wait = 0) => new common.Failure(status, '', message, wait);
  assert.equal(common.explain(of(403, 'why'), 'no'), 'no');
  assert.equal(common.explain(of(429, '', 7), 'no'), 'Too many tries. Wait 7 s and try again.');
  assert.match(common.explain(of(429, 'too many requests, retry in 12 s'), 'no'), /Wait 12 s/);
  assert.match(common.explain(of(429), 'no'), /Wait 60 s/);
  assert.match(common.explain(of(0), 'no'), /could not be reached/);
  assert.equal(
    common.explain(of(400, 'Use at least 12 characters.'), 'no'),
    'Use at least 12 characters.',
  );
  assert.match(common.explain(of(500), 'no'), /\(500\)/);
});

test('time left and secrets are written for reading', () => {
  assert.equal(common.clock(247), '4:07');
  assert.equal(common.clock(-3), '0:00');
  assert.equal(common.grouped('ABCDEFGHIJ'), 'ABCD EFGH IJ');
});

test('base64url round-trips without padding', () => {
  for (let length = 0; length < 70; length += 1) {
    const bytes = Uint8Array.from({ length }, (_, i) => (i * 37 + 251) % 256);
    const text = webauthn.bytesToB64url(bytes);
    assert.doesNotMatch(text, /[+/=]/);
    assert.deepEqual(webauthn.b64urlToBytes(text), bytes);
  }
  assert.equal(webauthn.bytesToB64url(Uint8Array.of(251, 255)), '-_8');
});

const bytes = (value) => webauthn.bytesToB64url(value);
const id = bytes(Uint8Array.of(1, 2, 3));

test('options from the server become what the browser takes', () => {
  const created = webauthn.creationOptions({
    publicKey: {
      challenge: id,
      user: { id, name: 'owner' },
      excludeCredentials: [{ type: 'public-key', id }],
    },
  });
  assert.deepEqual(created.publicKey.challenge, Uint8Array.of(1, 2, 3));
  assert.deepEqual(created.publicKey.user.id, Uint8Array.of(1, 2, 3));
  assert.deepEqual(created.publicKey.excludeCredentials[0].id, Uint8Array.of(1, 2, 3));
  const asked = webauthn.requestOptions({ challenge: id, rpId: 'localhost' });
  assert.deepEqual(asked.publicKey.challenge, Uint8Array.of(1, 2, 3));
  assert.equal(asked.publicKey.allowCredentials, undefined);
});

test('a credential becomes JSON with base64url fields', () => {
  const buffer = Uint8Array.of(1, 2, 3).buffer;
  const json = webauthn.credentialJson({
    id,
    rawId: buffer,
    type: 'public-key',
    response: {
      clientDataJSON: buffer,
      attestationObject: buffer,
      getTransports: () => ['internal'],
    },
    getClientExtensionResults: () => ({}),
  });
  assert.deepEqual(json, {
    id,
    rawId: id,
    type: 'public-key',
    response: { clientDataJSON: id, attestationObject: id, transports: ['internal'] },
    clientExtensionResults: {},
  });
  const signed = webauthn.credentialJson({
    id,
    rawId: buffer,
    type: 'public-key',
    response: {
      clientDataJSON: buffer,
      authenticatorData: buffer,
      signature: buffer,
      userHandle: null,
    },
  });
  assert.deepEqual(Object.keys(signed.response), [
    'clientDataJSON',
    'authenticatorData',
    'signature',
  ]);
});

test('without the browser feature there are no passkeys', () => {
  assert.equal(webauthn.available(), false);
});

test('the setup countdown never shows more than the whole time', () => {
  const until = '2026-12-26T12:15:00.000Z';
  // the Date header said 12:00:00 when it was 12:00:00.9: 900.9 s would show as 15:01
  assert.equal(
    common.clock(common.remaining(until, Date.parse('2026-12-26T11:59:59.100Z'), 900)),
    '15:00',
  );
  assert.equal(
    common.clock(common.remaining(until, Date.parse('2026-12-26T12:10:00Z'), 900)),
    '5:00',
  );
  assert.equal(common.remaining(until, Date.parse('2026-12-26T12:16:00Z'), 900), -60);
});
