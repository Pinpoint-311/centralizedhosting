import React, { useCallback, useEffect, useId, useState } from 'react';
import { Save, KeyRound, Copy, Check } from 'lucide-react';

import { api } from '../../services/api';
import type { RegionalHubToken, RegionalMapProvider, RegionalMember, RegionalSettings } from '../../types';
import { Button, Card, Input, Select, Textarea, Chip, Checkbox } from '../ui';
import { Switch } from '../capabilityUI';
import { useDialog } from '../DialogProvider';
import { TabHeader, Panel, ErrorNote, Loading, Empty, errorText, formatDate, listToText, textToList } from './shared';

/**
 * Regional console > Front door: the service area and the front door's own
 * settings (`GET/PUT /api/regional/settings`), plus the tokens the front door
 * signs in with (`/api/regional/hub-tokens`).
 */

const DEFAULTS: RegionalSettings = {
    area: { name: '', short_name: '', bbox: null, center: null, zoom: 11, languages: ['en'], demo_banner: null },
    frontdoor: { enabled: false, portal_member: null, map_provider: null, noindex: false },
    road_owners: {},
    category_aliases: {},
    overview_days: 90,
};

const PROVIDERS: { value: '' | RegionalMapProvider; label: string }[] = [
    { value: '', label: 'Default' },
    { value: 'google', label: 'Google' },
    { value: 'esri', label: 'Esri' },
    { value: 'azure', label: 'Azure' },
    { value: 'apple', label: 'Apple' },
];

interface Form {
    enabled: boolean;
    name: string;
    short_name: string;
    languages: string;
    map_provider: '' | RegionalMapProvider;
    portal_member: string;
    noindex: boolean;
    lat: string;
    lng: string;
    zoom: string;
    minLng: string;
    minLat: string;
    maxLng: string;
    maxLat: string;
    overview_days: string;
    road_owners: string;
    category_aliases: string;
    town_hostname_template: string;
}

const num = (v: number | null | undefined) => (v === null || v === undefined ? '' : String(v));

function toForm(s: RegionalSettings): Form {
    const bbox = s.area?.bbox || null;
    const center = s.area?.center || null;
    return {
        enabled: !!s.frontdoor?.enabled,
        name: s.area?.name || '',
        short_name: s.area?.short_name || '',
        languages: listToText(s.area?.languages),
        map_provider: s.frontdoor?.map_provider || '',
        portal_member: s.frontdoor?.portal_member || '',
        noindex: !!s.frontdoor?.noindex,
        lat: num(center?.[0]), lng: num(center?.[1]),
        zoom: num(s.area?.zoom),
        minLng: num(bbox?.[0]), minLat: num(bbox?.[1]), maxLng: num(bbox?.[2]), maxLat: num(bbox?.[3]),
        overview_days: num(s.overview_days),
        road_owners: JSON.stringify(s.road_owners || {}, null, 2),
        category_aliases: JSON.stringify(s.category_aliases || {}, null, 2),
        town_hostname_template: s.town_hostname_template || '',
    };
}

/** A JSON object from a textarea, or the reason it isn't one. */
export function parseJsonObject(text: string): { value?: Record<string, unknown>; error?: string } {
    if (!text.trim()) return { value: {} };
    try {
        const v = JSON.parse(text);
        if (!v || typeof v !== 'object' || Array.isArray(v)) return { error: 'Must be a JSON object' };
        return { value: v as Record<string, unknown> };
    } catch (err) {
        return { error: err instanceof Error ? `Invalid JSON: ${err.message}` : 'Invalid JSON' };
    }
}

/** `{slug}.example.org`: a host name with {slug} in it, no scheme. */
export function hostnameTemplateError(text: string): string | undefined {
    const t = text.trim();
    if (!t) return undefined;
    if (t.length > 200) return 'Up to 200 characters';
    if (t.includes('://') || t.includes('/')) return 'Host name only, no https://';
    if (!t.includes('{slug}')) return 'Must contain {slug}';
    return undefined;
}

function parseNum(text: string): number | null | undefined {
    if (!text.trim()) return null;
    const n = Number(text);
    return Number.isFinite(n) ? n : undefined;
}

function HubTokens() {
    const dialog = useDialog();
    const labelId = useId();
    const [tokens, setTokens] = useState<RegionalHubToken[]>([]);
    const [loading, setLoading] = useState(true);
    const [error, setError] = useState<string | null>(null);
    const [label, setLabel] = useState('');
    const [creating, setCreating] = useState(false);
    const [created, setCreated] = useState<RegionalHubToken | null>(null);
    const [copied, setCopied] = useState(false);
    const [revoking, setRevoking] = useState<number | null>(null);

    const load = useCallback(async () => {
        setError(null);
        try {
            const list = await api.getRegionalHubTokens();
            setTokens(Array.isArray(list) ? list : []);
        } catch (err) {
            setError(errorText(err, 'Could not load tokens'));
        } finally {
            setLoading(false);
        }
    }, []);
    useEffect(() => { load(); }, [load]);

    const isActive = (t: RegionalHubToken) => (t.status ? t.status === 'active' : !t.revoked_at);

    const create = async (e: React.FormEvent) => {
        e.preventDefault();
        setCreating(true);
        setError(null);
        try {
            const result = await api.createRegionalHubToken(label.trim() || undefined);
            setCreated(result);
            setCopied(false);
            setLabel('');
            const { token: _omit, ...listed } = result;
            void _omit;
            setTokens(prev => [listed, ...prev]);
        } catch (err) {
            setError(errorText(err, 'Could not create the token'));
        } finally {
            setCreating(false);
        }
    };

    const copy = async () => {
        if (!created?.token) return;
        try {
            await navigator.clipboard.writeText(created.token);
            setCopied(true);
        } catch {
            setCopied(false);
            setError('Copy failed');
        }
    };

    const revoke = async (t: RegionalHubToken) => {
        const ok = await dialog.confirm({
            title: 'Revoke token',
            message: `Revoke ${t.label || 'this token'} (${t.token_prefix}…)?`,
            variant: 'danger',
            confirmText: 'Revoke',
        });
        if (!ok) return;
        setRevoking(t.id);
        setError(null);
        try {
            const updated = await api.revokeRegionalHubToken(t.id);
            setTokens(prev => prev.map(x => (x.id === t.id
                ? (updated && typeof updated === 'object' && 'id' in updated ? updated : { ...x, status: 'revoked' as const, revoked_at: new Date().toISOString() })
                : x)));
            if (created?.id === t.id) setCreated(null);
        } catch (err) {
            setError(errorText(err, 'Could not revoke'));
        } finally {
            setRevoking(null);
        }
    };

    return (
        <Panel title="Front door connection" labelledBy={labelId}>
            <div className="p-4 md:p-6 space-y-4">
                <ErrorNote message={error} />

                {created?.token && (
                    <div className="rounded-lg border border-amber-500/40 bg-amber-500/10 p-4 space-y-3" data-testid="hub-new-token">
                        <p className="text-sm font-medium text-amber-200">Shown once. Copy it now.</p>
                        <div className="flex flex-col sm:flex-row gap-2">
                            <code className="flex-1 break-all rounded bg-black/30 px-3 py-2 font-mono text-sm text-white select-all">
                                {created.token}
                            </code>
                            <Button variant="secondary" size="sm" onClick={copy} leftIcon={copied ? <Check className="w-4 h-4" /> : <Copy className="w-4 h-4" />}>
                                {copied ? 'Copied' : 'Copy token'}
                            </Button>
                        </div>
                        <Button variant="ghost" size="sm" onClick={() => setCreated(null)}>Done</Button>
                    </div>
                )}

                <form onSubmit={create} className="grid grid-cols-1 sm:grid-cols-[1fr_auto] gap-3 items-end">
                    <Input label="Token name" value={label} onChange={e => setLabel(e.target.value)} maxLength={100} />
                    <Button type="submit" variant="secondary" isLoading={creating} leftIcon={<KeyRound className="w-4 h-4" />}>
                        Create token
                    </Button>
                </form>

                {loading ? (
                    <Loading label="Loading tokens…" />
                ) : tokens.length === 0 ? (
                    <Empty label="No tokens yet." />
                ) : (
                    <div className="overflow-x-auto">
                        <table className="w-full text-sm">
                            <caption className="sr-only">Front door tokens</caption>
                            <thead>
                                <tr className="text-left text-white/50 border-b border-white/10">
                                    <th scope="col" className="py-2 pr-4 font-medium">Name</th>
                                    <th scope="col" className="py-2 pr-4 font-medium">Token</th>
                                    <th scope="col" className="py-2 pr-4 font-medium">Created</th>
                                    <th scope="col" className="py-2 pr-4 font-medium">Last used</th>
                                    <th scope="col" className="py-2 pr-4 font-medium">Status</th>
                                    <th scope="col" className="py-2 font-medium"><span className="sr-only">Actions</span></th>
                                </tr>
                            </thead>
                            <tbody className="divide-y divide-white/[0.06]">
                                {tokens.map(t => (
                                    <tr key={t.id}>
                                        <td className="py-2 pr-4 text-white">{t.label || '—'}</td>
                                        <td className="py-2 pr-4 font-mono text-white/70">{t.token_prefix}…</td>
                                        <td className="py-2 pr-4 text-white/60">{formatDate(t.created_at) || '—'}</td>
                                        <td className="py-2 pr-4 text-white/60">{formatDate(t.last_used_at) || 'Never'}</td>
                                        <td className="py-2 pr-4">
                                            {isActive(t) ? <Chip tone="success">Active</Chip> : <Chip tone="neutral">Revoked</Chip>}
                                        </td>
                                        <td className="py-2 text-right">
                                            {isActive(t) && (
                                                <Button
                                                    variant="ghost"
                                                    size="sm"
                                                    onClick={() => revoke(t)}
                                                    disabled={revoking === t.id}
                                                    aria-label={`Revoke ${t.label || t.token_prefix}`}
                                                >
                                                    Revoke
                                                </Button>
                                            )}
                                        </td>
                                    </tr>
                                ))}
                            </tbody>
                        </table>
                    </div>
                )}
            </div>
        </Panel>
    );
}

export default function RegionalFrontDoor() {
    const switchDescId = useId();
    const [settings, setSettings] = useState<RegionalSettings>(DEFAULTS);
    const [form, setForm] = useState<Form>(toForm(DEFAULTS));
    const [members, setMembers] = useState<RegionalMember[]>([]);
    const [loading, setLoading] = useState(true);
    const [error, setError] = useState<string | null>(null);
    const [saving, setSaving] = useState(false);
    const [saved, setSaved] = useState(false);

    const load = useCallback(async () => {
        setError(null);
        try {
            const [s, m] = await Promise.all([api.getRegionalSettings(), api.getRegionalMembers()]);
            const merged: RegionalSettings = {
                ...DEFAULTS, ...(s || {}),
                area: { ...DEFAULTS.area, ...(s?.area || {}) },
                frontdoor: { ...DEFAULTS.frontdoor, ...(s?.frontdoor || {}) },
            };
            setSettings(merged);
            setForm(toForm(merged));
            setMembers(Array.isArray(m) ? m : []);
        } catch (err) {
            setError(errorText(err, 'Could not load settings'));
        } finally {
            setLoading(false);
        }
    }, []);
    useEffect(() => { load(); }, [load]);

    const set = <K extends keyof Form>(key: K, value: Form[K]) => {
        setForm(p => ({ ...p, [key]: value }));
        setSaved(false);
    };

    const roadOwners = parseJsonObject(form.road_owners);
    const aliases = parseJsonObject(form.category_aliases);
    const aliasesError = aliases.error
        ?? (aliases.value && Object.values(aliases.value).some(v => typeof v !== 'string') ? 'Values must be text' : undefined);

    const lat = parseNum(form.lat);
    const lng = parseNum(form.lng);
    const zoom = parseNum(form.zoom);
    const bboxParts = [form.minLng, form.minLat, form.maxLng, form.maxLat].map(parseNum);
    const overview = parseNum(form.overview_days);
    const bboxFilled = bboxParts.filter(v => v !== null).length;
    const centerError = lat === undefined || lng === undefined || ((lat === null) !== (lng === null)) ? 'Both, as numbers' : undefined;
    const bboxError = bboxParts.some(v => v === undefined) || (bboxFilled > 0 && bboxFilled < 4) ? 'All four, as numbers' : undefined;
    const zoomError = zoom === undefined || (zoom !== null && (zoom < 3 || zoom > 19)) ? '3 to 19' : undefined;
    const overviewError = overview === undefined || (overview !== null && (overview < 1 || overview > 366)) ? '1 to 366' : undefined;
    const templateError = hostnameTemplateError(form.town_hostname_template);
    const invalid = !!(templateError || roadOwners.error || aliasesError || centerError || bboxError || zoomError || overviewError);

    const save = async (e: React.FormEvent) => {
        e.preventDefault();
        if (invalid) return;
        setSaving(true);
        setError(null);
        const body: RegionalSettings = {
            ...settings,
            area: {
                ...settings.area,
                name: form.name.trim(),
                short_name: form.short_name.trim(),
                languages: textToList(form.languages),
                center: lat !== null && lng !== null ? [lat as number, lng as number] : null,
                zoom: (zoom as number | null) ?? DEFAULTS.area.zoom,
                bbox: bboxFilled === 4 ? (bboxParts as [number, number, number, number]) : null,
            },
            frontdoor: {
                ...settings.frontdoor,
                enabled: form.enabled,
                portal_member: form.portal_member || null,
                map_provider: form.map_provider || null,
                noindex: form.noindex,
            },
            road_owners: roadOwners.value as RegionalSettings['road_owners'],
            category_aliases: aliases.value as Record<string, string>,
            overview_days: (overview as number | null) ?? DEFAULTS.overview_days,
            town_hostname_template: form.town_hostname_template.trim() || null,
        };
        try {
            const result = await api.updateRegionalSettings(body);
            const next = result && typeof result === 'object' && 'frontdoor' in result ? result : body;
            setSettings(next);
            setForm(toForm(next));
            setSaved(true);
        } catch (err) {
            setError(errorText(err, 'Could not save'));
        } finally {
            setSaving(false);
        }
    };

    const portalOptions = [
        { value: '', label: 'None' },
        ...members.filter(m => m.kind === 'member' && !m.system).map(m => ({ value: m.slug, label: m.display_name })),
    ];

    return (
        <div className="space-y-6">
            <TabHeader title="Front door" />

            {loading ? (
                <Panel><Loading label="Loading settings…" /></Panel>
            ) : (
                <form onSubmit={save} className="space-y-6" noValidate>
                    <ErrorNote message={error} />

                    <Card className="space-y-4">
                        <div className="flex items-center justify-between gap-4">
                            <div>
                                <p className="text-sm font-medium text-white">Front door</p>
                                <p id={switchDescId} className="text-xs text-white/50 mt-1">{form.enabled ? 'On' : 'Off'}</p>
                            </div>
                            <Switch
                                on={form.enabled}
                                label="Front door"
                                aria-describedby={switchDescId}
                                onChange={() => set('enabled', !form.enabled)}
                            />
                        </div>
                        <label className="flex items-center gap-2.5 text-sm text-white/80 cursor-pointer">
                            <Checkbox checked={form.noindex} onChange={e => set('noindex', e.target.checked)} />
                            Hide from search engines
                        </label>
                    </Card>

                    <Card className="space-y-4">
                        <h2 className="text-lg font-semibold text-white">Service area</h2>
                        <div className="grid grid-cols-1 sm:grid-cols-2 gap-4">
                            <Input label="Name" value={form.name} onChange={e => set('name', e.target.value)} maxLength={200} />
                            <Input label="Short name" value={form.short_name} onChange={e => set('short_name', e.target.value)} maxLength={100} />
                        </div>
                        <Input label="Languages" value={form.languages} onChange={e => set('languages', e.target.value)} helperText="Comma-separated codes" className="font-mono" />
                        <div className="grid grid-cols-1 sm:grid-cols-2 gap-4">
                            <Select
                                label="Map provider"
                                value={form.map_provider}
                                onChange={e => set('map_provider', e.target.value as Form['map_provider'])}
                                options={PROVIDERS}
                            />
                            <Select
                                label="Portal member"
                                value={form.portal_member}
                                onChange={e => set('portal_member', e.target.value)}
                                options={portalOptions}
                            />
                        </div>
                        <fieldset className="space-y-2">
                            <legend className="block text-sm font-medium text-white/70 mb-2">Center</legend>
                            <div className="grid grid-cols-1 sm:grid-cols-3 gap-4">
                                <Input label="Latitude" inputMode="decimal" value={form.lat} onChange={e => set('lat', e.target.value)} error={centerError} />
                                <Input label="Longitude" inputMode="decimal" value={form.lng} onChange={e => set('lng', e.target.value)} />
                                <Input label="Zoom" inputMode="numeric" value={form.zoom} onChange={e => set('zoom', e.target.value)} error={zoomError} />
                            </div>
                        </fieldset>
                        <fieldset className="space-y-2">
                            <legend className="block text-sm font-medium text-white/70 mb-2">Bounds</legend>
                            <div className="grid grid-cols-2 sm:grid-cols-4 gap-4">
                                <Input label="West" inputMode="decimal" value={form.minLng} onChange={e => set('minLng', e.target.value)} error={bboxError} />
                                <Input label="South" inputMode="decimal" value={form.minLat} onChange={e => set('minLat', e.target.value)} />
                                <Input label="East" inputMode="decimal" value={form.maxLng} onChange={e => set('maxLng', e.target.value)} />
                                <Input label="North" inputMode="decimal" value={form.maxLat} onChange={e => set('maxLat', e.target.value)} />
                            </div>
                        </fieldset>
                        <Input label="Overview days" inputMode="numeric" value={form.overview_days} onChange={e => set('overview_days', e.target.value)} error={overviewError} />
                    </Card>

                    <Card className="space-y-4">
                        <h2 className="text-lg font-semibold text-white">New towns</h2>
                        <Input
                            label="New town address"
                            value={form.town_hostname_template}
                            onChange={e => set('town_hostname_template', e.target.value)}
                            error={templateError}
                            placeholder="{slug}.example.org"
                            className="font-mono"
                            maxLength={200}
                            autoComplete="off"
                        />
                    </Card>

                    <Card className="space-y-4">
                        <h2 className="text-lg font-semibold text-white">Routing</h2>
                        <Textarea
                            label="Road owners"
                            value={form.road_owners}
                            onChange={e => set('road_owners', e.target.value)}
                            error={roadOwners.error}
                            helperText="JSON"
                            className="font-mono text-sm min-h-[200px]"
                            spellCheck={false}
                        />
                        <Textarea
                            label="Category aliases"
                            value={form.category_aliases}
                            onChange={e => set('category_aliases', e.target.value)}
                            error={aliasesError}
                            helperText="JSON"
                            className="font-mono text-sm"
                            spellCheck={false}
                        />
                    </Card>

                    <div className="flex items-center justify-end gap-3">
                        {saved && <span role="status" className="text-sm text-green-300">Saved</span>}
                        <Button type="submit" isLoading={saving} disabled={invalid} leftIcon={<Save className="w-4 h-4" />}>
                            Save
                        </Button>
                    </div>
                </form>
            )}

            <HubTokens />
        </div>
    );
}
