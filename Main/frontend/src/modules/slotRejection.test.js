import { describe, expect, test } from 'bun:test';
import { slotRejectionMessage } from './slotRejection.js';

describe('slotRejectionMessage', () => {
    test('daily budget 429 names the UTC reset', () => {
        expect(slotRejectionMessage(429, { error: 'daily_budget' })).toContain('00:00 UTC');
    });

    test('concurrency 503 says busy', () => {
        expect(slotRejectionMessage(503, { error: 'busy' })).toContain('busy');
    });

    test('other failures fall through to the generic message', () => {
        expect(slotRejectionMessage(429, { error: 'rate_limited' })).toBeNull();
        expect(slotRejectionMessage(500, null)).toBeNull();
        expect(slotRejectionMessage(503, { error: { message: 'x' } })).toBeNull();
    });
});
