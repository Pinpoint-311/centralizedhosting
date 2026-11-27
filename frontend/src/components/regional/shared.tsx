import React from 'react';
import { AlertTriangle, Loader2 } from 'lucide-react';

import type { RegionalOperationKind, RegionalOperationStatus } from '../../types';

/**
 * Small pieces the regional console tabs share. Built from the same classes
 * the existing admin tabs use (Users, Open311 keys), nothing new.
 */

/** The heading row every admin tab opens with. */
export function TabHeader({ title, subtitle, action }: { title: string; subtitle?: string; action?: React.ReactNode }) {
    return (
        <div className="flex flex-col sm:flex-row sm:items-center sm:justify-between gap-3">
            <div>
                <h1 className="text-xl sm:text-2xl font-bold text-white">{title}</h1>
                {subtitle && <p className="text-sm text-white/50 mt-1">{subtitle}</p>}
            </div>
            {action}
        </div>
    );
}

/** The glass panel the Users table sits in. */
export function Panel({ title, children, labelledBy }: { title?: string; children: React.ReactNode; labelledBy?: string }) {
    return (
        <section
            aria-labelledby={title ? labelledBy : undefined}
            className="rounded-2xl bg-white/[0.03] backdrop-blur-xl border border-white/10 overflow-hidden shadow-2xl"
        >
            {title && (
                <div className="px-4 md:px-6 py-4 border-b border-white/10 bg-gradient-to-r from-white/[0.05] to-transparent">
                    <h2 id={labelledBy} className="text-xs font-semibold text-white/50 uppercase tracking-wider">{title}</h2>
                </div>
            )}
            {children}
        </section>
    );
}

export function ErrorNote({ message }: { message: string | null }) {
    if (!message) return null;
    return (
        <div role="alert" className="flex items-start gap-2 rounded-lg border border-red-500/30 bg-red-500/10 p-3 text-sm text-red-300">
            <AlertTriangle className="w-4 h-4 mt-0.5 shrink-0" aria-hidden="true" />
            <span>{message}</span>
        </div>
    );
}

export function Loading({ label }: { label: string }) {
    return (
        <p className="px-4 md:px-6 py-6 text-sm text-white/50 flex items-center gap-2">
            <Loader2 className="w-4 h-4 animate-spin" aria-hidden="true" /> {label}
        </p>
    );
}

export function Empty({ label }: { label: string }) {
    return <p className="px-4 md:px-6 py-6 text-sm text-white/50">{label}</p>;
}

/** The icon buttons on a Users row. */
export const ROW_ICON_BUTTON = 'p-2 rounded-lg bg-white/[0.04] hover:bg-white/10 text-white/60 hover:text-white transition-colors';
export const ROW_DANGER_BUTTON = 'p-2 rounded-lg bg-white/[0.04] hover:bg-red-500/20 text-white/60 hover:text-red-400 transition-colors';

export function errorText(err: unknown, fallback: string): string {
    return err instanceof Error && err.message ? err.message : fallback;
}

/** "a, b, c" <-> ['a', 'b', 'c'] for the list fields. */
export function listToText(list: string[] | null | undefined): string {
    return (list || []).join(', ');
}
export function textToList(text: string): string[] {
    return text.split(',').map(s => s.trim()).filter(Boolean);
}

/** A date or datetime from the server as YYYY-MM-DD, for <input type="date">. */
export function toDateInput(value: string | null | undefined): string {
    return value ? value.slice(0, 10) : '';
}

export function formatDate(value: string | null | undefined): string {
    if (!value) return '';
    // A bare date is a calendar day: parse it as local, not as UTC midnight.
    const d = /^\d{4}-\d{2}-\d{2}$/.test(value) ? new Date(`${value}T00:00:00`) : new Date(value);
    if (Number.isNaN(d.getTime())) return '';
    return d.toLocaleDateString(undefined, { month: 'short', day: 'numeric', year: 'numeric' });
}

export const IN_PROGRESS: readonly RegionalOperationStatus[] = ['approved', 'running'];
export const OPEN: readonly RegionalOperationStatus[] = ['pending_approval', 'approved', 'running'];

/** "Upgrade Alder to v1.9.1" */
export function describeOperation(kind: RegionalOperationKind, member: string, tag?: string | null): string {
    switch (kind) {
        case 'upgrade': return `Upgrade ${member} to ${tag || 'a new release'}`;
        case 'rollback': return `Roll back ${member}`;
        case 'restart': return `Restart ${member}`;
        case 'recovery_link': return `Send ${member} a recovery link`;
        case 'provision': return `Set up ${member}`;
        case 'suspend': return `Suspend ${member}`;
        case 'resume': return `Resume ${member}`;
        case 'decommission': return `Decommission ${member}`;
        default: return `${kind} ${member}`;
    }
}
