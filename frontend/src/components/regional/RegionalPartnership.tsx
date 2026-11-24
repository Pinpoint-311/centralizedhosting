import React, { useCallback, useEffect, useId, useState } from 'react';
import { ArrowLeftRight, KeyRound } from 'lucide-react';

import { api } from '../../services/api';
import type { RegionalPartnership as Partnership, RegionalPartnershipUpdate } from '../../types';
import { AccordionSection, Button, Chip, Input } from '../ui';
import { Switch } from '../capabilityUI';
import { useDialog } from '../DialogProvider';
import { ErrorNote, errorText } from './shared';

/**
 * Admin Console > Integrations, member role: the link to the regional front
 * door, for transfers between agencies. docs/design/regional-transfers.md
 *
 * Sits beside the Open311 keys because the front door's key is issued there.
 *
 * Also what the host may do here (docs/design/regional-operations.md): the
 * "Host may operate" switch and the lockout-recovery contact, which stays on
 * this instance and is never sent to the host.
 */
export default function RegionalPartnership() {
    const dialog = useDialog();
    const [data, setData] = useState<Partnership | null>(null);
    const [loading, setLoading] = useState(true);
    const [error, setError] = useState<string | null>(null);
    const [url, setUrl] = useState('');
    const [token, setToken] = useState('');
    const [recovery, setRecovery] = useState('');
    const hostHintId = useId();
    const [busy, setBusy] = useState(false);

    const load = useCallback(async () => {
        setError(null);
        try {
            const p = await api.getRegionalPartnership();
            setData(p);
            setUrl(p.frontdoor_url || '');
            setRecovery(p.recovery_email || '');
        } catch (err) {
            setError(errorText(err, 'Could not load'));
        } finally {
            setLoading(false);
        }
    }, []);

    useEffect(() => { load(); }, [load]);

    const save = async (patch: RegionalPartnershipUpdate) => {
        setBusy(true);
        setError(null);
        try {
            const p = await api.updateRegionalPartnership(patch);
            setData(p);
            setUrl(p.frontdoor_url || '');
            setRecovery(p.recovery_email || '');
        } catch (err) {
            setError(errorText(err, 'Could not save'));
            setUrl(data?.frontdoor_url || '');
            setRecovery(data?.recovery_email || '');
        } finally {
            setBusy(false);
        }
    };

    const saveUrl = () => {
        const next = url.trim();
        if (!data || next === (data.frontdoor_url || '')) return;
        save({ frontdoor_url: next || null });
    };

    const saveRecovery = () => {
        const next = recovery.trim();
        if (!data || next === (data.recovery_email || '')) return;
        if (next && !/^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(next)) {
            setError('Enter an email address');
            return;
        }
        save({ recovery_email: next || null });
    };

    const saveToken = async () => {
        if (!data || !token.trim()) return;
        setBusy(true);
        setError(null);
        try {
            const p = await api.setRegionalLinkToken(token.trim());
            setData(p && typeof p === 'object' ? p : { ...data, has_link_token: true });
            setToken('');
        } catch (err) {
            setError(errorText(err, 'Could not store the token'));
        } finally {
            setBusy(false);
        }
    };

    const removeToken = async () => {
        if (!data) return;
        const ok = await dialog.confirm({
            title: 'Remove link token',
            message: 'Remove the link token?',
            variant: 'danger',
            confirmText: 'Remove',
        });
        if (!ok) return;
        setBusy(true);
        setError(null);
        try {
            const p = await api.deleteRegionalLinkToken();
            setData(p && typeof p === 'object' ? p : { ...data, has_link_token: false });
        } catch (err) {
            setError(errorText(err, 'Could not remove the token'));
        } finally {
            setBusy(false);
        }
    };

    const linked = !!(data?.frontdoor_url && data.has_link_token);

    return (
        <AccordionSection
            title="Regional partnership"
            subtitle="Transfers and hosting"
            icon={ArrowLeftRight}
            iconClassName="text-primary-300"
            badge={data ? <Chip tone={linked ? 'success' : 'neutral'}>{linked ? 'Linked' : 'Not linked'}</Chip> : undefined}
        >
            <div className="space-y-5">
                <ErrorNote message={error} />
                {loading ? (
                    <p className="text-sm text-white/50">Loading…</p>
                ) : data && (
                    <>
                        <form
                            onSubmit={(e: React.FormEvent) => { e.preventDefault(); saveUrl(); }}
                            noValidate
                        >
                            <Input
                                label="Front door address"
                                type="url"
                                placeholder="https://"
                                value={url}
                                onChange={e => setUrl(e.target.value)}
                                onBlur={saveUrl}
                                disabled={busy}
                                autoComplete="off"
                            />
                        </form>

                        <div className="rounded-lg bg-white/5 border border-white/10 p-4 space-y-3">
                            {data.has_link_token ? (
                                <div className="flex flex-wrap items-center justify-between gap-3">
                                    <Chip tone="success" icon={KeyRound}>Token stored</Chip>
                                    <Button variant="ghost" size="sm" onClick={removeToken} disabled={busy}>
                                        Remove
                                    </Button>
                                </div>
                            ) : (
                                <form
                                    className="grid grid-cols-1 sm:grid-cols-[1fr_auto] gap-3 items-end"
                                    onSubmit={(e: React.FormEvent) => { e.preventDefault(); saveToken(); }}
                                    noValidate
                                >
                                    <Input
                                        label="Link token"
                                        type="password"
                                        autoComplete="new-password"
                                        value={token}
                                        onChange={e => setToken(e.target.value)}
                                    />
                                    <Button type="submit" variant="secondary" disabled={!token.trim()} isLoading={busy}>
                                        Save token
                                    </Button>
                                </form>
                            )}
                        </div>

                        <div className="flex items-center justify-between gap-4 rounded-lg bg-white/5 p-4">
                            <span className="text-sm font-medium text-white" aria-hidden="true">Send transfers</span>
                            <Switch
                                label="Send transfers"
                                on={data.sends_transfers}
                                busy={busy}
                                disabled={busy}
                                onChange={() => save({ sends_transfers: !data.sends_transfers })}
                            />
                        </div>
                        <div className="flex items-center justify-between gap-4 rounded-lg bg-white/5 p-4">
                            <span className="text-sm font-medium text-white" aria-hidden="true">Accept transfers</span>
                            <Switch
                                label="Accept transfers"
                                on={data.accepts_transfers}
                                busy={busy}
                                disabled={busy}
                                onChange={() => save({ accepts_transfers: !data.accepts_transfers })}
                            />
                        </div>

                        <div className="flex items-center justify-between gap-4 rounded-lg bg-white/5 p-4">
                            <span className="min-w-0">
                                <span className="block text-sm font-medium text-white" aria-hidden="true">Host may operate</span>
                                <span id={hostHintId} className="block text-xs text-white/50">Upgrade, roll back, restart</span>
                            </span>
                            <Switch
                                label="Host may operate"
                                aria-describedby={hostHintId}
                                on={!!data.host_operations}
                                busy={busy}
                                disabled={busy}
                                onChange={() => save({ host_operations: !data.host_operations })}
                            />
                        </div>
                        <form
                            onSubmit={(e: React.FormEvent) => { e.preventDefault(); saveRecovery(); }}
                            noValidate
                        >
                            <Input
                                label="Recovery contact"
                                type="email"
                                placeholder="name@example.org"
                                helperText="For lockout recovery. Not shared with the host."
                                value={recovery}
                                onChange={e => setRecovery(e.target.value)}
                                onBlur={saveRecovery}
                                disabled={busy}
                                autoComplete="off"
                            />
                        </form>
                    </>
                )}
            </div>
        </AccordionSection>
    );
}
