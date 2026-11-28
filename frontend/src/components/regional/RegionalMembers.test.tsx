// @vitest-environment jsdom
import { describe, it, expect, beforeEach, afterEach, vi } from 'vitest';
import { render, screen, cleanup, waitFor, within, fireEvent, act } from '@testing-library/react';
import userEvent from '@testing-library/user-event';

window.scrollTo = (() => {}) as typeof window.scrollTo;

const api = vi.hoisted(() => ({
    getRegionalMembers: vi.fn(),
    createRegionalMember: vi.fn(),
    updateRegionalMember: vi.fn(),
    deleteRegionalMember: vi.fn(),
    setRegionalMemberKey: vi.fn(),
    deleteRegionalMemberKey: vi.fn(),
    checkRegionalMember: vi.fn(),
    issueRegionalMemberLinkToken: vi.fn(),
    deleteRegionalMemberLinkToken: vi.fn(),
    uploadImage: vi.fn(),
    getRegionalOperations: vi.fn(),
    getRegionalSettings: vi.fn(),
    createRegionalOperation: vi.fn(),
    createRegionalTown: vi.fn(),
}));
vi.mock('../../services/api', () => ({ api, default: api }));

const dialog = vi.hoisted(() => ({ confirm: vi.fn(), alert: vi.fn() }));
vi.mock('../DialogProvider', () => ({ useDialog: () => dialog }));

import RegionalMembers, { TOWN_POLL_MS } from './RegionalMembers';

const base = {
    municipality: null, is_host_agency: false, base_url: null, public_url: null, color: '#6366f1',
    phone: null, email: null, website: null, note: null, aliases: [], road_categories: [], seal_url: null,
    has_api_key: false, sort_order: 0, created_at: null, updated_at: null,
};
const alpha = { ...base, id: 1, slug: 'alpha', kind: 'member' as const, display_name: 'Alpha', has_api_key: true, base_url: 'http://alpha.internal' };
const beta = { ...base, id: 2, slug: 'beta', kind: 'non_member' as const, display_name: 'Beta' };
const gamma = { ...base, id: 3, slug: 'gamma', kind: 'agency' as const, display_name: 'Gamma' };

beforeEach(() => {
    api.getRegionalMembers.mockResolvedValue([alpha, beta, gamma]);
    api.getRegionalOperations.mockResolvedValue([]);
    api.getRegionalSettings.mockResolvedValue({});
});
afterEach(() => { cleanup(); vi.clearAllMocks(); vi.useRealTimers(); });

describe('RegionalMembers', () => {
    it('groups members by kind and shows whether a key is stored', async () => {
        render(<RegionalMembers />);
        const members = await screen.findByRole('region', { name: 'Members' });
        expect(within(members).getByText('Alpha')).toBeTruthy();
        expect(within(members).getByText('Key stored')).toBeTruthy();
        expect(within(screen.getByRole('region', { name: 'Non-participating' })).getByText('Beta')).toBeTruthy();
        expect(within(screen.getByRole('region', { name: 'Other agencies' })).getByText('Gamma')).toBeTruthy();
        // Check is offered only where there is an instance to probe.
        expect(screen.getAllByRole('button', { name: /^Check / })).toHaveLength(1);
    });

    it('checks a member and shows the result as badges', async () => {
        api.checkRegionalMember.mockResolvedValue({ reachable: true, version: '1.2.3', key: 'invalid', sharing: false, checked_at: null });
        render(<RegionalMembers />);
        await userEvent.click(await screen.findByRole('button', { name: 'Check Alpha' }));
        expect(api.checkRegionalMember).toHaveBeenCalledWith(1);
        const result = await screen.findByRole('status', { name: 'Check result' });
        expect(result.textContent).toContain('Reachable');
        expect(result.textContent).toContain('1.2.3');
        expect(result.textContent).toContain('Key invalid');
        expect(result.textContent).toContain('Sharing off');
        // The result sits in that member's own card.
        expect(within(screen.getByText('Alpha', { exact: true }).closest('li') as HTMLElement).getByRole('status', { name: 'Check result' })).toBe(result);
    });

    it('sums up members in tiles and shows contact details on the lighter cards', async () => {
        const external = { ...alpha, id: 4, slug: 'delta', display_name: 'Delta', has_api_key: false,
            system: { provider: 'seeclickfix' as const, portal_url: 'https://seeclickfix.com/web_portal/abcdef', organizations: ['Delta'] } };
        const hostedTown = { ...alpha, id: 6, slug: 'epsilon', display_name: 'Epsilon', hosting: { state: 'active', hostname: 'epsilon.example.org' } };
        api.getRegionalMembers.mockResolvedValue([
            alpha, external, hostedTown,
            { ...beta, phone: '555-0101', website: 'https://beta.example.org' }, gamma,
        ]);
        render(<RegionalMembers />);
        await screen.findByRole('region', { name: 'Members' });
        const tile = (label: string) => screen.getByText(label, { exact: true }).previousElementSibling?.textContent;
        expect(tile('On Pinpoint')).toBe('2');
        expect(tile('On SeeClickFix')).toBe('1');
        expect(tile('Hosted here')).toBe('1');
        expect(tile('Not participating')).toBe('1');
        const betaCard = within(screen.getByText('Beta', { exact: true }).closest('li') as HTMLElement);
        expect(betaCard.getByText('555-0101')).toBeTruthy();
        expect(betaCard.getByText('https://beta.example.org')).toBeTruthy();
        expect(betaCard.getByRole('button', { name: 'Edit Beta' })).toBeTruthy();
        expect(betaCard.getByRole('button', { name: 'Delete Beta' })).toBeTruthy();
    });

    it('sets the key through a password field and never shows a stored key', async () => {
        api.setRegionalMemberKey.mockResolvedValue({ ...alpha, has_api_key: true });
        render(<RegionalMembers />);
        await userEvent.click(await screen.findByRole('button', { name: 'Edit Alpha' }));
        const field = await screen.findByLabelText('Front door key') as HTMLInputElement;
        expect(field.type).toBe('password');
        expect(field.value).toBe('');
        await userEvent.type(field, 'secret-key');
        await userEvent.click(screen.getByRole('button', { name: 'Save key' }));
        await waitFor(() => expect(api.setRegionalMemberKey).toHaveBeenCalledWith(1, 'secret-key'));
        expect(field.value).toBe('');
        expect(screen.getByRole('button', { name: 'Remove key' })).toBeTruthy();
    });

    it('shows only the fields for the kind', async () => {
        render(<RegionalMembers />);
        await userEvent.click(await screen.findByRole('button', { name: 'Add member' }));
        const dialogEl = await screen.findByRole('dialog');
        expect(within(dialogEl).getByLabelText('Internal address')).toBeTruthy();
        expect(within(dialogEl).queryByLabelText('Reporting tool')).toBeNull();
        fireEvent.change(within(dialogEl).getByLabelText('Kind'), { target: { value: 'non_member' } });
        expect(within(dialogEl).queryByLabelText('Internal address')).toBeNull();
        expect(within(dialogEl).queryByLabelText('Front door key')).toBeNull();
        expect(within(dialogEl).getByLabelText('Reporting tool')).toBeTruthy();
        expect(within(dialogEl).getByLabelText('Reporting tool link')).toBeTruthy();
    });

    it('creates a member with the fields for its kind', async () => {
        api.createRegionalMember.mockResolvedValue({ ...gamma, id: 9, slug: 'delta', display_name: 'Delta' });
        render(<RegionalMembers />);
        await userEvent.click(await screen.findByRole('button', { name: 'Add member' }));
        const dialogEl = await screen.findByRole('dialog');
        fireEvent.change(within(dialogEl).getByLabelText('Kind'), { target: { value: 'agency' } });
        await userEvent.type(within(dialogEl).getByLabelText(/^Name/), 'Delta');
        await userEvent.type(within(dialogEl).getByLabelText(/^ID/), 'delta');
        await userEvent.click(within(dialogEl).getByRole('button', { name: 'Add member' }));
        await waitFor(() => expect(api.createRegionalMember).toHaveBeenCalled());
        const body = api.createRegionalMember.mock.calls[0][0];
        expect(body).toMatchObject({ kind: 'agency', slug: 'delta', display_name: 'Delta' });
        expect(body).not.toHaveProperty('base_url');
        expect(body).not.toHaveProperty('municipality');
    });

    it('asks before deleting', async () => {
        dialog.confirm.mockResolvedValueOnce(false).mockResolvedValueOnce(true);
        api.deleteRegionalMember.mockResolvedValue(undefined);
        render(<RegionalMembers />);
        await userEvent.click(await screen.findByRole('button', { name: 'Delete Beta' }));
        expect(dialog.confirm).toHaveBeenCalledTimes(1);
        expect(api.deleteRegionalMember).not.toHaveBeenCalled();
        await userEvent.click(screen.getByRole('button', { name: 'Delete Beta' }));
        await waitFor(() => expect(api.deleteRegionalMember).toHaveBeenCalledWith(2));
        await waitFor(() => expect(screen.queryByText('Beta')).toBeNull());
    });

    it('shows a Link token badge and offers the action on members only', async () => {
        api.getRegionalMembers.mockResolvedValue([{ ...alpha, has_link_token: true }, beta, gamma]);
        render(<RegionalMembers />);
        const members = await screen.findByRole('region', { name: 'Members' });
        expect(within(members).getByText('Link token', { selector: 'span *, span' })).toBeTruthy();
        expect(screen.getAllByRole('button', { name: /^Link token for / })).toHaveLength(1);
    });

    it('issues a link token and shows it once with a copy button', async () => {
        api.issueRegionalMemberLinkToken.mockResolvedValue({ token: 'lt_secret' });
        const writeText = vi.fn().mockResolvedValue(undefined);
        Object.defineProperty(navigator, 'clipboard', { value: { writeText }, configurable: true });
        render(<RegionalMembers />);
        await userEvent.click(await screen.findByRole('button', { name: 'Link token for Alpha' }));
        const dialogEl = await screen.findByRole('dialog');
        await userEvent.click(within(dialogEl).getByRole('button', { name: 'Issue' }));
        await waitFor(() => expect(api.issueRegionalMemberLinkToken).toHaveBeenCalledWith(1));
        // No existing token: nothing to confirm.
        expect(dialog.confirm).not.toHaveBeenCalled();
        expect((await within(dialogEl).findByTestId('link-new-token')).textContent).toContain('lt_secret');
        await userEvent.click(within(dialogEl).getByRole('button', { name: 'Copy token' }));
        expect(writeText).toHaveBeenCalledWith('lt_secret');
        await userEvent.click(within(dialogEl).getByRole('button', { name: 'Done' }));
        // Closed: the token is gone, the badge stays.
        await waitFor(() => expect(screen.queryByText('lt_secret')).toBeNull());
        const members = screen.getByRole('region', { name: 'Members' });
        expect(within(members).getByText('Link token', { selector: 'span *, span' })).toBeTruthy();
    });

    it('confirms before replacing a token, and revokes', async () => {
        api.getRegionalMembers.mockResolvedValue([{ ...alpha, has_link_token: true }, beta, gamma]);
        api.issueRegionalMemberLinkToken.mockResolvedValue({ token: 'lt_new' });
        api.deleteRegionalMemberLinkToken.mockResolvedValue(undefined);
        dialog.confirm.mockResolvedValueOnce(false).mockResolvedValueOnce(true);
        render(<RegionalMembers />);
        await userEvent.click(await screen.findByRole('button', { name: 'Link token for Alpha' }));
        const dialogEl = await screen.findByRole('dialog');
        await userEvent.click(within(dialogEl).getByRole('button', { name: 'Replace' }));
        expect(dialog.confirm).toHaveBeenCalledTimes(1);
        expect(api.issueRegionalMemberLinkToken).not.toHaveBeenCalled();
        await userEvent.click(within(dialogEl).getByRole('button', { name: 'Revoke' }));
        await waitFor(() => expect(api.deleteRegionalMemberLinkToken).toHaveBeenCalledWith(1));
        expect(await within(dialogEl).findByText('No token')).toBeTruthy();
        expect(within(dialogEl).getByRole('button', { name: 'Issue' })).toBeTruthy();
    });

    describe('members on another system', () => {
        const portal = 'https://seeclickfix.com/web_portal/AbC123xyz';
        const lakemoor = {
            ...base, id: 4, slug: 'lakemoor', kind: 'member' as const, display_name: 'Lakemoor',
            public_url: `${portal}/issues/map`,
            system: { provider: 'seeclickfix' as const, portal_url: portal, organizations: ['Lakemoor Township'] },
        };

        it('shows the system on each member and no Pinpoint actions for another system', async () => {
            api.getRegionalMembers.mockResolvedValue([alpha, lakemoor, beta, gamma]);
            render(<RegionalMembers />);
            const members = await screen.findByRole('region', { name: 'Members' });
            expect(within(members).getByText('SeeClickFix')).toBeTruthy();
            expect(within(members).getByText('Pinpoint')).toBeTruthy();
            expect(within(members).getAllByText(/Key stored|No key/)).toHaveLength(1);
            expect(screen.queryByRole('button', { name: 'Check Lakemoor' })).toBeNull();
            expect(screen.queryByRole('button', { name: 'Link token for Lakemoor' })).toBeNull();
            expect(screen.getByRole('button', { name: 'Check Alpha' })).toBeTruthy();
        });

        it('swaps the address and key fields for the portal link and organizations', async () => {
            render(<RegionalMembers />);
            await userEvent.click(await screen.findByRole('button', { name: 'Add member' }));
            const dialogEl = await screen.findByRole('dialog');
            expect(within(dialogEl).queryByLabelText(/^Portal link/)).toBeNull();
            fireEvent.change(within(dialogEl).getByLabelText('System'), { target: { value: 'seeclickfix' } });
            expect(within(dialogEl).getByLabelText(/^Portal link/)).toBeTruthy();
            expect(within(dialogEl).getByLabelText(/^Organizations/)).toBeTruthy();
            expect(within(dialogEl).queryByLabelText('Internal address')).toBeNull();
            expect(within(dialogEl).queryByLabelText('Front door key')).toBeNull();
            expect(within(dialogEl).queryByText('Host agency')).toBeNull();
        });

        it('creates a SeeClickFix member with its portal and organizations, and no address or key', async () => {
            api.createRegionalMember.mockResolvedValue({ ...lakemoor, id: 9 });
            render(<RegionalMembers />);
            await userEvent.click(await screen.findByRole('button', { name: 'Add member' }));
            const dialogEl = await screen.findByRole('dialog');
            await userEvent.type(within(dialogEl).getByLabelText(/^Name(?! in)/), 'Lakemoor');
            await userEvent.type(within(dialogEl).getByLabelText(/^ID/), 'lakemoor');
            await userEvent.type(within(dialogEl).getByLabelText('Internal address'), 'http://lakemoor-api:8000');
            fireEvent.change(within(dialogEl).getByLabelText('System'), { target: { value: 'seeclickfix' } });
            const submit = within(dialogEl).getByRole('button', { name: 'Add member' }) as HTMLButtonElement;
            expect(submit.disabled).toBe(true);
            await userEvent.type(within(dialogEl).getByLabelText(/^Portal link/), 'https://example.com/x');
            expect(await within(dialogEl).findByText(/Use https:\/\/seeclickfix\.com/)).toBeTruthy();
            await userEvent.clear(within(dialogEl).getByLabelText(/^Portal link/));
            await userEvent.type(within(dialogEl).getByLabelText(/^Portal link/), portal);
            await userEvent.type(within(dialogEl).getByLabelText(/^Organizations/), 'Lakemoor Township{enter}{enter}Lakemoor Water ');
            expect(submit.disabled).toBe(false);
            await userEvent.click(submit);
            await waitFor(() => expect(api.createRegionalMember).toHaveBeenCalled());
            const body = api.createRegionalMember.mock.calls[0][0];
            expect(body).toMatchObject({
                kind: 'member', slug: 'lakemoor',
                system: { provider: 'seeclickfix', portal_url: portal, organizations: ['Lakemoor Township', 'Lakemoor Water'] },
            });
            expect(body).not.toHaveProperty('base_url');
            expect(body).not.toHaveProperty('is_host_agency');
            expect(api.setRegionalMemberKey).not.toHaveBeenCalled();
        });

        it('edits an existing one and can switch it back to Pinpoint', async () => {
            api.getRegionalMembers.mockResolvedValue([lakemoor]);
            api.updateRegionalMember.mockResolvedValue({ ...lakemoor, system: null });
            render(<RegionalMembers />);
            await userEvent.click(await screen.findByRole('button', { name: 'Edit Lakemoor' }));
            const dialogEl = await screen.findByRole('dialog');
            expect((within(dialogEl).getByLabelText(/^Portal link/) as HTMLInputElement).value).toBe(portal);
            expect((within(dialogEl).getByLabelText(/^Organizations/) as HTMLTextAreaElement).value).toBe('Lakemoor Township');
            fireEvent.change(within(dialogEl).getByLabelText('System'), { target: { value: '' } });
            expect(within(dialogEl).getByLabelText('Internal address')).toBeTruthy();
            await userEvent.click(within(dialogEl).getByRole('button', { name: 'Save' }));
            await waitFor(() => expect(api.updateRegionalMember).toHaveBeenCalled());
            expect(api.updateRegionalMember.mock.calls[0][1]).toMatchObject({ system: null });
        });
    });
    describe('hosted towns', () => {
        const TEMPLATE = '{slug}.towns.example.org';
        const birchfield = { ...base, id: 5, slug: 'birchfield', kind: 'non_member' as const, display_name: 'Birchfield',
            municipality: 'Birchfield Twp', phone: '555-0100', color: '#123456' };
        const hosted = (id: number, name: string, state: string, extra: Record<string, unknown> = {}) => ({
            ...base, id, slug: name.toLowerCase(), kind: 'member' as const, display_name: name,
            hosting: { state, hostname: `${name.toLowerCase()}.towns.example.org`, since: '2026-11-01T00:00:00Z', ...extra },
        });
        const opFor = (over: Record<string, unknown>) => ({
            id: 70, member_id: 10, kind: 'provision', tag: null, reason: null, status: 'running',
            requested_by: 'ben', approved_by: 'ana', claimed_at: '2026-11-20T10:00:00Z', lease_expires_at: null,
            finished_at: null, outcome: null, message: null, created_at: '2026-11-20T10:00:00Z', updated_at: null,
            steps: [], ...over,
        });

        it('offers New town next to Add member', async () => {
            render(<RegionalMembers />);
            expect(await screen.findByRole('button', { name: 'New town' })).toBeTruthy();
            expect(screen.getByRole('button', { name: 'Add member' })).toBeTruthy();
        });

        it('prefills from an existing town, shows the address it will get, and files it', async () => {
            api.getRegionalSettings.mockResolvedValue({ town_hostname_template: TEMPLATE });
            api.getRegionalMembers
                .mockResolvedValueOnce([alpha, birchfield])
                .mockResolvedValue([alpha, { ...birchfield, hosting: { state: 'pending' } }]);
            api.createRegionalTown.mockResolvedValue({});
            render(<RegionalMembers />);
            await userEvent.click(await screen.findByRole('button', { name: 'New town' }));
            const dialogEl = await screen.findByRole('dialog');
            const existing = within(dialogEl).getByLabelText('Existing town') as HTMLSelectElement;
            // Only non-participating rows can be converted.
            expect(Array.from(existing.options).map(o => o.textContent)).toEqual(['None (new)', 'Birchfield']);
            expect(within(dialogEl).getByTestId('town-address').textContent).toContain('{slug}.towns.example.org');

            fireEvent.change(existing, { target: { value: '5' } });
            expect((within(dialogEl).getByLabelText(/^Name(?! in)/) as HTMLInputElement).value).toBe('Birchfield');
            expect((within(dialogEl).getByLabelText('Name in boundary data') as HTMLInputElement).value).toBe('Birchfield Twp');
            expect((within(dialogEl).getByLabelText('Phone') as HTMLInputElement).value).toBe('555-0100');
            expect((within(dialogEl).getByLabelText(/^ID/) as HTMLInputElement).value).toBe('birchfield');
            expect(within(dialogEl).getByTestId('town-address').textContent).toContain('birchfield.towns.example.org');

            await userEvent.type(within(dialogEl).getByLabelText('Admin email'), 'clerk@birchfield.example');
            await userEvent.click(within(dialogEl).getByRole('button', { name: 'Request' }));
            await waitFor(() => expect(api.createRegionalTown).toHaveBeenCalled());
            expect(api.createRegionalTown.mock.calls[0][0]).toEqual({
                display_name: 'Birchfield', slug: 'birchfield', municipality: 'Birchfield Twp', color: '#123456',
                phone: '555-0100', admin_email: 'clerk@birchfield.example', from_member_id: 5,
            });
            expect((await screen.findByRole('status')).textContent).toBe('Set up Birchfield: waiting for approval');
            expect(within(screen.getByRole('region', { name: 'Non-participating' })).getByText('Setting up')).toBeTruthy();
        });

        it('files a brand-new town with the typed fields and its own address', async () => {
            api.getRegionalSettings.mockResolvedValue({ town_hostname_template: TEMPLATE });
            api.createRegionalTown.mockResolvedValue({});
            render(<RegionalMembers />);
            await userEvent.click(await screen.findByRole('button', { name: 'New town' }));
            const dialogEl = await screen.findByRole('dialog');
            await userEvent.type(within(dialogEl).getByLabelText(/^Name(?! in)/), 'Lakemoor');
            await userEvent.type(within(dialogEl).getByLabelText(/^ID/), 'lakemoor');
            expect(within(dialogEl).getByTestId('town-address').textContent).toContain('lakemoor.towns.example.org');
            await userEvent.type(within(dialogEl).getByLabelText('Admin email'), 'not-an-email');
            const submit = within(dialogEl).getByRole('button', { name: 'Request' }) as HTMLButtonElement;
            expect(submit.disabled).toBe(true);
            await userEvent.clear(within(dialogEl).getByLabelText('Admin email'));
            expect(submit.disabled).toBe(false);
            await userEvent.click(submit);
            await waitFor(() => expect(api.createRegionalTown).toHaveBeenCalled());
            const body = api.createRegionalTown.mock.calls[0][0];
            expect(body).toMatchObject({ display_name: 'Lakemoor', slug: 'lakemoor', admin_email: null, phone: null });
            expect(body).not.toHaveProperty('from_member_id');
        });

        it('points to Front door settings when no town address is set', async () => {
            render(<RegionalMembers />);
            await userEvent.click(await screen.findByRole('button', { name: 'New town' }));
            const dialogEl = await screen.findByRole('dialog');
            await userEvent.type(within(dialogEl).getByLabelText(/^Name(?! in)/), 'Lakemoor');
            await userEvent.type(within(dialogEl).getByLabelText(/^ID/), 'lakemoor');
            expect(within(dialogEl).getByText(/No town address set/)).toBeTruthy();
            expect(within(dialogEl).getByRole('link', { name: 'Front door settings' }).getAttribute('href')).toBe('#frontdoor');
            expect((within(dialogEl).getByRole('button', { name: 'Request' }) as HTMLButtonElement).disabled).toBe(true);
        });

        it('shows a chip per hosting state and the hostname', async () => {
            api.getRegionalMembers.mockResolvedValue([
                hosted(10, 'Lakemoor', 'pending'), hosted(11, 'Aspen', 'provisioning'), hosted(12, 'Birchfield', 'active'),
                hosted(13, 'Cobalt', 'suspended'), hosted(14, 'Dunmore', 'failed'),
                { ...hosted(15, 'Elmstead', 'decommissioned', { archive: { ref: 'elmstead.ppa', kept_until: '2027-02-01' } }), kind: 'non_member' as const },
            ]);
            render(<RegionalMembers />);
            const members = await screen.findByRole('region', { name: 'Members' });
            const row = (name: string) => within(screen.getByText(name).closest('li') as HTMLElement);
            expect(row('Lakemoor').getByText('Setting up')).toBeTruthy();
            expect(row('Aspen').getByText('Setting up')).toBeTruthy();
            expect(row('Birchfield').getByText('Hosted')).toBeTruthy();
            expect(row('Cobalt').getByText('Suspended')).toBeTruthy();
            expect(row('Dunmore').getByText('Failed')).toBeTruthy();
            expect(row('Elmstead').getByText('Retired')).toBeTruthy();
            expect(row('Elmstead').getByText(/Archive kept until/)).toBeTruthy();
            expect(within(members).getByText('birchfield.towns.example.org')).toBeTruthy();
            // Lifecycle actions only where they apply.
            expect(screen.getAllByRole('button', { name: /^Suspend / }).map(b => b.getAttribute('aria-label'))).toEqual(['Suspend Birchfield']);
            expect(screen.getAllByRole('button', { name: /^Resume / }).map(b => b.getAttribute('aria-label'))).toEqual(['Resume Cobalt']);
            expect(screen.getAllByRole('button', { name: /^Decommission / }).map(b => b.getAttribute('aria-label'))).toEqual(['Decommission Cobalt']);
        });

        it('suspends and resumes after confirming', async () => {
            api.getRegionalMembers.mockResolvedValue([hosted(12, 'Birchfield', 'active'), hosted(13, 'Cobalt', 'suspended')]);
            api.createRegionalOperation.mockResolvedValue({});
            dialog.confirm.mockResolvedValue(true);
            render(<RegionalMembers />);
            await userEvent.click(await screen.findByRole('button', { name: 'Suspend Birchfield' }));
            await waitFor(() => expect(api.createRegionalOperation).toHaveBeenCalledWith({ member_id: 12, kind: 'suspend' }));
            expect(dialog.confirm.mock.calls[0][0].message).toContain('Suspend Birchfield');
            expect((await screen.findByRole('status')).textContent).toBe('Suspend Birchfield: waiting for approval');

            await userEvent.click(screen.getByRole('button', { name: 'Resume Cobalt' }));
            await waitFor(() => expect(api.createRegionalOperation).toHaveBeenCalledWith({ member_id: 13, kind: 'resume' }));
        });

        it('retries the setup of a failed town', async () => {
            api.getRegionalMembers.mockResolvedValue([hosted(14, 'Dunmore', 'failed')]);
            api.createRegionalOperation.mockResolvedValue({});
            dialog.confirm.mockResolvedValue(true);
            render(<RegionalMembers />);
            await userEvent.click(await screen.findByRole('button', { name: 'Retry setup of Dunmore' }));
            await waitFor(() => expect(api.createRegionalOperation).toHaveBeenCalledWith({ member_id: 14, kind: 'provision' }));
            expect((await screen.findByRole('status')).textContent).toBe('Set up Dunmore: waiting for approval');
        });

        it('files nothing when the suspend confirm is declined', async () => {
            api.getRegionalMembers.mockResolvedValue([hosted(12, 'Birchfield', 'active')]);
            dialog.confirm.mockResolvedValue(false);
            render(<RegionalMembers />);
            await userEvent.click(await screen.findByRole('button', { name: 'Suspend Birchfield' }));
            await waitFor(() => expect(dialog.confirm).toHaveBeenCalled());
            expect(api.createRegionalOperation).not.toHaveBeenCalled();
        });

        it('enables Decommission only once the exact name is typed, then sends it as confirm', async () => {
            api.getRegionalMembers.mockResolvedValue([hosted(13, 'Cobalt', 'suspended')]);
            api.getRegionalSettings.mockResolvedValue({ town_archive_days: 90 });
            api.createRegionalOperation.mockResolvedValue({});
            render(<RegionalMembers />);
            await userEvent.click(await screen.findByRole('button', { name: 'Decommission Cobalt' }));
            const dialogEl = await screen.findByRole('dialog');
            expect(within(dialogEl).getByText(/goes offline for good/).textContent).toContain('90 days');
            const go = within(dialogEl).getByRole('button', { name: 'Decommission' }) as HTMLButtonElement;
            const field = within(dialogEl).getByLabelText('Type Cobalt to confirm');
            expect(go.disabled).toBe(true);
            await userEvent.type(field, 'cobalt');
            expect(go.disabled).toBe(true);
            await userEvent.clear(field);
            await userEvent.type(field, 'Cobal');
            expect(go.disabled).toBe(true);
            await userEvent.type(field, 't');
            expect(go.disabled).toBe(false);
            await userEvent.click(go);
            await waitFor(() => expect(api.createRegionalOperation).toHaveBeenCalledWith({ member_id: 13, kind: 'decommission', confirm: 'Cobalt' }));
            expect((await screen.findByRole('status')).textContent).toBe('Decommission Cobalt: waiting for approval');
            await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull());
        });

        it('shows a name mismatch from the server', async () => {
            api.getRegionalMembers.mockResolvedValue([hosted(13, 'Cobalt', 'suspended')]);
            api.createRegionalOperation.mockRejectedValue(Object.assign(new Error('x'), { status: 422, detail: { error: 'confirm_mismatch' } }));
            render(<RegionalMembers />);
            await userEvent.click(await screen.findByRole('button', { name: 'Decommission Cobalt' }));
            const dialogEl = await screen.findByRole('dialog');
            await userEvent.type(within(dialogEl).getByLabelText('Type Cobalt to confirm'), 'Cobalt');
            await userEvent.click(within(dialogEl).getByRole('button', { name: 'Decommission' }));
            expect((await within(dialogEl).findByRole('alert')).textContent).toContain('Name does not match.');
        });

        it('shows the live steps of a running operation and polls only while one is open', async () => {
            vi.useFakeTimers({ shouldAdvanceTime: true });
            api.getRegionalMembers.mockResolvedValue([hosted(10, 'Lakemoor', 'provisioning')]);
            api.getRegionalOperations
                .mockResolvedValueOnce([opFor({ steps: [{ step: 'validate', status: 'ok', detail: null, at: null }] })])
                .mockResolvedValueOnce([opFor({ steps: [
                    { step: 'validate', status: 'ok', detail: null, at: null },
                    { step: 'render', status: 'ok', detail: null, at: null },
                ] })])
                .mockResolvedValue([opFor({ status: 'succeeded', finished_at: '2026-11-20T10:05:00Z' })]);
            render(<RegionalMembers />);
            const steps = await screen.findByRole('list', { name: 'Steps: Set up Lakemoor' });
            expect(within(steps).getByText('Validate')).toBeTruthy();
            expect(api.getRegionalOperations).toHaveBeenCalledTimes(1);

            await act(async () => { vi.advanceTimersByTime(TOWN_POLL_MS); });
            await screen.findByText('Render');
            expect(api.getRegionalOperations).toHaveBeenCalledTimes(2);

            await act(async () => { vi.advanceTimersByTime(TOWN_POLL_MS); });
            await waitFor(() => expect(screen.queryByRole('list', { name: 'Steps: Set up Lakemoor' })).toBeNull());
            expect(api.getRegionalOperations).toHaveBeenCalledTimes(3);

            await act(async () => { vi.advanceTimersByTime(TOWN_POLL_MS * 3); });
            expect(api.getRegionalOperations).toHaveBeenCalledTimes(3);
        });

        it('does not poll when nothing is open, and disables actions while one is', async () => {
            vi.useFakeTimers({ shouldAdvanceTime: true });
            api.getRegionalMembers.mockResolvedValue([hosted(12, 'Birchfield', 'active')]);
            render(<RegionalMembers />);
            await screen.findByRole('button', { name: 'Suspend Birchfield' });
            await act(async () => { vi.advanceTimersByTime(TOWN_POLL_MS * 2); });
            expect(api.getRegionalOperations).toHaveBeenCalledTimes(1);
            cleanup();

            api.getRegionalOperations.mockResolvedValue([opFor({ member_id: 12, kind: 'suspend', status: 'pending_approval', approved_by: null, claimed_at: null })]);
            render(<RegionalMembers />);
            const row = within((await screen.findByText('Waiting for approval')).closest('li') as HTMLElement);
            expect((row.getByRole('button', { name: 'Suspend Birchfield' }) as HTMLButtonElement).disabled).toBe(true);
            // Waiting for approval is open too: it polls.
            const before = api.getRegionalOperations.mock.calls.length;
            await act(async () => { vi.advanceTimersByTime(TOWN_POLL_MS); });
            await waitFor(() => expect(api.getRegionalOperations.mock.calls.length).toBe(before + 1));
        });
    });
});
