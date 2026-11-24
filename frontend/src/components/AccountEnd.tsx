import { Chip } from './ui';

/**
 * An account's optional end date (users.expires_at,
 * docs/design/regional-operations.md): support accounts that stop working on
 * their own. The form picks a calendar day; the account works through the end
 * of that day, local time.
 */

const pad = (n: number) => String(n).padStart(2, '0');

/** expires_at from the server -> YYYY-MM-DD in local time, for <input type="date">. */
export function endDateInput(iso: string | null | undefined): string {
    if (!iso) return '';
    const d = new Date(iso);
    if (Number.isNaN(d.getTime())) return '';
    return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}`;
}

/** YYYY-MM-DD from the form -> the end of that local day as ISO, or null. */
export function endDateToIso(day: string): string | null {
    if (!/^\d{4}-\d{2}-\d{2}$/.test(day)) return null;
    const d = new Date(`${day}T23:59:59`);
    return Number.isNaN(d.getTime()) ? null : d.toISOString();
}

/** "Ends Dec 1, 2026" or "Ended", or nothing when no end date is set. */
export function AccountEndChip({ expiresAt, now = new Date() }: { expiresAt: string | null | undefined; now?: Date }) {
    if (!expiresAt) return null;
    const d = new Date(expiresAt);
    if (Number.isNaN(d.getTime())) return null;
    if (d.getTime() <= now.getTime()) return <Chip tone="danger" size="xs">Ended</Chip>;
    const label = d.toLocaleDateString(undefined, { month: 'short', day: 'numeric', year: 'numeric' });
    return <Chip tone="warning" size="xs">Ends {label}</Chip>;
}
