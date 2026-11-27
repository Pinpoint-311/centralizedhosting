// @vitest-environment jsdom
import { describe, it, expect, beforeEach, afterEach, vi } from 'vitest';
import { render, screen, cleanup, waitFor, fireEvent, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';

window.scrollTo = (() => {}) as typeof window.scrollTo;

const api = vi.hoisted(() => ({
    getRegionalSettings: vi.fn(),
    updateRegionalSettings: vi.fn(),
    getRegionalMembers: vi.fn(),
    getRegionalHubTokens: vi.fn(),
    createRegionalHubToken: vi.fn(),
    revokeRegionalHubToken: vi.fn(),
}));
vi.mock('../../services/api', () => ({ api, default: api }));

const dialog = vi.hoisted(() => ({ confirm: vi.fn(), alert: vi.fn() }));
vi.mock('../DialogProvider', () => ({ useDialog: () => dialog }));

import RegionalFrontDoor, { parseJsonObject, hostnameTemplateError } from './RegionalFrontDoor';

const settings = {
    area: { name: 'Service area', short_name: 'Area', bbox: [-75, 40, -74, 41], center: [40.5, -74.5], zoom: 11, languages: ['en', 'es'], demo_banner: null },
    frontdoor: { enabled: false, portal_member: null, map_provider: null, noindex: false },
    road_owners: { owner_a: { member: 'alpha' } },
    category_aliases: {},
    overview_days: 90,
};
const members = [
    { id: 1, slug: 'alpha', kind: 'member', display_name: 'Alpha' },
    { id: 2, slug: 'beta', kind: 'non_member', display_name: 'Beta' },
];
const SECRET = 'hub-token-plaintext-value-0123456789';

beforeEach(() => {
    api.getRegionalSettings.mockResolvedValue(settings);
    api.getRegionalMembers.mockResolvedValue(members);
    api.getRegionalHubTokens.mockResolvedValue([
        { id: 1, label: 'Primary', token_prefix: 'Ab12Cd34', created_by: 'admin', created_at: '2026-11-01T00:00:00Z', last_used_at: null, revoked_at: null },
    ]);
});
afterEach(() => { cleanup(); vi.clearAllMocks(); });

describe('parseJsonObject', () => {
    it('accepts objects and explains everything else', () => {
        expect(parseJsonObject('{"a": 1}').value).toEqual({ a: 1 });
        expect(parseJsonObject('').value).toEqual({});
        expect(parseJsonObject('[1]').error).toBe('Must be a JSON object');
        expect(parseJsonObject('{').error).toMatch(/^Invalid JSON/);
    });
});

describe('RegionalFrontDoor', () => {
    it('loads settings, offers only members as the portal member, and saves', async () => {
        api.updateRegionalSettings.mockImplementation(async (b: unknown) => b);
        render(<RegionalFrontDoor />);
        const name = await screen.findByLabelText('Name') as HTMLInputElement;
        expect(name.value).toBe('Service area');
        const portal = screen.getByLabelText('Portal member') as HTMLSelectElement;
        expect(Array.from(portal.options).map(o => o.textContent)).toEqual(['None', 'Alpha']);

        const toggle = screen.getByRole('switch', { name: 'Front door' });
        expect(toggle.getAttribute('aria-checked')).toBe('false');
        await userEvent.click(toggle);
        expect(toggle.getAttribute('aria-checked')).toBe('true');
        fireEvent.change(portal, { target: { value: 'alpha' } });
        fireEvent.change(screen.getByLabelText('Map provider'), { target: { value: 'esri' } });

        await userEvent.click(screen.getByRole('button', { name: 'Save' }));
        await waitFor(() => expect(api.updateRegionalSettings).toHaveBeenCalled());
        const body = api.updateRegionalSettings.mock.calls[0][0];
        expect(body.frontdoor).toEqual({ enabled: true, portal_member: 'alpha', map_provider: 'esri', noindex: false });
        expect(body.area).toMatchObject({ name: 'Service area', languages: ['en', 'es'], center: [40.5, -74.5], bbox: [-75, 40, -74, 41], zoom: 11 });
        expect(body.road_owners).toEqual({ owner_a: { member: 'alpha' } });
        expect(await screen.findByText('Saved')).toBeTruthy();
    });

    it('checks and saves the new town address', async () => {
        expect(hostnameTemplateError('')).toBeUndefined();
        expect(hostnameTemplateError('{slug}.towns.example.org')).toBeUndefined();
        expect(hostnameTemplateError('towns.example.org')).toBe('Must contain {slug}');
        expect(hostnameTemplateError('https://{slug}.example.org')).toBe('Host name only, no https://');

        api.getRegionalSettings.mockResolvedValue({ ...settings, town_hostname_template: '{slug}.old.example.org' });
        api.updateRegionalSettings.mockImplementation(async (b: unknown) => b);
        render(<RegionalFrontDoor />);
        const field = await screen.findByLabelText('New town address') as HTMLInputElement;
        expect(field.value).toBe('{slug}.old.example.org');
        fireEvent.change(field, { target: { value: 'towns.example.org' } });
        expect(screen.getByText('Must contain {slug}')).toBeTruthy();
        expect((screen.getByRole('button', { name: 'Save' }) as HTMLButtonElement).disabled).toBe(true);
        fireEvent.change(field, { target: { value: '{slug}.towns.example.org' } });
        await userEvent.click(screen.getByRole('button', { name: 'Save' }));
        await waitFor(() => expect(api.updateRegionalSettings).toHaveBeenCalled());
        expect(api.updateRegionalSettings.mock.calls[0][0].town_hostname_template).toBe('{slug}.towns.example.org');
    });

    it('blocks saving invalid JSON and says why', async () => {
        render(<RegionalFrontDoor />);
        const roads = await screen.findByLabelText('Road owners');
        fireEvent.change(roads, { target: { value: '{ not json' } });
        expect(screen.getByText(/^Invalid JSON/)).toBeTruthy();
        expect((screen.getByRole('button', { name: 'Save' }) as HTMLButtonElement).disabled).toBe(true);
        expect(roads.getAttribute('aria-invalid')).toBe('true');
    });

    it('shows a new hub token once with a copy button', async () => {
        api.createRegionalHubToken.mockResolvedValue({
            id: 2, label: 'Spare', token_prefix: SECRET.slice(0, 8), created_by: 'admin', created_at: null, last_used_at: null, revoked_at: null, token: SECRET,
        });
        const writeText = vi.fn().mockResolvedValue(undefined);
        Object.assign(navigator, { clipboard: { writeText } });
        render(<RegionalFrontDoor />);
        expect(await screen.findByText('Ab12Cd34…')).toBeTruthy();
        await userEvent.type(screen.getByLabelText('Token name'), 'Spare');
        await userEvent.click(screen.getByRole('button', { name: 'Create token' }));
        await waitFor(() => expect(api.createRegionalHubToken).toHaveBeenCalledWith('Spare'));
        const panel = await screen.findByTestId('hub-new-token');
        expect(panel.textContent).toContain(SECRET);
        await userEvent.click(within(panel).getByRole('button', { name: 'Copy token' }));
        expect(writeText).toHaveBeenCalledWith(SECRET);
        expect(screen.getByRole('table', { name: 'Front door tokens' }).textContent).not.toContain(SECRET);
        await userEvent.click(within(panel).getByRole('button', { name: 'Done' }));
        expect(document.body.textContent).not.toContain(SECRET);
    });

    it('revokes a token after confirming', async () => {
        dialog.confirm.mockResolvedValue(true);
        api.revokeRegionalHubToken.mockResolvedValue({
            id: 1, label: 'Primary', token_prefix: 'Ab12Cd34', created_by: 'admin', created_at: null, last_used_at: null, revoked_at: '2026-11-24T00:00:00Z',
        });
        render(<RegionalFrontDoor />);
        await userEvent.click(await screen.findByRole('button', { name: 'Revoke Primary' }));
        await waitFor(() => expect(api.revokeRegionalHubToken).toHaveBeenCalledWith(1));
        expect(await screen.findByText('Revoked')).toBeTruthy();
    });
});
