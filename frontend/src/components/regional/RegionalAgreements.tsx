import React, { useCallback, useEffect, useRef, useState } from 'react';
import { Plus, Pencil, Trash2, Upload, FileText, X } from 'lucide-react';

import { api } from '../../services/api';
import type { RegionalAgreement, RegionalAgreementInput, RegionalAgreementStatus, RegionalMember } from '../../types';
import { Button, Modal, Input, Select, Textarea, Chip, type ChipTone } from '../ui';
import { useDialog } from '../DialogProvider';
import {
    TabHeader, Panel, ErrorNote, Loading, Empty, ROW_ICON_BUTTON, ROW_DANGER_BUTTON,
    errorText, formatDate, toDateInput,
} from './shared';

/** Regional console > Agreements: one row per agreement with a member. */

const STATUSES: { value: RegionalAgreementStatus; label: string; tone: ChipTone }[] = [
    { value: 'draft', label: 'Draft', tone: 'neutral' },
    { value: 'active', label: 'Active', tone: 'success' },
    { value: 'expired', label: 'Expired', tone: 'danger' },
    { value: 'ended', label: 'Ended', tone: 'neutral' },
];

const MAX_PDF_BYTES = 10 * 1024 * 1024;
const RENEWAL_WINDOW_DAYS = 60;

/** Renewal within the next 60 days (or already past) on a live agreement. */
export function renewalDue(a: Pick<RegionalAgreement, 'renews_on' | 'status'>, now: Date = new Date()): boolean {
    if (!a.renews_on || a.status === 'ended') return false;
    const d = new Date(`${toDateInput(a.renews_on)}T00:00:00`);
    if (Number.isNaN(d.getTime())) return false;
    return d.getTime() - now.getTime() <= RENEWAL_WINDOW_DAYS * 86_400_000;
}

interface Form {
    member_id: string;
    title: string;
    status: RegionalAgreementStatus;
    signed_on: string;
    renews_on: string;
    notes: string;
}
const EMPTY: Form = { member_id: '', title: '', status: 'draft', signed_on: '', renews_on: '', notes: '' };

export default function RegionalAgreements() {
    const dialog = useDialog();
    const [agreements, setAgreements] = useState<RegionalAgreement[]>([]);
    const [members, setMembers] = useState<RegionalMember[]>([]);
    const [loading, setLoading] = useState(true);
    const [error, setError] = useState<string | null>(null);
    const [busy, setBusy] = useState<number | null>(null);

    const [open, setOpen] = useState(false);
    const [editing, setEditing] = useState<RegionalAgreement | null>(null);
    const [form, setForm] = useState<Form>(EMPTY);
    const [formError, setFormError] = useState<string | null>(null);
    const [saving, setSaving] = useState(false);

    const fileRef = useRef<HTMLInputElement>(null);
    const uploadFor = useRef<RegionalAgreement | null>(null);

    const load = useCallback(async () => {
        setError(null);
        try {
            const [a, m] = await Promise.all([api.getRegionalAgreements(), api.getRegionalMembers()]);
            setAgreements(Array.isArray(a) ? a : []);
            setMembers(Array.isArray(m) ? m : []);
        } catch (err) {
            setError(errorText(err, 'Could not load agreements'));
        } finally {
            setLoading(false);
        }
    }, []);

    useEffect(() => { load(); }, [load]);

    const memberName = (a: RegionalAgreement) =>
        members.find(m => m.id === a.member_id)?.display_name || a.member_name || `#${a.member_id}`;

    const replace = (a: RegionalAgreement) =>
        setAgreements(prev => prev.some(x => x.id === a.id) ? prev.map(x => (x.id === a.id ? a : x)) : [...prev, a]);

    const set = <K extends keyof Form>(key: K, value: Form[K]) => setForm(p => ({ ...p, [key]: value }));

    const openAdd = () => {
        setEditing(null);
        setForm({ ...EMPTY, member_id: members[0] ? String(members[0].id) : '' });
        setFormError(null);
        setOpen(true);
    };
    const openEdit = (a: RegionalAgreement) => {
        setEditing(a);
        setForm({
            member_id: String(a.member_id), title: a.title, status: a.status,
            signed_on: toDateInput(a.signed_on), renews_on: toDateInput(a.renews_on), notes: a.notes || '',
        });
        setFormError(null);
        setOpen(true);
    };

    const save = async (e: React.FormEvent) => {
        e.preventDefault();
        if (!form.member_id || !form.title.trim()) return;
        setSaving(true);
        setFormError(null);
        const body: RegionalAgreementInput = {
            member_id: Number(form.member_id),
            title: form.title.trim(),
            status: form.status,
            signed_on: form.signed_on || null,
            renews_on: form.renews_on || null,
            notes: form.notes.trim() || null,
        };
        try {
            replace(editing ? await api.updateRegionalAgreement(editing.id, body) : await api.createRegionalAgreement(body));
            setOpen(false);
        } catch (err) {
            setFormError(errorText(err, 'Could not save'));
        } finally {
            setSaving(false);
        }
    };

    const remove = async (a: RegionalAgreement) => {
        const ok = await dialog.confirm({
            title: 'Delete agreement',
            message: `Delete "${a.title}"?`,
            variant: 'danger',
            confirmText: 'Delete',
        });
        if (!ok) return;
        setError(null);
        try {
            await api.deleteRegionalAgreement(a.id);
            setAgreements(prev => prev.filter(x => x.id !== a.id));
        } catch (err) {
            setError(errorText(err, 'Could not delete'));
        }
    };

    const pickFile = (a: RegionalAgreement) => {
        uploadFor.current = a;
        fileRef.current?.click();
    };

    const upload = async (file: File | undefined) => {
        const a = uploadFor.current;
        if (fileRef.current) fileRef.current.value = '';
        if (!file || !a) return;
        if (file.type !== 'application/pdf' && !file.name.toLowerCase().endsWith('.pdf')) {
            setError('PDF only');
            return;
        }
        if (file.size > MAX_PDF_BYTES) {
            setError('Larger than 10 MB');
            return;
        }
        setBusy(a.id);
        setError(null);
        try {
            const updated = await api.uploadRegionalAgreementDocument(a.id, file);
            replace(updated && typeof updated === 'object' && 'id' in updated
                ? updated
                : { ...a, has_document: true, document_name: file.name });
        } catch (err) {
            setError(errorText(err, 'Upload failed'));
        } finally {
            setBusy(null);
        }
    };

    const view = async (a: RegionalAgreement) => {
        // Opened before the fetch so a popup blocker sees the click.
        const win = window.open('', '_blank');
        setError(null);
        try {
            const blob = await api.getRegionalAgreementDocument(a.id);
            const url = URL.createObjectURL(blob.type ? blob : new Blob([blob], { type: 'application/pdf' }));
            if (win) win.location.href = url;
            else window.location.assign(url);
            setTimeout(() => URL.revokeObjectURL(url), 60_000);
        } catch (err) {
            win?.close();
            setError(errorText(err, 'Could not open the document'));
        }
    };

    const removeDocument = async (a: RegionalAgreement) => {
        const ok = await dialog.confirm({
            title: 'Remove PDF',
            message: `Remove the signed PDF from "${a.title}"?`,
            variant: 'danger',
            confirmText: 'Remove',
        });
        if (!ok) return;
        setBusy(a.id);
        setError(null);
        try {
            const updated = await api.deleteRegionalAgreementDocument(a.id);
            replace(updated && typeof updated === 'object' && 'id' in updated
                ? updated
                : { ...a, has_document: false, document_name: null });
        } catch (err) {
            setError(errorText(err, 'Could not remove the PDF'));
        } finally {
            setBusy(null);
        }
    };

    const statusOf = (s: RegionalAgreementStatus) => STATUSES.find(x => x.value === s) ?? { label: s, tone: 'neutral' as ChipTone };

    return (
        <div className="space-y-6">
            <TabHeader
                title="Agreements"
                action={
                    <Button
                        leftIcon={<Plus className="w-4 h-4" />}
                        onClick={openAdd}
                        disabled={members.length === 0}
                        className="w-full sm:w-auto bg-gradient-to-r from-primary-500 to-primary-600 hover:from-primary-400 hover:to-primary-500 shadow-lg shadow-primary-500/25"
                    >
                        Add agreement
                    </Button>
                }
            />

            <ErrorNote message={error} />

            <input
                ref={fileRef}
                type="file"
                accept="application/pdf,.pdf"
                className="hidden"
                tabIndex={-1}
                aria-hidden="true"
                data-testid="agreement-file-input"
                onChange={e => upload(e.target.files?.[0])}
            />

            <Panel>
                {loading ? (
                    <Loading label="Loading agreements…" />
                ) : agreements.length === 0 ? (
                    <Empty label="No agreements yet." />
                ) : (
                    <div className="overflow-x-auto">
                        <table className="w-full text-sm">
                            <caption className="sr-only">Agreements</caption>
                            <thead>
                                <tr className="text-left border-b border-white/10 bg-gradient-to-r from-white/[0.05] to-transparent">
                                    <th scope="col" className="px-4 md:px-6 py-3 text-xs font-semibold text-white/50 uppercase tracking-wider">Member</th>
                                    <th scope="col" className="px-2 py-3 text-xs font-semibold text-white/50 uppercase tracking-wider">Title</th>
                                    <th scope="col" className="px-2 py-3 text-xs font-semibold text-white/50 uppercase tracking-wider">Status</th>
                                    <th scope="col" className="px-2 py-3 text-xs font-semibold text-white/50 uppercase tracking-wider">Signed</th>
                                    <th scope="col" className="px-2 py-3 text-xs font-semibold text-white/50 uppercase tracking-wider">Renews</th>
                                    <th scope="col" className="px-2 py-3 text-xs font-semibold text-white/50 uppercase tracking-wider">PDF</th>
                                    <th scope="col" className="px-4 md:px-6 py-3"><span className="sr-only">Actions</span></th>
                                </tr>
                            </thead>
                            <tbody className="divide-y divide-white/5">
                                {agreements.map(a => {
                                    const st = statusOf(a.status);
                                    const due = renewalDue(a);
                                    return (
                                        <tr key={a.id} className="hover:bg-white/[0.03] transition-all duration-200">
                                            <td className="px-4 md:px-6 py-3 text-white">{memberName(a)}</td>
                                            <td className="px-2 py-3 text-white/80">{a.title}</td>
                                            <td className="px-2 py-3"><Chip tone={st.tone}>{st.label}</Chip></td>
                                            <td className="px-2 py-3 text-white/60 whitespace-nowrap">{formatDate(a.signed_on) || '—'}</td>
                                            <td className="px-2 py-3 whitespace-nowrap">
                                                {a.renews_on ? (
                                                    due
                                                        ? <Chip tone="warning" size="sm">{formatDate(a.renews_on)}<span className="sr-only"> (renewal due)</span></Chip>
                                                        : <span className="text-white/60">{formatDate(a.renews_on)}</span>
                                                ) : <span className="text-white/60">—</span>}
                                            </td>
                                            <td className="px-2 py-3">
                                                {a.has_document ? (
                                                    <div className="flex items-center gap-1">
                                                        <button
                                                            type="button"
                                                            onClick={() => view(a)}
                                                            className="inline-flex items-center gap-1.5 text-primary-300 hover:text-primary-200 underline underline-offset-2"
                                                            aria-label={`View PDF for ${a.title}`}
                                                            title={a.document_name || undefined}
                                                        >
                                                            <FileText className="w-4 h-4" aria-hidden="true" />
                                                            View
                                                        </button>
                                                        <button
                                                            type="button"
                                                            onClick={() => removeDocument(a)}
                                                            disabled={busy === a.id}
                                                            className={ROW_DANGER_BUTTON}
                                                            aria-label={`Remove PDF from ${a.title}`}
                                                            title="Remove PDF"
                                                        >
                                                            <X className="w-4 h-4" aria-hidden="true" />
                                                        </button>
                                                    </div>
                                                ) : (
                                                    <Button
                                                        variant="secondary"
                                                        size="sm"
                                                        leftIcon={<Upload className="w-4 h-4" />}
                                                        onClick={() => pickFile(a)}
                                                        isLoading={busy === a.id}
                                                        aria-label={`Upload PDF for ${a.title}`}
                                                    >
                                                        Upload PDF
                                                    </Button>
                                                )}
                                            </td>
                                            <td className="px-4 md:px-6 py-3">
                                                <div className="flex items-center justify-end gap-1">
                                                    <button type="button" onClick={() => openEdit(a)} className={ROW_ICON_BUTTON} aria-label={`Edit ${a.title}`} title="Edit">
                                                        <Pencil className="w-4 h-4" aria-hidden="true" />
                                                    </button>
                                                    <button type="button" onClick={() => remove(a)} className={ROW_DANGER_BUTTON} aria-label={`Delete ${a.title}`} title="Delete">
                                                        <Trash2 className="w-4 h-4" aria-hidden="true" />
                                                    </button>
                                                </div>
                                            </td>
                                        </tr>
                                    );
                                })}
                            </tbody>
                        </table>
                    </div>
                )}
            </Panel>

            <Modal isOpen={open} onClose={() => setOpen(false)} title={editing ? 'Edit agreement' : 'Add agreement'}>
                <form onSubmit={save} className="space-y-4">
                    <ErrorNote message={formError} />
                    <Select
                        label="Member"
                        value={form.member_id}
                        onChange={e => set('member_id', e.target.value)}
                        required
                        options={members.map(m => ({ value: String(m.id), label: m.display_name }))}
                    />
                    <Input label="Title" value={form.title} onChange={e => set('title', e.target.value)} required maxLength={200} />
                    <Select
                        label="Status"
                        value={form.status}
                        onChange={e => set('status', e.target.value as RegionalAgreementStatus)}
                        options={STATUSES.map(s => ({ value: s.value, label: s.label }))}
                    />
                    <div className="grid grid-cols-1 sm:grid-cols-2 gap-4">
                        <Input label="Signed" type="date" value={form.signed_on} onChange={e => set('signed_on', e.target.value)} />
                        <Input label="Renews" type="date" value={form.renews_on} onChange={e => set('renews_on', e.target.value)} />
                    </div>
                    <Textarea label="Notes" value={form.notes} onChange={e => set('notes', e.target.value)} />
                    <div className="flex justify-end gap-3 pt-4">
                        <Button variant="ghost" onClick={() => setOpen(false)}>Cancel</Button>
                        <Button type="submit" isLoading={saving} disabled={!form.member_id || !form.title.trim()}>
                            {editing ? 'Save' : 'Add agreement'}
                        </Button>
                    </div>
                </form>
            </Modal>
        </div>
    );
}
