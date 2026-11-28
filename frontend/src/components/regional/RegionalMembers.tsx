import React, { useCallback, useEffect, useId, useState } from 'react';
import {
    Plus, Pencil, Trash2, Activity, KeyRound, Link2, Copy, Check, Building2, Pause, Play, Archive, RotateCcw,
    Landmark, Globe, Phone, MapPin, ExternalLink, Server, CircleDashed,
} from 'lucide-react';

import { api } from '../../services/api';
import type {
    RegionalMember, RegionalMemberCheck, RegionalMemberInput, RegionalMemberKind, RegionalSystemProvider,
    RegionalOperation, RegionalSettings,
} from '../../types';
import { Button, Modal, Input, Select, Textarea, Chip, Checkbox } from '../ui';
import { useDialog } from '../DialogProvider';
import { ImageUploadField } from '../BrandingSettings';
import {
    TabHeader, Panel, ErrorNote, Loading, Empty, StatTile, ROW_ICON_BUTTON, ROW_DANGER_BUTTON, CARD_ICON_BUTTON, CARD_DANGER_BUTTON,
    errorText, listToText, textToList, describeOperation, IN_PROGRESS, OPEN,
} from './shared';
import { RequestStatusChip, StepList } from '../UpgradeSteps';
import { HostingChip, NewTownModal, DecommissionModal, archiveNote, errorCode } from './TownLifecycle';

/** Re-read operations (and members) this often while one is open. */
export const TOWN_POLL_MS = 3000;

/**
 * Regional console > Members: the places the front door knows about.
 * Fields per kind follow docs/design/regional-console.md.
 */

const KINDS: { kind: RegionalMemberKind; group: string; label: string }[] = [
    { kind: 'member', group: 'Members', label: 'Member' },
    { kind: 'non_member', group: 'Non-participating', label: 'Non-participating' },
    { kind: 'agency', group: 'Other agencies', label: 'Agency' },
];

/** The system a member runs: Pinpoint ('') or another provider. */
type SystemChoice = '' | RegionalSystemProvider;
const SYSTEMS: { value: SystemChoice; label: string }[] = [
    { value: '', label: 'Pinpoint' },
    { value: 'seeclickfix', label: 'SeeClickFix' },
];
const systemLabel = (m: RegionalMember) => SYSTEMS.find(x => x.value === (m.system?.provider ?? ''))?.label ?? m.system?.provider ?? 'Pinpoint';
const isExternal = (m: RegionalMember) => m.kind === 'member' && !!m.system;
const SEECLICKFIX_PORTAL = /^https:\/\/seeclickfix\.com\/web_portal\/[A-Za-z0-9_-]{6,64}\/?$/;
const MAX_ORGANIZATIONS = 10;
const linesToList = (text: string) => text.split('\n').map(s => s.trim()).filter(Boolean);

const SLUG = /^[a-z0-9][a-z0-9_-]{0,40}$/;
const COLOR = /^#[0-9a-fA-F]{6}$/;
const DEFAULT_COLOR = '#6366f1';
const colorOf = (m: RegionalMember) => (COLOR.test(m.color) ? m.color : DEFAULT_COLOR);

/** The coloured tile on a card: the seal when there is one, else an icon in the member's colour. */
function MemberMark({ member: m, size }: { member: RegionalMember; size: 'lg' | 'sm' }) {
    const color = colorOf(m);
    const box = size === 'lg' ? 'w-12 h-12 rounded-2xl' : 'w-10 h-10 rounded-xl';
    const Icon = m.kind === 'agency' ? Building2 : Landmark;
    if (m.seal_url) {
        return (
            <span className={`${box} shrink-0 overflow-hidden bg-white border-2 flex items-center justify-center`} style={{ borderColor: color }} aria-hidden="true">
                <img src={m.seal_url} alt="" className="w-full h-full object-contain p-1" />
            </span>
        );
    }
    return (
        <span
            className={`${box} shrink-0 border shadow-inner flex items-center justify-center text-white`}
            style={{ backgroundColor: `${color}40`, borderColor: `${color}99` }}
            aria-hidden="true"
        >
            <Icon className={size === 'lg' ? 'w-6 h-6' : 'w-5 h-5'} />
        </span>
    );
}

interface Form {
    kind: RegionalMemberKind;
    slug: string;
    display_name: string;
    municipality: string;
    is_host_agency: boolean;
    base_url: string;
    public_url: string;
    color: string;
    phone: string;
    email: string;
    website: string;
    note: string;
    tool_name: string;
    tool_url: string;
    aliases: string;
    road_categories: string;
    seal_url: string;
    sort_order: string;
    system: SystemChoice;
    portal_url: string;
    organizations: string;
}

const EMPTY: Form = {
    kind: 'member', slug: '', display_name: '', municipality: '', is_host_agency: false,
    base_url: '', public_url: '', color: DEFAULT_COLOR, phone: '', email: '', website: '', note: '',
    tool_name: '', tool_url: '', aliases: '', road_categories: '', seal_url: '', sort_order: '0',
    system: '', portal_url: '', organizations: '',
};

function toForm(m: RegionalMember): Form {
    return {
        kind: m.kind, slug: m.slug, display_name: m.display_name, municipality: m.municipality || '',
        is_host_agency: m.is_host_agency, base_url: m.base_url || '', public_url: m.public_url || '',
        color: m.color || DEFAULT_COLOR, phone: m.phone || '', email: m.email || '', website: m.website || '',
        note: m.note || '', tool_name: m.tool_name || '', tool_url: m.tool_url || '', aliases: listToText(m.aliases), road_categories: listToText(m.road_categories),
        seal_url: m.seal_url || '', sort_order: String(m.sort_order ?? 0),
        system: m.system?.provider ?? '', portal_url: m.system?.portal_url || '',
        organizations: (m.system?.organizations || []).join('\n'),
    };
}

/** Only the fields that belong to the kind; empty text is sent as null. */
function toBody(f: Form): RegionalMemberInput {
    const t = (s: string) => s.trim() || null;
    const body: RegionalMemberInput = {
        kind: f.kind,
        slug: f.slug.trim(),
        display_name: f.display_name.trim(),
        color: f.color.trim() || DEFAULT_COLOR,
        phone: t(f.phone),
        sort_order: Number.parseInt(f.sort_order, 10) || 0,
    };
    if (f.kind === 'member') {
        Object.assign(body, {
            municipality: t(f.municipality), public_url: t(f.public_url),
            aliases: textToList(f.aliases), road_categories: textToList(f.road_categories),
            seal_url: t(f.seal_url),
        });
        if (f.system) {
            body.system = { provider: f.system, portal_url: f.portal_url.trim(), organizations: linesToList(f.organizations) };
        } else {
            Object.assign(body, { system: null, is_host_agency: f.is_host_agency, base_url: t(f.base_url) });
        }
    } else if (f.kind === 'non_member') {
        Object.assign(body, { municipality: t(f.municipality), email: t(f.email), website: t(f.website), note: t(f.note),
            tool_name: t(f.tool_name), tool_url: t(f.tool_url) });
    } else {
        Object.assign(body, { website: t(f.website), note: t(f.note) });
    }
    return body;
}

function CheckResult({ result }: { result: RegionalMemberCheck }) {
    if (result.state === 'external') {
        return (
            <div className="flex flex-wrap gap-1" role="status" aria-label="Check result">
                <Chip tone="neutral">Other system</Chip>
            </div>
        );
    }
    return (
        <div className="flex flex-wrap gap-1" role="status" aria-label="Check result">
            <Chip tone={result.reachable ? 'success' : 'danger'}>{result.reachable ? 'Reachable' : 'Unreachable'}</Chip>
            {result.version && <Chip tone="neutral" mono>{result.version}</Chip>}
            <Chip tone={result.key === 'ok' ? 'success' : result.key === 'invalid' ? 'danger' : 'warning'}>
                {`Key ${result.key}`}
            </Chip>
            {result.sharing !== null && result.sharing !== undefined && (
                <Chip tone={result.sharing ? 'success' : 'warning'}>{result.sharing ? 'Sharing on' : 'Sharing off'}</Chip>
            )}
        </div>
    );
}

export default function RegionalMembers() {
    const dialog = useDialog();
    const groupId = useId();
    const [members, setMembers] = useState<RegionalMember[]>([]);
    const [loading, setLoading] = useState(true);
    const [error, setError] = useState<string | null>(null);
    const [checks, setChecks] = useState<Record<number, RegionalMemberCheck>>({});
    const [checking, setChecking] = useState<number | null>(null);

    const [editing, setEditing] = useState<RegionalMember | null>(null);
    const [open, setOpen] = useState(false);
    const [form, setForm] = useState<Form>(EMPTY);
    const [formError, setFormError] = useState<string | null>(null);
    const [saving, setSaving] = useState(false);
    const [keyText, setKeyText] = useState('');
    const [keyBusy, setKeyBusy] = useState(false);

    // Link token (transfers between agencies): shown once, right after issue.
    const [linkFor, setLinkFor] = useState<RegionalMember | null>(null);
    const [linkToken, setLinkToken] = useState<string | null>(null);
    const [linkCopied, setLinkCopied] = useState(false);
    const [linkBusy, setLinkBusy] = useState(false);
    const [linkError, setLinkError] = useState<string | null>(null);

    // Hosted towns: open operations per member, the address template, notices.
    const [ops, setOps] = useState<RegionalOperation[]>([]);
    const [settings, setSettings] = useState<RegionalSettings | null>(null);
    const [townOpen, setTownOpen] = useState(false);
    const [notice, setNotice] = useState<string | null>(null);
    const [decommissioning, setDecommissioning] = useState<RegionalMember | null>(null);
    const [lifecycleBusy, setLifecycleBusy] = useState<number | null>(null);

    const load = useCallback(async () => {
        setError(null);
        try {
            const list = await api.getRegionalMembers();
            setMembers(Array.isArray(list) ? list : []);
        } catch (err) {
            setError(errorText(err, 'Could not load members'));
        } finally {
            setLoading(false);
        }
    }, []);

    const loadOps = useCallback(async () => {
        try {
            const list = await api.getRegionalOperations();
            setOps(Array.isArray(list) ? list : []);
        } catch {
            /* the members list stands on its own */
        }
    }, []);

    useEffect(() => {
        load();
        loadOps();
        Promise.resolve()
            .then(() => api.getRegionalSettings())
            .then(s => setSettings(s && typeof s === 'object' ? s : null))
            .catch(() => { /* the New town form says no address is set */ });
    }, [load, loadOps]);

    // Live: re-read while any operation is open; hosting states move with them.
    const anyOpen = ops.some(o => OPEN.includes(o.status));
    useEffect(() => {
        if (!anyOpen) return;
        const t = setInterval(() => { loadOps(); load(); }, TOWN_POLL_MS);
        return () => clearInterval(t);
    }, [anyOpen, loadOps, load]);

    const openOpFor = (m: RegionalMember) => ops.find(o => o.member_id === m.id && OPEN.includes(o.status));

    const requested = async (what: string) => {
        const text = `${what}: waiting for approval`;
        setNotice(text);
        await Promise.all([loadOps(), load()]);
    };

    const townCreated = async (name: string) => {
        setTownOpen(false);
        await requested(describeOperation('provision', name));
    };

    const LIFECYCLE_CONFIRM = {
        suspend: { title: 'Suspend town', confirmText: 'Suspend', variant: 'warning' },
        resume: { title: 'Resume town', confirmText: 'Resume', variant: 'deploy' },
        provision: { title: 'Retry setup', confirmText: 'Retry', variant: 'deploy' },
    } as const;

    const lifecycle = async (m: RegionalMember, kind: 'suspend' | 'resume' | 'provision') => {
        const what = describeOperation(kind, m.display_name);
        const ok = await dialog.confirm({ ...LIFECYCLE_CONFIRM[kind], message: `${what}. Needs a second admin.` });
        if (!ok) return;
        setLifecycleBusy(m.id);
        setError(null);
        try {
            await api.createRegionalOperation({ member_id: m.id, kind });
            await requested(what);
        } catch (err) {
            setError(errorCode(err) === 'operation_open'
                ? `${m.display_name} already has an open operation.`
                : errorText(err, 'Could not request'));
        } finally {
            setLifecycleBusy(null);
        }
    };

    const decommissionRequested = async (m: RegionalMember) => {
        setDecommissioning(null);
        await requested(describeOperation('decommission', m.display_name));
    };

    const set = <K extends keyof Form>(key: K, value: Form[K]) => setForm(p => ({ ...p, [key]: value }));

    const openAdd = () => {
        setEditing(null);
        setForm(EMPTY);
        setKeyText('');
        setFormError(null);
        setOpen(true);
    };
    const openEdit = (m: RegionalMember) => {
        setEditing(m);
        setForm(toForm(m));
        setKeyText('');
        setFormError(null);
        setOpen(true);
    };
    const close = () => { setOpen(false); setKeyText(''); };

    const replace = (m: RegionalMember) => {
        setMembers(prev => prev.some(x => x.id === m.id) ? prev.map(x => (x.id === m.id ? m : x)) : [...prev, m]);
        setEditing(cur => (cur && cur.id === m.id ? m : cur));
    };

    const slugError = form.slug && !SLUG.test(form.slug.trim()) ? 'Lowercase letters, digits, - or _' : undefined;
    const colorError = form.color && !COLOR.test(form.color.trim()) ? 'Use #rrggbb' : undefined;
    const external = form.kind === 'member' && !!form.system;
    const portalError = external && form.portal_url.trim() && !SEECLICKFIX_PORTAL.test(form.portal_url.trim())
        ? 'Use https://seeclickfix.com/web_portal/…' : undefined;
    const orgCount = linesToList(form.organizations).length;
    const orgError = external && orgCount > MAX_ORGANIZATIONS ? `Up to ${MAX_ORGANIZATIONS}` : undefined;
    const systemReady = !external || (!!form.portal_url.trim() && !portalError && orgCount > 0 && !orgError);
    const formReady = !!form.display_name.trim() && !!form.slug.trim() && !slugError && !colorError && systemReady;

    const save = async (e: React.FormEvent) => {
        e.preventDefault();
        if (!formReady) return;
        setSaving(true);
        setFormError(null);
        try {
            const body = toBody(form);
            let saved = editing
                ? await api.updateRegionalMember(editing.id, body)
                : await api.createRegionalMember(body);
            // A key typed while adding is stored once the member exists.
            if (form.kind === 'member' && !external && keyText.trim()) {
                saved = await api.setRegionalMemberKey(saved.id, keyText.trim());
            }
            replace(saved);
            setOpen(false);
            setKeyText('');
        } catch (err) {
            setFormError(errorText(err, 'Could not save'));
        } finally {
            setSaving(false);
        }
    };

    const saveKey = async () => {
        if (!editing || !keyText.trim()) return;
        setKeyBusy(true);
        setFormError(null);
        try {
            replace(await api.setRegionalMemberKey(editing.id, keyText.trim()));
            setKeyText('');
        } catch (err) {
            setFormError(errorText(err, 'Could not store the key'));
        } finally {
            setKeyBusy(false);
        }
    };

    const removeKey = async () => {
        if (!editing) return;
        const ok = await dialog.confirm({
            title: 'Remove key',
            message: `Remove the front door key for ${editing.display_name}?`,
            variant: 'danger',
            confirmText: 'Remove',
        });
        if (!ok) return;
        setKeyBusy(true);
        setFormError(null);
        try {
            const updated = await api.deleteRegionalMemberKey(editing.id);
            replace(updated && typeof updated === 'object' ? updated : { ...editing, has_api_key: false });
        } catch (err) {
            setFormError(errorText(err, 'Could not remove the key'));
        } finally {
            setKeyBusy(false);
        }
    };

    const openLink = (m: RegionalMember) => {
        setLinkFor(m);
        setLinkToken(null);
        setLinkCopied(false);
        setLinkError(null);
    };
    const closeLink = () => { setLinkFor(null); setLinkToken(null); };

    const issueLink = async () => {
        if (!linkFor) return;
        if (linkFor.has_link_token) {
            const ok = await dialog.confirm({
                title: 'Replace link token',
                message: `Replace the link token for ${linkFor.display_name}? The current one stops working.`,
                variant: 'danger',
                confirmText: 'Replace',
            });
            if (!ok) return;
        }
        setLinkBusy(true);
        setLinkError(null);
        try {
            const { token } = await api.issueRegionalMemberLinkToken(linkFor.id);
            setLinkToken(token);
            setLinkCopied(false);
            replace({ ...linkFor, has_link_token: true });
            setLinkFor(cur => (cur ? { ...cur, has_link_token: true } : cur));
        } catch (err) {
            setLinkError(errorText(err, 'Could not issue the token'));
        } finally {
            setLinkBusy(false);
        }
    };

    const revokeLink = async () => {
        if (!linkFor) return;
        const ok = await dialog.confirm({
            title: 'Revoke link token',
            message: `Revoke the link token for ${linkFor.display_name}?`,
            variant: 'danger',
            confirmText: 'Revoke',
        });
        if (!ok) return;
        setLinkBusy(true);
        setLinkError(null);
        try {
            await api.deleteRegionalMemberLinkToken(linkFor.id);
            setLinkToken(null);
            replace({ ...linkFor, has_link_token: false });
            setLinkFor(cur => (cur ? { ...cur, has_link_token: false } : cur));
        } catch (err) {
            setLinkError(errorText(err, 'Could not revoke the token'));
        } finally {
            setLinkBusy(false);
        }
    };

    const copyLink = async () => {
        if (!linkToken) return;
        try {
            await navigator.clipboard.writeText(linkToken);
            setLinkCopied(true);
        } catch {
            setLinkError('Copy failed');
        }
    };

    const remove = async (m: RegionalMember) => {
        const ok = await dialog.confirm({
            title: 'Delete member',
            message: `Delete ${m.display_name}? Its agreements are deleted too.`,
            variant: 'danger',
            confirmText: 'Delete',
        });
        if (!ok) return;
        setError(null);
        try {
            await api.deleteRegionalMember(m.id);
            setMembers(prev => prev.filter(x => x.id !== m.id));
        } catch (err) {
            setError(errorText(err, 'Could not delete'));
        }
    };

    const check = async (m: RegionalMember) => {
        setChecking(m.id);
        setError(null);
        try {
            const result = await api.checkRegionalMember(m.id);
            setChecks(prev => ({ ...prev, [m.id]: result }));
        } catch (err) {
            setError(errorText(err, 'Check failed'));
        } finally {
            setChecking(null);
        }
    };

    const sorted = [...members].sort((a, b) => (a.sort_order - b.sort_order) || a.display_name.localeCompare(b.display_name));

    const memberKind = members.filter(m => m.kind === 'member');
    const stats = {
        pinpoint: memberKind.filter(m => !m.system).length,
        external: memberKind.filter(m => !!m.system).length,
        hosted: members.filter(m => m.hosting && m.hosting.state !== 'decommissioned').length,
        outside: members.filter(m => m.kind === 'non_member').length,
    };

    const hasLifecycle = (m: RegionalMember) => ['active', 'failed', 'suspended'].includes(m.hosting?.state ?? '');

    /** Suspend / Retry / Resume / Decommission, where the hosting state allows. */
    const lifecycleButtons = (m: RegionalMember, openOp: RegionalOperation | undefined) => {
        const disabled = !!openOp || lifecycleBusy !== null;
        return (
            <>
                {m.hosting?.state === 'active' && (
                    <Button
                        variant="secondary"
                        size="sm"
                        leftIcon={<Pause className="w-4 h-4" />}
                        onClick={() => lifecycle(m, 'suspend')}
                        isLoading={lifecycleBusy === m.id}
                        disabled={disabled}
                        aria-label={`Suspend ${m.display_name}`}
                        className="rounded-2xl"
                    >
                        Suspend
                    </Button>
                )}
                {m.hosting?.state === 'failed' && (
                    <Button
                        variant="secondary"
                        size="sm"
                        leftIcon={<RotateCcw className="w-4 h-4" />}
                        onClick={() => lifecycle(m, 'provision')}
                        isLoading={lifecycleBusy === m.id}
                        disabled={disabled}
                        aria-label={`Retry setup of ${m.display_name}`}
                        className="rounded-2xl"
                    >
                        Retry
                    </Button>
                )}
                {m.hosting?.state === 'suspended' && (
                    <>
                        <Button
                            variant="secondary"
                            size="sm"
                            leftIcon={<Play className="w-4 h-4" />}
                            onClick={() => lifecycle(m, 'resume')}
                            isLoading={lifecycleBusy === m.id}
                            disabled={disabled}
                            aria-label={`Resume ${m.display_name}`}
                            className="rounded-2xl"
                        >
                            Resume
                        </Button>
                        <Button
                            variant="ghost"
                            size="sm"
                            leftIcon={<Archive className="w-4 h-4" />}
                            onClick={() => setDecommissioning(m)}
                            disabled={disabled}
                            aria-label={`Decommission ${m.display_name}`}
                            className="rounded-2xl"
                        >
                            Decommission
                        </Button>
                    </>
                )}
            </>
        );
    };

    const steps = (m: RegionalMember, openOp: RegionalOperation | undefined) => openOp && IN_PROGRESS.includes(openOp.status) && (
        <div className="mt-4 rounded-2xl bg-black/20 border border-white/10 p-3">
            <StepList
                steps={openOp.steps}
                live
                label={`Steps: ${describeOperation(openOp.kind, m.display_name, openOp.tag)}`}
            />
        </div>
    );

    const archive = (m: RegionalMember) => {
        const note = archiveNote(m);
        return note && (
            <p className="mt-3 flex items-center gap-1.5 text-xs text-white/50">
                <Archive className="w-3.5 h-3.5 shrink-0" aria-hidden="true" />
                <span>{note}</span>
            </p>
        );
    };

    const memberCard = (m: RegionalMember) => {
        const openOp = openOpFor(m);
        const pinpoint = !isExternal(m);
        return (
            <li
                key={m.id}
                className="surface-card relative flex flex-col min-w-0 p-5 sm:p-6 rounded-3xl bg-gradient-to-br from-white/[0.08] via-white/[0.03] to-indigo-950/30 border border-white/15 backdrop-blur-2xl shadow-[0_10px_30px_rgba(0,0,0,0.3)] hover:border-white/25 transition-colors duration-300"
            >
                <span
                    className="absolute inset-x-0 top-0 h-1 rounded-t-3xl"
                    style={{ background: `linear-gradient(90deg, transparent, ${colorOf(m)}aa, transparent)` }}
                    aria-hidden="true"
                />
                <div className="flex items-start gap-4 min-w-0">
                    <MemberMark member={m} size="lg" />
                    <div className="min-w-0 flex-1">
                        <h3 className="font-bold text-white text-lg leading-snug tracking-tight break-words">{m.display_name}</h3>
                        <div className="mt-1 flex items-center gap-2 min-w-0">
                            <span className="shrink-0 text-[11px] font-mono font-medium text-white/50 bg-white/[0.06] border border-white/10 px-2 py-px rounded-md">{m.slug}</span>
                        </div>
                        {m.hosting?.hostname && (
                            <p className="mt-1.5 flex items-center gap-1.5 min-w-0 text-xs font-mono text-white/45" title={m.hosting.hostname}>
                                <Globe className="w-3.5 h-3.5 shrink-0" aria-hidden="true" />
                                <span className="truncate">{m.hosting.hostname}</span>
                            </p>
                        )}
                        <div className="mt-3 flex flex-wrap items-center gap-1.5">
                            <Chip tone="neutral">{systemLabel(m)}</Chip>
                            {m.hosting && <HostingChip state={m.hosting.state} />}
                            {openOp?.status === 'pending_approval' && <RequestStatusChip status={openOp.status} />}
                            {m.is_host_agency && <Chip tone="info">Host</Chip>}
                            {pinpoint && (
                                m.has_api_key
                                    ? <Chip tone="success" icon={KeyRound}>Key stored</Chip>
                                    : <Chip tone="warning" icon={KeyRound}>No key</Chip>
                            )}
                            {pinpoint && m.has_link_token && <Chip tone="info" icon={Link2}>Link token</Chip>}
                        </div>
                    </div>
                </div>

                {checks[m.id] && (
                    <div className="mt-4 rounded-2xl bg-black/20 border border-white/10 p-3">
                        <CheckResult result={checks[m.id]} />
                    </div>
                )}
                {steps(m, openOp)}
                {archive(m)}

                <div className="flex-1" />
                <div className="mt-5 pt-4 border-t border-white/10 flex flex-wrap items-center gap-2">
                    {pinpoint && (
                        <Button
                            size="sm"
                            leftIcon={<Activity className="w-4 h-4" />}
                            onClick={() => check(m)}
                            isLoading={checking === m.id}
                            aria-label={`Check ${m.display_name}`}
                            className="rounded-2xl px-4"
                        >
                            Check
                        </Button>
                    )}
                    {pinpoint && (
                        <Button
                            variant="secondary"
                            size="sm"
                            leftIcon={<Link2 className="w-4 h-4" />}
                            onClick={() => openLink(m)}
                            aria-label={`Link token for ${m.display_name}`}
                            className="rounded-2xl"
                        >
                            Link token
                        </Button>
                    )}
                    {lifecycleButtons(m, openOp)}
                    <div className="ml-auto flex items-center gap-2">
                        <button type="button" onClick={() => openEdit(m)} className={CARD_ICON_BUTTON} aria-label={`Edit ${m.display_name}`} title="Edit">
                            <Pencil className="w-4 h-4" aria-hidden="true" />
                        </button>
                        <button type="button" onClick={() => remove(m)} className={CARD_DANGER_BUTTON} aria-label={`Delete ${m.display_name}`} title="Delete">
                            <Trash2 className="w-4 h-4" aria-hidden="true" />
                        </button>
                    </div>
                </div>
            </li>
        );
    };

    const compactCard = (m: RegionalMember) => {
        const openOp = openOpFor(m);
        const chips = !!m.hosting || openOp?.status === 'pending_approval';
        return (
            <li
                key={m.id}
                className="surface-card relative flex flex-col min-w-0 p-4 rounded-2xl bg-gradient-to-br from-white/[0.06] to-white/[0.02] border border-white/10 backdrop-blur-xl shadow-lg hover:border-white/20 transition-colors duration-300"
            >
                <div className="flex items-start gap-3 min-w-0">
                    <MemberMark member={m} size="sm" />
                    <div className="min-w-0 flex-1">
                        <h3 className="font-semibold text-white leading-snug break-words">{m.display_name}</h3>
                        <p className="mt-0.5 text-xs text-white/45 font-mono truncate" title={m.slug}>{m.slug}</p>
                        {m.hosting?.hostname && (
                            <p className="text-xs text-white/45 font-mono truncate" title={m.hosting.hostname}>{m.hosting.hostname}</p>
                        )}
                    </div>
                </div>

                {(m.phone || m.website) && (
                    <div className="mt-3 space-y-1 text-xs text-white/60 min-w-0">
                        {m.phone && (
                            <p className="flex items-center gap-1.5 min-w-0">
                                <Phone className="w-3.5 h-3.5 shrink-0 text-white/40" aria-hidden="true" />
                                <span className="truncate">{m.phone}</span>
                            </p>
                        )}
                        {m.website && (
                            <p className="flex items-center gap-1.5 min-w-0" title={m.website}>
                                <Globe className="w-3.5 h-3.5 shrink-0 text-white/40" aria-hidden="true" />
                                <span className="truncate">{m.website}</span>
                            </p>
                        )}
                    </div>
                )}

                {chips && (
                    <div className="flex flex-wrap items-center gap-1.5 mt-3">
                        {m.hosting && <HostingChip state={m.hosting.state} />}
                        {openOp?.status === 'pending_approval' && <RequestStatusChip status={openOp.status} />}
                    </div>
                )}
                {steps(m, openOp)}
                {archive(m)}

                <div className="flex-1" />
                <div className="mt-4 pt-3 border-t border-white/10 flex flex-wrap items-center gap-2">
                    {hasLifecycle(m) && lifecycleButtons(m, openOp)}
                    <div className="ml-auto flex items-center gap-1">
                        <button type="button" onClick={() => openEdit(m)} className={ROW_ICON_BUTTON} aria-label={`Edit ${m.display_name}`} title="Edit">
                            <Pencil className="w-4 h-4" aria-hidden="true" />
                        </button>
                        <button type="button" onClick={() => remove(m)} className={ROW_DANGER_BUTTON} aria-label={`Delete ${m.display_name}`} title="Delete">
                            <Trash2 className="w-4 h-4" aria-hidden="true" />
                        </button>
                    </div>
                </div>
            </li>
        );
    };

    return (
        <div className="space-y-6">
            <TabHeader
                title="Members"
                action={
                    <div className="flex flex-col sm:flex-row gap-2">
                        <Button
                            leftIcon={<Building2 className="w-4 h-4" />}
                            onClick={() => { setNotice(null); setTownOpen(true); }}
                            className="w-full sm:w-auto bg-gradient-to-r from-primary-500 to-primary-600 hover:from-primary-400 hover:to-primary-500 shadow-lg shadow-primary-500/25"
                        >
                            New town
                        </Button>
                        <Button
                            variant="secondary"
                            leftIcon={<Plus className="w-4 h-4" />}
                            onClick={openAdd}
                            className="w-full sm:w-auto"
                        >
                            Add member
                        </Button>
                    </div>
                }
            />

            <ErrorNote message={error} />
            {notice && (
                <p role="status" className="rounded-lg border border-amber-500/30 bg-amber-500/10 p-3 text-sm text-amber-200">{notice}</p>
            )}

            {loading ? (
                <Panel><Loading label="Loading members…" /></Panel>
            ) : (
                <>
                    <div className="grid grid-cols-2 xl:grid-cols-4 gap-3 sm:gap-4">
                        <StatTile icon={MapPin} value={stats.pinpoint} label="On Pinpoint" tone="blue" />
                        <StatTile icon={ExternalLink} value={stats.external} label="On SeeClickFix" tone="violet" />
                        <StatTile icon={Server} value={stats.hosted} label="Hosted here" tone="emerald" />
                        <StatTile icon={CircleDashed} value={stats.outside} label="Not participating" tone="amber" />
                    </div>

                    {KINDS.map(({ kind, group }) => {
                        const rows = sorted.filter(m => m.kind === kind);
                        const headingId = `${groupId}-${kind}`;
                        const isMember = kind === 'member';
                        return (
                            <section key={kind} aria-labelledby={headingId} className="space-y-3">
                                <div className="flex items-center gap-3">
                                    <h2 id={headingId} className="text-xs font-semibold text-white/50 uppercase tracking-wider">{group}</h2>
                                    <span className="text-[11px] font-mono font-semibold text-white/50 bg-white/10 border border-white/15 px-2 py-0.5 rounded-full">
                                        {rows.length}
                                    </span>
                                    <span className="flex-1 h-px bg-gradient-to-r from-white/15 to-transparent" aria-hidden="true" />
                                </div>
                                {rows.length === 0 ? (
                                    <div className="rounded-2xl border border-dashed border-white/10 bg-white/[0.02]">
                                        <Empty label="None yet." />
                                    </div>
                                ) : (
                                    <ul
                                        className={isMember
                                            ? 'grid grid-cols-1 lg:grid-cols-2 gap-4 sm:gap-5'
                                            : 'grid grid-cols-1 sm:grid-cols-2 xl:grid-cols-3 gap-3 sm:gap-4'}
                                        aria-labelledby={headingId}
                                    >
                                        {rows.map(m => (isMember ? memberCard(m) : compactCard(m)))}
                                    </ul>
                                )}
                            </section>
                        );
                    })}
                </>
            )}

            <NewTownModal
                isOpen={townOpen}
                onClose={() => setTownOpen(false)}
                members={members}
                template={settings?.town_hostname_template}
                onCreated={townCreated}
            />

            <DecommissionModal
                member={decommissioning}
                archiveDays={settings?.town_archive_days}
                onClose={() => setDecommissioning(null)}
                onRequested={decommissionRequested}
            />

            <Modal isOpen={!!linkFor} onClose={closeLink} title={linkFor ? `Link token · ${linkFor.display_name}` : 'Link token'}>
                {linkFor && (
                    <div className="space-y-4">
                        <ErrorNote message={linkError} />
                        <div>
                            {linkFor.has_link_token
                                ? <Chip tone="success" icon={Link2}>Token issued</Chip>
                                : <Chip tone="neutral" icon={Link2}>No token</Chip>}
                        </div>
                        {linkToken && (
                            <div className="rounded-lg border border-amber-500/40 bg-amber-500/10 p-4 space-y-3" data-testid="link-new-token">
                                <p className="text-sm font-medium text-amber-200">Shown once. Copy it now.</p>
                                <div className="flex flex-col sm:flex-row gap-2">
                                    <code className="flex-1 break-all rounded bg-black/30 px-3 py-2 font-mono text-sm text-white select-all">
                                        {linkToken}
                                    </code>
                                    <Button variant="secondary" size="sm" onClick={copyLink} leftIcon={linkCopied ? <Check className="w-4 h-4" /> : <Copy className="w-4 h-4" />}>
                                        {linkCopied ? 'Copied' : 'Copy token'}
                                    </Button>
                                </div>
                            </div>
                        )}
                        <div className="flex flex-wrap justify-end gap-3 pt-2">
                            {linkFor.has_link_token && (
                                <Button variant="ghost" onClick={revokeLink} disabled={linkBusy}>Revoke</Button>
                            )}
                            <Button variant="secondary" onClick={issueLink} isLoading={linkBusy}>
                                {linkFor.has_link_token ? 'Replace' : 'Issue'}
                            </Button>
                            <Button onClick={closeLink}>Done</Button>
                        </div>
                    </div>
                )}
            </Modal>

            <Modal isOpen={open} onClose={close} title={editing ? `Edit ${editing.display_name}` : 'Add member'} size="lg">
                <form onSubmit={save} className="space-y-4" noValidate>
                    <ErrorNote message={formError} />
                    <Select
                        label="Kind"
                        value={form.kind}
                        onChange={e => set('kind', e.target.value as RegionalMemberKind)}
                        options={KINDS.map(k => ({ value: k.kind, label: k.label }))}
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
                    {form.kind !== 'agency' && (
                        <Input label="Name in boundary data" value={form.municipality} onChange={e => set('municipality', e.target.value)} maxLength={200} />
                    )}
                    {form.kind === 'member' && (
                        <Select
                            label="System"
                            value={form.system}
                            onChange={e => set('system', e.target.value as SystemChoice)}
                            options={SYSTEMS.map(x => ({ value: x.value, label: x.label }))}
                        />
                    )}
                    {form.kind === 'member' && !external && (
                        <>
                            <div className="grid grid-cols-1 sm:grid-cols-2 gap-4">
                                <Input label="Internal address" type="url" value={form.base_url} onChange={e => set('base_url', e.target.value)} placeholder="https://" />
                                <Input label="Resident portal" type="url" value={form.public_url} onChange={e => set('public_url', e.target.value)} placeholder="https://" />
                            </div>
                            <label className="flex items-center gap-2.5 text-sm text-white/80 cursor-pointer">
                                <Checkbox checked={form.is_host_agency} onChange={e => set('is_host_agency', e.target.checked)} />
                                Host agency
                            </label>
                        </>
                    )}
                    {external && (
                        <>
                            <div className="grid grid-cols-1 sm:grid-cols-2 gap-4">
                                <Input
                                    label="Portal link"
                                    type="url"
                                    value={form.portal_url}
                                    onChange={e => set('portal_url', e.target.value)}
                                    placeholder="https://seeclickfix.com/web_portal/…"
                                    error={portalError}
                                    required
                                    autoComplete="off"
                                />
                                <Input
                                    label="Public page"
                                    type="url"
                                    value={form.public_url}
                                    onChange={e => set('public_url', e.target.value)}
                                    placeholder="Portal map"
                                />
                            </div>
                            <Textarea
                                label="Organizations"
                                value={form.organizations}
                                onChange={e => set('organizations', e.target.value)}
                                helperText="One per line"
                                error={orgError}
                                required
                                rows={3}
                            />
                        </>
                    )}
                    <div className="grid grid-cols-1 sm:grid-cols-[1fr_auto] gap-4 items-start">
                        <Input
                            label="Colour"
                            value={form.color}
                            onChange={e => set('color', e.target.value)}
                            error={colorError}
                            className="font-mono"
                            maxLength={7}
                        />
                        <span
                            className="hidden sm:block mt-9 w-8 h-8 rounded-lg ring-1 ring-white/20"
                            style={{ backgroundColor: COLOR.test(form.color.trim()) ? form.color.trim() : DEFAULT_COLOR }}
                            aria-hidden="true"
                        />
                    </div>
                    <div className="grid grid-cols-1 sm:grid-cols-2 gap-4">
                        <Input label="Phone" type="tel" value={form.phone} onChange={e => set('phone', e.target.value)} maxLength={50} />
                        {form.kind === 'non_member' && (
                            <Input label="Email" type="email" value={form.email} onChange={e => set('email', e.target.value)} maxLength={255} />
                        )}
                        {form.kind !== 'member' && (
                            <Input label="Website" type="url" value={form.website} onChange={e => set('website', e.target.value)} placeholder="https://" />
                        )}
                    </div>
                    {form.kind === 'non_member' && (
                        <div className="grid grid-cols-1 sm:grid-cols-2 gap-4">
                            <Input label="Reporting tool" value={form.tool_name} onChange={e => set('tool_name', e.target.value)} maxLength={200} />
                            <Input label="Reporting tool link" type="url" value={form.tool_url} onChange={e => set('tool_url', e.target.value)} placeholder="https://" />
                        </div>
                    )}
                    {form.kind !== 'member' && (
                        <Input label="Note" value={form.note} onChange={e => set('note', e.target.value)} maxLength={500} />
                    )}
                    {form.kind === 'member' && (
                        <>
                            <Input label="Other names" value={form.aliases} onChange={e => set('aliases', e.target.value)} helperText="Comma-separated" />
                            <Input label="Road categories" value={form.road_categories} onChange={e => set('road_categories', e.target.value)} helperText="Comma-separated codes" className="font-mono" />
                            <ImageUploadField
                                label="Seal"
                                value={form.seal_url}
                                accept="image/*"
                                helperText="PNG, JPG or SVG"
                                thumbClassName="h-10 w-10 rounded"
                                onUploaded={url => set('seal_url', url)}
                                onRemove={() => set('seal_url', '')}
                            />
                        </>
                    )}
                    <Input label="Order" type="number" value={form.sort_order} onChange={e => set('sort_order', e.target.value)} />

                    {form.kind === 'member' && !external && (
                        <div className="rounded-lg bg-white/5 border border-white/10 p-4 space-y-3">
                            <div className="flex items-center justify-between gap-3">
                                <p className="text-sm font-medium text-white">Front door key</p>
                                {editing?.has_api_key && <Chip tone="success" icon={KeyRound}>Key stored</Chip>}
                            </div>
                            <Input
                                label="Front door key"
                                type="password"
                                autoComplete="new-password"
                                value={keyText}
                                onChange={e => setKeyText(e.target.value)}
                            />
                            {editing && (
                                <div className="flex flex-wrap gap-2">
                                    <Button variant="secondary" size="sm" onClick={saveKey} disabled={!keyText.trim()} isLoading={keyBusy}>
                                        Save key
                                    </Button>
                                    {editing.has_api_key && (
                                        <Button variant="ghost" size="sm" onClick={removeKey} disabled={keyBusy}>
                                            Remove key
                                        </Button>
                                    )}
                                </div>
                            )}
                        </div>
                    )}

                    <div className="flex justify-end gap-3 pt-4">
                        <Button variant="ghost" onClick={close}>Cancel</Button>
                        <Button type="submit" isLoading={saving} disabled={!formReady}>
                            {editing ? 'Save' : 'Add member'}
                        </Button>
                    </div>
                </form>
            </Modal>
        </div>
    );
}
