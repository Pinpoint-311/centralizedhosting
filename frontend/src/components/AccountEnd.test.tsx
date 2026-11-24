// @vitest-environment jsdom
import { describe, it, expect, afterEach } from 'vitest';
import { render, screen, cleanup } from '@testing-library/react';
import { AccountEndChip, endDateInput, endDateToIso } from './AccountEnd';

afterEach(cleanup);

describe('account end date', () => {
    it('round-trips a calendar day through the end of that local day', () => {
        const iso = endDateToIso('2026-12-01')!;
        const d = new Date(iso);
        expect([d.getFullYear(), d.getMonth(), d.getDate(), d.getHours(), d.getMinutes()]).toEqual([2026, 11, 1, 23, 59]);
        expect(endDateInput(iso)).toBe('2026-12-01');
    });

    it('treats an empty field as no end date', () => {
        expect(endDateToIso('')).toBeNull();
        expect(endDateInput(null)).toBe('');
        expect(endDateInput(undefined)).toBe('');
    });

    it('shows "Ends {date}" before the end and "Ended" after', () => {
        const now = new Date('2026-11-24T12:00:00');
        const { rerender } = render(<AccountEndChip expiresAt={new Date('2026-12-01T23:59:59').toISOString()} now={now} />);
        expect(screen.getByText(/^Ends /).textContent).toMatch(/Dec.*1.*2026/);
        rerender(<AccountEndChip expiresAt={new Date('2026-11-01T23:59:59').toISOString()} now={now} />);
        expect(screen.getByText('Ended')).toBeTruthy();
        rerender(<AccountEndChip expiresAt={null} now={now} />);
        expect(screen.queryByText(/End/)).toBeNull();
    });
});
