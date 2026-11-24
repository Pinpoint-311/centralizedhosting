import React, { useEffect, useId, useRef, useState } from 'react';
import { ArrowLeftRight } from 'lucide-react';

import { api } from '../../services/api';
import type { RequestTransfer, TransferResult, TransferTarget, TransferTargetService } from '../../types';
import { Button, Modal, Select, Textarea, Checkbox } from '../ui';
import { ErrorNote, errorText } from './shared';

/**
 * Transfers between agencies on the staff request detail.
 * docs/design/regional-transfers.md
 */

const NOTE_MAX = 500;

/** The code a refusal carries: a bare string detail, or `{error}` / `{code}`. */
function refusalCode(err: unknown): string | null {
    const e = err as { detail?: unknown; message?: unknown } | null;
    const d = e?.detail;
    if (typeof d === 'string') return d;
    if (d && typeof d === 'object') {
        const o = d as { error?: unknown; code?: unknown };
        if (typeof o.error === 'string') return o.error;
        if (typeof o.code === 'string') return o.code;
    }
    return typeof e?.message === 'string' ? e.message : null;
}

const REFUSALS: Record<string, string> = {
    transfers_off: 'Transfers are off.',
    already_closed: 'Already closed.',
    already_transferred: 'Already transferred.',
};

export function transferErrorText(err: unknown, fallback: string): string {
    const code = refusalCode(err);
    return (code && REFUSALS[code]) || errorText(err, fallback);
}

/** "Transferred from/to {agency} · {id}", one line per transfer. */
export function TransferLines({ transfers }: { transfers?: RequestTransfer[] | null }) {
    if (!transfers || transfers.length === 0) return null;
    return (
        <ul className="mt-1.5 flex flex-wrap gap-1.5 list-none p-0 m-0" aria-label="Transfers">
            {transfers.map((t, i) => (
                <li
                    key={`${t.direction}:${t.other_request_id ?? i}`}
                    className="rounded-lg px-2 py-1 text-[11px] border bg-white/5 text-white/70 border-white/10"
                >
                    <span className="inline-flex items-center gap-1.5 flex-wrap">
                        <ArrowLeftRight className="w-3 h-3 shrink-0" aria-hidden="true" />
                        <span className="text-white/60">
                            {t.direction === 'in' ? 'Transferred from' : 'Transferred to'} {t.other_agency}
                        </span>
                        {t.other_request_id && (
                            <>
                                <span aria-hidden="true">·</span>
                                {t.other_tracking_url ? (
                                    <a
                                        href={t.other_tracking_url}
                                        target="_blank"
                                        rel="noopener noreferrer"
                                        className="font-mono text-primary-300 underline underline-offset-2 hover:text-white"
                                    >
                                        {t.other_request_id}
                                        <span className="sr-only"> (opens in a new tab)</span>
                                    </a>
                                ) : (
                                    <span className="font-mono">{t.other_request_id}</span>
                                )}
                            </>
                        )}
                    </span>
                </li>
            ))}
        </ul>
    );
}

interface SendProps {
    isOpen: boolean;
    onClose: () => void;
    /** The request number (service_request_id). */
    requestId: string;
    onSent: (result: TransferResult) => void;
}

/** "Send to another agency": agency, category, note, contact, Send. */
export function SendToAgencyModal({ isOpen, onClose, requestId, onSent }: SendProps) {
    const contactId = useId();
    const [targets, setTargets] = useState<TransferTarget[] | null>(null);
    const [target, setTarget] = useState('');
    const [services, setServices] = useState<TransferTargetService[] | null>(null);
    const [serviceCode, setServiceCode] = useState('');
    const [note, setNote] = useState('');
    const [includeContact, setIncludeContact] = useState(true);
    const [error, setError] = useState<string | null>(null);
    const [sending, setSending] = useState(false);
    const sendingRef = useRef(false);

    // Fresh every time it opens: which agencies accept can change.
    useEffect(() => {
        if (!isOpen) return;
        let alive = true;
        setTargets(null);
        setTarget('');
        setServices(null);
        setServiceCode('');
        setNote('');
        setIncludeContact(true);
        setError(null);
        api.getTransferTargets()
            .then(list => { if (alive) setTargets(Array.isArray(list) ? list : []); })
            .catch(err => {
                if (!alive) return;
                setTargets([]);
                setError(transferErrorText(err, 'Could not load agencies'));
            });
        return () => { alive = false; };
    }, [isOpen]);

    useEffect(() => {
        setServices(null);
        setServiceCode('');
        if (!target) return;
        let alive = true;
        api.getTransferTargetServices(target)
            .then(list => { if (alive) setServices(Array.isArray(list) ? list : []); })
            .catch(err => {
                if (!alive) return;
                setServices([]);
                setError(transferErrorText(err, 'Could not load categories'));
            });
        return () => { alive = false; };
    }, [target]);

    const send = async (e: React.FormEvent) => {
        e.preventDefault();
        if (!target || !serviceCode || sendingRef.current) return;
        sendingRef.current = true;
        setSending(true);
        setError(null);
        try {
            const trimmed = note.trim();
            const result = await api.sendTransfer(requestId, {
                target,
                service_code: serviceCode,
                ...(trimmed ? { note: trimmed } : {}),
                include_contact: includeContact,
            });
            onSent(result);
        } catch (err) {
            setError(transferErrorText(err, 'Could not send'));
        } finally {
            sendingRef.current = false;
            setSending(false);
        }
    };

    const loadingTargets = targets === null;
    const noTargets = targets !== null && targets.length === 0;

    return (
        <Modal isOpen={isOpen} onClose={onClose} title="Send to another agency">
            <form onSubmit={send} className="space-y-4" noValidate>
                <ErrorNote message={error} />
                {loadingTargets ? (
                    <p className="text-sm text-white/50">Loading…</p>
                ) : noTargets ? (
                    <p className="text-sm text-white/60">No agencies accept transfers</p>
                ) : (
                    <>
                        <Select
                            label="Agency"
                            value={target}
                            onChange={e => setTarget(e.target.value)}
                            required
                            options={[
                                { value: '', label: 'Choose…' },
                                ...targets!.map(t => ({ value: String(t.id), label: t.name })),
                            ]}
                        />
                        <Select
                            label="Category"
                            value={serviceCode}
                            onChange={e => setServiceCode(e.target.value)}
                            required
                            disabled={!target || services === null || services.length === 0}
                            options={[
                                { value: '', label: target && services === null ? 'Loading…' : 'Choose…' },
                                ...(services || []).map(s => ({ value: s.service_code, label: s.service_name })),
                            ]}
                        />
                        <Textarea
                            label="Note for the resident"
                            value={note}
                            onChange={e => setNote(e.target.value)}
                            maxLength={NOTE_MAX}
                            className="min-h-[80px]"
                        />
                        <label htmlFor={contactId} className="flex items-center gap-2.5 text-sm text-white/80 cursor-pointer">
                            <Checkbox
                                id={contactId}
                                checked={includeContact}
                                onChange={e => setIncludeContact(e.target.checked)}
                            />
                            Include resident contact
                        </label>
                    </>
                )}
                <div className="flex justify-end gap-3 pt-2">
                    <Button variant="ghost" onClick={onClose}>Cancel</Button>
                    {!noTargets && (
                        <Button type="submit" isLoading={sending} disabled={!target || !serviceCode}>
                            Send
                        </Button>
                    )}
                </div>
            </form>
        </Modal>
    );
}
