import React, { useCallback, useEffect, useId, useMemo, useState } from 'react';
import { Loader2, Plus, RefreshCw, ShieldCheck } from 'lucide-react';

import { api } from '../../services/api';
import type {
    RegionalMember, RegionalOperation, RegionalOperationKind,
} from '../../types';
import { Button, Modal, Input, Select, Textarea } from '../ui';
import { useDialog } from '../DialogProvider';
import { useAuth } from '../../context/AuthContext';
import { useOptionalAnnounce } from '../liveAnnounce';
import { RequestStatusChip, StepList } from '../UpgradeSteps';
import {
    TabHeader, Panel, ErrorNote, Loading, Empty, errorText, formatDate, IN_PROGRESS, OPEN, describeOperation,
} from './shared';

/**
 * Regional console > Operations: what the host asks its operator to do on a
 * member's instance. docs/design/regional-operations.md
 *
 * Opens on what needs attention: waiting for a second admin, then in
 * progress (live steps), then history. The member's own "Host may operate"
 * switch decides on its side; this screen only files and approves.
 */

export const POLL_MS = 5000;

const KINDS: { value: RegionalOperationKind; label: string }[] = [
    { value: 'upgrade', label: 'Upgrade' },
    { value: 'rollback', label: 'Roll back' },
    { value: 'restart', label: 'Restart' },
    { value: 'recovery_link', label: 'Send recovery link' },
];

export { IN_PROGRESS, OPEN, describeOperation };


const when = (iso: string | null | undefined) => (iso ? new Date(iso).toLocaleString() : '');

/** 409 bodies are {error, message}: the machine word, e.g. `same_person`. */
function conflictCode(err: unknown): string | null {
    const e = err as { status?: number; detail?: unknown };
    if (e?.status !== 409) return null;
    const d = e.detail as { error?: unknown; code?: unknown } | string | undefined;
    if (typeof d === 'string') return d;
    return String(d?.error ?? d?.code ?? 'conflict');
}

interface Form {
    member_id: string;
    kind: RegionalOperationKind;
    tag: string;
    reason: string;
}
const EMPTY: Form = { member_id: '', kind: 'upgrade', tag: '', reason: '' };

export default function RegionalOperations() {
    const dialog = useDialog();
    const { user } = useAuth();
    const announce = useOptionalAnnounce();
    const ids = useId();

    const [ops, setOps] = useState<RegionalOperation[]>([]);
    const [members, setMembers] = useState<RegionalMember[]>([]);
    const [allMembers, setAllMembers] = useState<RegionalMember[]>([]);
    const [loading, setLoading] = useState(true);
    const [error, setError] = useState<string | null>(null);
    const [busy, setBusy] = useState<number | null>(null);
    const [expanded, setExpanded] = useState<Record<number, boolean>>({});

    const [open, setOpen] = useState(false);
    const [form, setForm] = useState<Form>(EMPTY);
    const [formError, setFormError] = useState<string | null>(null);
    const [saving, setSaving] = useState(false);

    const loadOps = useCallback(async () => {
        try {
            setOps(await api.getRegionalOperations());
            setError(null);
        } catch (err) {
            setError(errorText(err, 'Could not load operations'));
        } finally {
            setLoading(false);
        }
    }, []);

    useEffect(() => {
        loadOps();
        api.getRegionalMembers()
            .then(list => {
                setAllMembers(list);
                setMembers(list.filter(m => m.kind === 'member' && !m.system));
            })
            .catch(() => { /* the list still shows names the server sent */ });
    }, [loadOps]);

    // Live steps: re-read while anything is approved or running.
    const live = ops.some(o => IN_PROGRESS.includes(o.status));
    useEffect(() => {
        if (!live) return;
        const t = setInterval(loadOps, POLL_MS);
        return () => clearInterval(t);
    }, [live, loadOps]);

    const memberName = useCallback((o: Pick<RegionalOperation, 'member_id' | 'member_name' | 'payload'>) =>
        allMembers.find(m => m.id === o.member_id)?.display_name || o.member_name || o.payload?.display_name || `Member ${o.member_id}`,
    [allMembers]);

    /** Where a decommissioned town's archive is: on the operation, else on the member. */
    const archiveOf = (o: RegionalOperation) => o.archive ?? o.payload?.archive
        ?? (o.kind === 'decommission' && o.status === 'succeeded'
            ? allMembers.find(m => m.id === o.member_id)?.hosting?.archive ?? null : null);

    const describe = (o: RegionalOperation) => describeOperation(o.kind, memberName(o), o.tag);

    const mine = (o: RegionalOperation) => {
        const by = (o.requested_by || '').toLowerCase();
        return !!user && (by === (user.username || '').toLowerCase() || (!!user.email && by === user.email.toLowerCase()));
    };

    const waiting = useMemo(() => ops.filter(o => o.status === 'pending_approval'), [ops]);
    const running = useMemo(() => ops.filter(o => IN_PROGRESS.includes(o.status)), [ops]);
    const history = useMemo(() => ops.filter(o => !OPEN.includes(o.status)), [ops]);

    const openNew = () => {
        setForm({ ...EMPTY, member_id: members.length === 1 ? String(members[0].id) : '' });
        setFormError(null);
        setOpen(true);
    };

    const set = <K extends keyof Form>(k: K, v: Form[K]) => setForm(f => ({ ...f, [k]: v }));

    const formMember = members.find(m => String(m.id) === form.member_id);
    const formReady = !!formMember && (form.kind !== 'upgrade' || !!form.tag.trim());

    const submit = async (e: React.FormEvent) => {
        e.preventDefault();
        if (!formMember || !formReady) return;
        const tag = form.kind === 'upgrade' ? form.tag.trim() : null;
        const what = describeOperation(form.kind, formMember.display_name, tag);
        const ok = await dialog.confirm({
            title: 'Request operation',
            message: `${what}. A second admin must approve it.`,
            confirmText: 'Request',
            variant: form.kind === 'restart' || form.kind === 'upgrade' ? 'deploy' : 'warning',
        });
        if (!ok) return;
        setSaving(true);
        setFormError(null);
        try {
            await api.createRegionalOperation({
                member_id: formMember.id,
                kind: form.kind,
                tag,
                reason: form.reason.trim() || null,
            });
            setOpen(false);
            announce(`${what}: requested.`);
            await loadOps();
        } catch (err) {
            setFormError(conflictCode(err)
                ? `${formMember.display_name} already has an open operation.`
                : errorText(err, 'Could not request'));
        } finally {
            setSaving(false);
        }
    };

    const approve = async (o: RegionalOperation) => {
        const ok = await dialog.confirm({
            title: 'Approve operation',
            message: `${describe(o)}. Requested by ${o.requested_by}.`,
            confirmText: 'Approve',
            variant: 'warning',
        });
        if (!ok) return;
        setBusy(o.id);
        setError(null);
        try {
            await api.approveRegionalOperation(o.id);
            announce(`${describe(o)}: approved.`);
            await loadOps();
        } catch (err) {
            setError(conflictCode(err) === 'same_person' ? 'Needs a second admin.' : errorText(err, 'Could not approve'));
        } finally {
            setBusy(null);
        }
    };

    const cancel = async (o: RegionalOperation) => {
        const ok = await dialog.confirm({
            title: 'Cancel operation',
            message: `Cancel: ${describe(o)}?`,
            confirmText: 'Cancel operation',
            cancelText: 'Keep',
            variant: 'danger',
        });
        if (!ok) return;
        setBusy(o.id);
        setError(null);
        try {
            await api.cancelRegionalOperation(o.id);
            announce(`${describe(o)}: cancelled.`);
            await loadOps();
        } catch (err) {
            setError(errorText(err, 'Could not cancel'));
        } finally {
            setBusy(null);
        }
    };

    const row = (o: RegionalOperation) => {
        const isLive = IN_PROGRESS.includes(o.status);
        const showSteps = isLive || !!expanded[o.id];
        const stepsId = `${ids}-steps-${o.id}`;
        const canCancel = (o.status === 'pending_approval' || o.status === 'approved') && !o.claimed_at;
        return (
            <li key={o.id} className="px-4 md:px-6 py-4 space-y-2" data-testid="operation-row">
                <div className="flex flex-wrap items-center gap-2">
                    <span className="font-medium text-white">{describe(o)}</span>
                    <RequestStatusChip status={o.status} />
                    {o.status === 'running' && <Loader2 className="w-3.5 h-3.5 animate-spin text-white/60" aria-hidden="true" />}
                    <span className="text-xs text-white/40">{when(o.finished_at || o.created_at)}</span>
                </div>
                <p className="text-xs text-white/60">
                    Requested by {o.requested_by}
                    {o.approved_by ? ` · Approved by ${o.approved_by}` : ''}
                    {o.reason ? <>: “{o.reason}”</> : ''}
                </p>
                {(o.message || o.outcome) && (
                    <p className="text-xs text-white/75 break-words">{o.message || o.outcome}</p>
                )}
                {o.kind === 'provision' && o.payload?.hostname && (
                    <p className="text-xs text-white/60 font-mono break-all">{o.payload.hostname}</p>
                )}
                {archiveOf(o)?.kept_until && (
                    <p className="text-xs text-white/60">Archive kept until {formatDate(archiveOf(o)!.kept_until) || archiveOf(o)!.kept_until}</p>
                )}
                <div className="flex flex-wrap items-center gap-2">
                    {o.status === 'pending_approval' && (
                        mine(o)
                            ? <span className="text-xs text-amber-200/90">Needs a second admin</span>
                            : (
                                <Button
                                    size="sm"
                                    variant="secondary"
                                    leftIcon={<ShieldCheck className="w-4 h-4" />}
                                    onClick={() => approve(o)}
                                    isLoading={busy === o.id}
                                    disabled={busy !== null}
                                    aria-label={`Approve: ${describe(o)}`}
                                >
                                    Approve
                                </Button>
                            )
                    )}
                    {canCancel && (
                        <Button
                            size="sm"
                            variant="ghost"
                            onClick={() => cancel(o)}
                            disabled={busy !== null}
                            aria-label={`Cancel: ${describe(o)}`}
                        >
                            Cancel
                        </Button>
                    )}
                    {!isLive && o.status !== 'pending_approval' && o.status !== 'cancelled' && (
                        <button
                            type="button"
                            className="text-xs underline text-white/60 hover:text-white"
                            aria-expanded={!!expanded[o.id]}
                            aria-controls={stepsId}
                            onClick={() => setExpanded(x => ({ ...x, [o.id]: !x[o.id] }))}
                        >
                            {expanded[o.id] ? 'Hide steps' : 'Show steps'}
                        </button>
                    )}
                </div>
                {showSteps && (
                    <div id={stepsId}>
                        <StepList steps={o.steps} live={isLive} label={`Steps: ${describe(o)}`} />
                    </div>
                )}
            </li>
        );
    };

    const section = (title: string, list: RegionalOperation[], key: string) => list.length > 0 && (
        <Panel title={title} labelledBy={`${ids}-${key}`}>
            <ul className="divide-y divide-white/5">{list.map(row)}</ul>
        </Panel>
    );

    return (
        <div className="space-y-6">
            <TabHeader
                title="Operations"
                action={
                    <div className="flex items-center gap-2">
                        <button type="button" onClick={loadOps} className="p-2 rounded-lg bg-white/[0.04] hover:bg-white/10 text-white/60 hover:text-white transition-colors" aria-label="Refresh" title="Refresh">
                            <RefreshCw className="w-4 h-4" aria-hidden="true" />
                        </button>
                        <Button
                            leftIcon={<Plus className="w-4 h-4" />}
                            onClick={openNew}
                            disabled={members.length === 0}
                            className="w-full sm:w-auto bg-gradient-to-r from-primary-500 to-primary-600 hover:from-primary-400 hover:to-primary-500 shadow-lg shadow-primary-500/25"
                        >
                            New operation
                        </Button>
                    </div>
                }
            />

            <ErrorNote message={error} />

            {loading ? (
                <Panel><Loading label="Loading operations…" /></Panel>
            ) : ops.length === 0 ? (
                <Panel><Empty label="No operations yet." /></Panel>
            ) : (
                <>
                    {section('Needs approval', waiting, 'waiting')}
                    {section('In progress', running, 'running')}
                    {section('History', history, 'history')}
                </>
            )}

            <Modal isOpen={open} onClose={() => setOpen(false)} title="New operation">
                <form onSubmit={submit} className="space-y-4" noValidate>
                    <ErrorNote message={formError} />
                    <Select
                        label="Member"
                        value={form.member_id}
                        onChange={e => set('member_id', e.target.value)}
                        required
                        options={[{ value: '', label: 'Choose…' }, ...members.map(m => ({ value: String(m.id), label: m.display_name }))]}
                    />
                    <Select
                        label="Action"
                        value={form.kind}
                        onChange={e => set('kind', e.target.value as RegionalOperationKind)}
                        options={KINDS}
                    />
                    {form.kind === 'upgrade' && (
                        <Input
                            label="Release tag"
                            value={form.tag}
                            onChange={e => set('tag', e.target.value)}
                            required
                            maxLength={100}
                            placeholder="v1.2.3"
                            autoComplete="off"
                        />
                    )}
                    <Textarea
                        label="Reason"
                        value={form.reason}
                        onChange={e => set('reason', e.target.value)}
                        maxLength={500}
                    />
                    <div className="flex justify-end gap-3 pt-4">
                        <Button variant="ghost" onClick={() => setOpen(false)}>Cancel</Button>
                        <Button type="submit" isLoading={saving} disabled={!formReady}>Request</Button>
                    </div>
                </form>
            </Modal>
        </div>
    );
}
