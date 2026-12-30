/// <reference path="./node-shim.d.ts" />
import assert from 'node:assert/strict';
import test from 'node:test';

import { needsTyping, sidMatches } from '../../src/agentctl_core/web/static/actions/kill-logic.js';

const card = { sid: 'abcde', key: 'claude-fx03', ref: 'box1/claude-fx03', word: 'working' };

test('the sid, key or ref confirms, however it is typed', () => {
  for (const typed of ['abcde', ' ABCDE ', 'claude-fx03', 'box1/claude-fx03']) {
    assert.ok(sidMatches(typed, card), typed);
  }
});

test('nothing else does', () => {
  for (const typed of ['', '   ', 'abcd', 'fghij', 'box2/claude-fx03', undefined]) {
    assert.ok(!sidMatches(typed, card), String(typed));
  }
});

test('a quiet agent needs no typing', () => {
  for (const word of ['done', 'idle', 'dead']) assert.equal(needsTyping({ word }), false);
  for (const word of ['working', 'needs_permission', 'limited', 'error']) {
    assert.equal(needsTyping({ word }), true);
  }
});
