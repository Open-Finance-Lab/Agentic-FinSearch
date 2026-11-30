// User-facing text for a backend rejection: agent slot (api/agent_budget.py)
// or the API rate limiter.
// Returns null for any other failure so callers keep their generic message.
// Fixed strings only: server-supplied text is never rendered.

function slotRejectionMessage(status, body) {
    const code = body && typeof body.error === 'string' ? body.error : null;
    if (status === 429 && code === 'daily_budget') {
        return 'Daily agent run limit reached. It resets at 00:00 UTC.';
    }
    if (status === 429 && code === 'daily_capacity') {
        return 'FinSearch has reached its daily capacity. It resets at 00:00 UTC.';
    }
    if (status === 503 && code === 'busy') {
        return 'FinSearch is busy right now. Please try again in a moment.';
    }
    if (status === 503 && code === 'agents_disabled') {
        return 'Agent runs are temporarily disabled.';
    }
    if (status === 429 && code === 'rate_limited') {
        return 'Too many requests. Please wait a bit and try again.';
    }
    return null;
}

export { slotRejectionMessage };
