// User-facing text for a backend agent-slot rejection (api/agent_budget.py).
// Returns null for any other failure so callers keep their generic message.
// Fixed strings only: server-supplied text is never rendered.

function slotRejectionMessage(status, body) {
    const code = body && typeof body.error === 'string' ? body.error : null;
    if (status === 429 && code === 'daily_budget') {
        return 'Daily agent run limit reached. It resets at 00:00 UTC.';
    }
    if (status === 503 && code === 'busy') {
        return 'FinSearch is busy right now. Please try again in a moment.';
    }
    return null;
}

export { slotRejectionMessage };
