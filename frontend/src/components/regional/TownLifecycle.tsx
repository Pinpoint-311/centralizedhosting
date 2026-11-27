import React, { useEffect, useState } from 'react';

import { api } from '../../services/api';
import type { RegionalHostingState, RegionalMember, RegionalTownInput } from '../../types';
import { Button, Modal, Input, Select, Chip, type ChipTone } from '../ui';
import { ErrorNote, errorText, formatDate } from './shared';

/**
 * Regional console > Members: the towns this host runs (set up, suspend,
 * resume, decommission). docs/design/regional-operations.md, Part 2.
 * The console only files requests; a second admin approves and the host
 * operator does the work.
 */

const HOSTING: Record<RegionalHostingState, { label: string; tone: ChipTone }> = {
    pending: { label: 'Setting up', tone: 'info' },
    provisioning: { label: 'Setting up', tone: 'info' },
    active: { label: 'Hosted', tone: 'success' },
    suspended: { label: 'Suspended', tone: 'warning' },
    decommissioned: { label: 'Retired', tone: 'neutral' },
    failed: { label: 'Failed', tone: 'danger' },
};

export function hostingLabel(state: RegionalHostingState | string): string {
    return HOSTING[state as RegionalHostingState]?.label ?? state;
}

export function HostingChip({ state }: { state: RegionalHostingState | string }) {
    const h = HOSTING[state as RegionalHostingState] ?? { label: state, tone: 'neutral' as ChipTone };
    return <Chip tone={h.tone}>{h.label}</Chip>;
}

/** `{slug}.example.org` + `lakemoor` -> `lakemoor.example.org`. Null when no template is set. */
export function townAddress(template: string | null | undefined, slug: string): string | null {
    const t = (template || '').trim();
    if (!t) return null;
    return t.split('{slug}').join(slug.trim() || '{slug}');
}

/** The machine word in an error body (`{error}` / `{code}` / a string detail). */
export function errorCode(err: unknown): string | null {
    const e = err as { detail?: unknown };
    const d = e?.detail as { error?: unknown; code?: unknown } | string | undefined;
    if (typeof d === 'string') return d;
    if (d && (d.error || d.code)) return String(d.error ?? d.code);
    return null;
}

const SLUG = /^[a-z0-9][a-z0-9_-]{0,40}$/;
const COLOR = /^#[0-9a-fA-F]{6}$/;
const EMAIL = /^[^\s@]+@[^\s@]+\.[^\s@]+$/;
const DEFAULT_COLOR = '#6366f1';

interface TownForm {
    from: string;
    display_name: string;
    slug: string;
    municipality: string;
    color: string;
    phone: string;
    admin_email: string;
}
const EMPTY: TownForm = { from: '', display_name: '', slug: '', municipality: '', color: DEFAULT_COLOR, phone: '', admin_email: '' };

/** Non-participating rows that are not already hosted can be converted. */
export const convertible = (m: RegionalMember) => m.kind === 'non_member' && !m.hosting;

export function NewTownModal({ isOpen, onClose, members, template, onCreated }: {
    isOpen: boolean;
    onClose: () => void;
    members: RegionalMember[];
    template: string | null | undefined;
    onCreated: (name: string) => void;
}) {
    const [form, setForm] = useState<TownForm>(EMPTY);
    const [error, setError] = useState<string | null>(null);
    const [saving, setSaving] = useState(false);

    useEffect(() => {
        if (isOpen) { setForm(EMPTY); setError(null); }
    }, [isOpen]);

    const set = <K extends keyof TownForm>(k: K, v: TownForm[K]) => setForm(f => ({ ...f, [k]: v }));

    const existing = members.filter(convertible).sort((a, b) => a.display_name.localeCompare(b.display_name));

    const pick = (id: string) => {
        const m = existing.find(x => String(x.id) === id);
        setForm(f => (m ? {
            ...f, from: id, display_name: m.display_name, slug: m.slug, municipality: m.municipality || '',
            phone: m.phone || '', color: COLOR.test(m.color) ? m.color : f.color,
        } : { ...f, from: '' }));
    };

    const slugError = form.slug && !SLUG.test(form.slug.trim()) ? 'Lowercase letters, digits, - or _' : undefined;
    const colorError = form.color && !COLOR.test(form.color.trim()) ? 'Use #rrggbb' : undefined;
    const emailError = form.admin_email.trim() && !EMAIL.test(form.admin_email.trim()) ? 'Not an email address' : undefined;
    const address = townAddress(template, form.slug);
    const ready = !!form.display_name.trim() && !!form.slug.trim() && !slugError && !colorError && !emailError && !!address;

    const submit = async (e: React.FormEvent) => {
        e.preventDefault();
        if (!ready) return;
        const t = (s: string) => s.trim() || null;
        const body: RegionalTownInput = {
            display_name: form.display_name.trim(),
            slug: form.slug.trim(),
            municipality: t(form.municipality),
            color: form.color.trim() || DEFAULT_COLOR,
            phone: t(form.phone),
            admin_email: t(form.admin_email),
        };
        if (form.from) body.from_member_id = Number(form.from);
        setSaving(true);
        setError(null);
        try {
            await api.createRegionalTown(body);
            onCreated(body.display_name);
        } catch (err) {
            const code = errorCode(err);
            setError(code === 'no_hostname_template' ? 'No town address set.'
                : code === 'slug_taken' ? 'ID already in use.'
                    : errorText(err, 'Could not request'));
        } finally {
            setSaving(false);
        }
    };

    return (
        <Modal isOpen={isOpen} onClose={onClose} title="New town" size="lg">
            <form onSubmit={submit} className="space-y-4" noValidate>
                <ErrorNote message={error} />
                <Select
                    label="Existing town"
                    value={form.from}
                    onChange={e => pick(e.target.value)}
                    options={[{ value: '', label: 'None (new)' }, ...existing.map(m => ({ value: String(m.id), label: m.display_name }))]}
                />
                <div className="grid grid-cols-1 sm:grid-cols-2 gap-4">
                    <Input label="Name" value={form.display_name} onChange={e => set('display_name', e.target.value)} required maxLength={200} />
                    <Input
                        label="ID"
                        value={form.slug}
                        onChange={e => set('slug', e.target.value)}
                        required
                        maxLength={41}
                        error={slugError}
                        className="font-mono"
                        autoComplete="off"
                    />
                </div>
                <Input label="Name in boundary data" value={form.municipality} onChange={e => set('municipality', e.target.value)} maxLength={200} />
                <div className="grid grid-cols-1 sm:grid-cols-[1fr_auto] gap-4 items-start">
                    <Input label="Colour" value={form.color} onChange={e => set('color', e.target.value)} error={colorError} className="font-mono" maxLength={7} />
                    <span
                        className="hidden sm:block mt-9 w-8 h-8 rounded-lg ring-1 ring-white/20"
                        style={{ backgroundColor: COLOR.test(form.color.trim()) ? form.color.trim() : DEFAULT_COLOR }}
                        aria-hidden="true"
                    />
                </div>
                <div className="grid grid-cols-1 sm:grid-cols-2 gap-4">
                    <Input label="Phone" type="tel" value={form.phone} onChange={e => set('phone', e.target.value)} maxLength={50} />
                    <Input label="Admin email" type="email" value={form.admin_email} onChange={e => set('admin_email', e.target.value)} error={emailError} maxLength={255} />
                </div>
                <div className="rounded-lg bg-white/5 border border-white/10 p-3 text-sm" data-testid="town-address">
                    {address ? (
                        <>
                            <span className="text-white/50">Address </span>
                            <span className="font-mono text-white break-all">{address}</span>
                        </>
                    ) : (
                        <span className="text-amber-200/90">
                            No town address set. <a href="#frontdoor" onClick={onClose} className="underline hover:text-white">Front door settings</a>
                        </span>
                    )}
                </div>
                <div className="flex justify-end gap-3 pt-4">
                    <Button variant="ghost" onClick={onClose}>Cancel</Button>
                    <Button type="submit" isLoading={saving} disabled={!ready}>Request</Button>
                </div>
            </form>
        </Modal>
    );
}

export function DecommissionModal({ member, archiveDays, onClose, onRequested }: {
    member: RegionalMember | null;
    archiveDays?: number | null;
    onClose: () => void;
    onRequested: (m: RegionalMember) => void;
}) {
    const [typed, setTyped] = useState('');
    const [error, setError] = useState<string | null>(null);
    const [saving, setSaving] = useState(false);

    useEffect(() => { setTyped(''); setError(null); }, [member]);

    const matches = !!member && typed === member.display_name;

    const submit = async (e: React.FormEvent) => {
        e.preventDefault();
        if (!member || !matches) return;
        setSaving(true);
        setError(null);
        try {
            await api.createRegionalOperation({ member_id: member.id, kind: 'decommission', confirm: typed });
            onRequested(member);
        } catch (err) {
            const code = errorCode(err);
            setError(code === 'confirm_mismatch' ? 'Name does not match.'
                : code === 'operation_open' ? `${member.display_name} already has an open operation.`
                    : errorText(err, 'Could not request'));
        } finally {
            setSaving(false);
        }
    };

    return (
        <Modal isOpen={!!member} onClose={onClose} title={member ? `Decommission ${member.display_name}` : 'Decommission'}>
            {member && (
                <form onSubmit={submit} className="space-y-4" noValidate>
                    <ErrorNote message={error} />
                    <p className="text-sm text-white/80">
                        {member.display_name} goes offline for good. An archive is kept{archiveDays ? ` for ${archiveDays} days` : ''}.
                    </p>
                    <Input
                        label={`Type ${member.display_name} to confirm`}
                        value={typed}
                        onChange={e => setTyped(e.target.value)}
                        autoComplete="off"
                        spellCheck={false}
                    />
                    <div className="flex justify-end gap-3 pt-2">
                        <Button variant="ghost" onClick={onClose}>Cancel</Button>
                        <Button type="submit" variant="danger" isLoading={saving} disabled={!matches}>Decommission</Button>
                    </div>
                </form>
            )}
        </Modal>
    );
}

/** "Archive kept until Mar 1, 2027" for a retired town. */
export function archiveNote(m: RegionalMember): string | null {
    const until = m.hosting?.archive?.kept_until;
    return until ? `Archive kept until ${formatDate(until) || until}` : null;
}
