import { describe, expect, test } from 'bun:test';
import { slotRejectionMessage } from './slotRejection.js';

describe('slotRejectionMessage', () => {
    test('daily budget 429 names the UTC reset', () => {
        expect(slotRejectionMessage(429, { error: 'daily_budget' })).toContain('00:00 UTC');
    });

    test('global ceiling 429 is site capacity, not the user quota', () => {
        const msg = slotRejectionMessage(429, { error: 'daily_capacity' });
        expect(msg).toContain('capacity');
        expect(msg).not.toContain('limit reached');
    });

    test('concurrency 503 says busy', () => {
        expect(slotRejectionMessage(503, { error: 'busy' })).toContain('busy');
    });

    test('kill switch says disabled, not a reset time', () => {
        const msg = slotRejectionMessage(503, { error: 'agents_disabled' });
        expect(msg).toContain('disabled');
        expect(msg).not.toContain('UTC');
    });

    test('API rate limiter 429', () => {
        expect(slotRejectionMessage(429, { error: 'rate_limited' })).toContain('Too many requests');
    });

    test('other failures fall through to the generic message', () => {
        expect(slotRejectionMessage(429, { error: 'other' })).toBeNull();
        expect(slotRejectionMessage(500, null)).toBeNull();
        expect(slotRejectionMessage(503, { error: { message: 'x' } })).toBeNull();
    });
});
